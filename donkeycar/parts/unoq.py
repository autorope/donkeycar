"""
unoq.py - RC receiver and quadrature encoder input on the Arduino UNO Q.

The UNO Q's Arduino header belongs to its STM32U585, so an RC receiver is
read by the MCU.  The unoq_pins sketch (arduino/unoq_pins/) times each
receiver pulse in an interrupt, which a host a bridge round trip away could
not do, and pushes the widths to Linux as `rc_input`.

    UnoQRcHatController   RC receiver  ->  user steering/throttle and mode
    UnoQQuadratureEncoder two-channel wheel encoder, for parts/tachometer.py

The servo and ESC are not driven from here: they are ordinary PWM pins, so a
UNO Q car uses DRIVE_TRAIN_TYPE = "PWM_STEERING_THROTTLE" with pins such as
UNOQ.D2 and UNOQ.D5 (see parts/pins.py).

Config (see the unoq section of myconfig.py):
    UNOQ_BRIDGE_ADDRESS     router socket, default unix:///var/run/arduino-router.sock
    UNOQ_RC_STEERING_PIN    receiver steering channel, e.g. "UNOQ.D3"
    UNOQ_RC_THROTTLE_PIN    receiver throttle channel, e.g. "UNOQ.D4"
    UNOQ_RC_MODE_PIN        receiver mode channel, or None
    UNOQ_MAX_FORWARD        pulse width for full throttle
    UNOQ_STOPPED_PWM        pulse width for neutral throttle
    UNOQ_MAX_REVERSE        pulse width for full reverse
"""
from typing import Optional, Tuple
import errno
import logging
import threading
import time

import donkeycar as dk
from donkeycar.parts import unoq_bridge
from donkeycar.parts.pins import UNOQ_PULL_MODE, InputPinUnoQ, PinPull, UnoQInputPin
from donkeycar.parts.tachometer import AbstractEncoder
from donkeycar.parts.unoq_bridge import (  # noqa: F401  (reset_shared_bridges re-exported)
    DEFAULT_ADDRESS, UnoQBridge, UnoQBridgeError, UnoQEdgeListener, UnoQPinError, UnoQPinWriter,
    reset_shared_bridges, shared_bridge, shared_pin_writer,
)

logger = logging.getLogger(__name__)

def _shared_bridge(cfg, bridge: Optional[UnoQBridge] = None) -> UnoQBridge:
    """
    The controller and the pin provider must not open two connections to the
    router, so both take the process-wide one for the configured address
    (see unoq_bridge.shared_bridge).
    :param bridge: an existing connection to use; tests pass a fake here,
                   which also bypasses the cache
    :return: the connection for this config's router address
    """
    if bridge is not None:
        return bridge
    return shared_bridge(getattr(cfg, "UNOQ_BRIDGE_ADDRESS", DEFAULT_ADDRESS))


def _rc_pins(cfg) -> Tuple[int, int, int]:
    """
    The configured receiver pins as Arduino pin numbers, the mode pin -1 if
    there is none.
    :except: ValueError for a pin id that is not a UNOQ input pin, or a pin
             named twice
    """
    from donkeycar.parts.pins import UnoQInputPin

    def number(key: str, default: Optional[str]) -> int:
        pin_id = getattr(cfg, key, default)
        if not pin_id:
            if key == "UNOQ_RC_MODE_PIN":
                return -1
            raise ValueError(f"{key} must name a pin, like 'UNOQ.D3'")
        provider = str(pin_id).partition(".")[0]
        if provider != "UNOQ":
            raise ValueError(f"{key} = {pin_id!r} must be a UNOQ pin, like 'UNOQ.D3'")
        return UnoQInputPin.of(str(pin_id)).number

    pins = (number("UNOQ_RC_STEERING_PIN", "UNOQ.D3"),
            number("UNOQ_RC_THROTTLE_PIN", "UNOQ.D4"),
            number("UNOQ_RC_MODE_PIN", "UNOQ.D6"))
    used = [p for p in pins if p >= 0]
    if len(set(used)) != len(used):
        raise ValueError(f"The RC receiver pins must differ: {pins}")
    return pins


class UnoQRcHatController:
    """
    Reads the RC receiver through the MCU and reports user steering, throttle
    and mode, so the car can be driven from a transmitter.

    Construction turns on the sketch's RC capture (`rc_attach`) for the
    configured pins.  The sketch then pushes RC values as `rc_input`
    notifications at 40 Hz, so this does not poll: values arrive on the
    bridge's reader thread and run() just reports the latest.  If the push is
    unavailable, set UNOQ_RC_POLL = True to call the sketch's get_rc()
    instead.

    The capture is registered with the pin writer like any other pin's set
    up, so if the MCU restarts the writer turns it on again.
    """

    def __init__(self, cfg, bridge: Optional[UnoQBridge] = None,
                 debug: bool = False,
                 writer: Optional[UnoQPinWriter] = None) -> None:
        """
        :param bridge: a connection to use instead of the shared one; tests
                       pass a fake here
        :param writer: a pin writer to use; by default the shared one, or a
                       new one of this part's own when a bridge is given
        :except: ValueError for bad pin config; RuntimeError if a pin's
                 interrupt line is taken by another pin
        """
        self.cfg = cfg
        self.debug = debug
        self.rc_pins = _rc_pins(cfg)
        self.bridge = _shared_bridge(cfg, bridge)
        self._own_writer = writer is None and bridge is not None
        if writer is not None:
            self.writer = writer
        elif bridge is not None:
            self.writer = UnoQPinWriter(bridge)
        else:
            self.writer = shared_pin_writer(
                getattr(cfg, "UNOQ_BRIDGE_ADDRESS", DEFAULT_ADDRESS))

        self.MAX_FORWARD = cfg.UNOQ_MAX_FORWARD
        self.STOPPED_PWM = cfg.UNOQ_STOPPED_PWM
        self.MAX_REVERSE = cfg.UNOQ_MAX_REVERSE
        self.SHOW_STEERING_VALUE = getattr(cfg, "UNOQ_SHOW_STEERING_VALUE", False)
        self.poll = getattr(cfg, "UNOQ_RC_POLL", False)
        self.DEAD_ZONE = getattr(cfg, "JOYSTICK_DEADZONE", 0.01)

        self.angle = 0.0
        self.throttle = 0.0
        self.mode = "user"
        self.recording = False
        self.recording_latch: Optional[bool] = None
        self.last_rc_time = 0.0
        self.on = True

        if not self.poll:
            self.bridge.provide("rc_input", self._on_rc_input)
            logger.info("Listening for pushed rc_input from the MCU")
        try:
            self.writer.start_pin(self.rc_pins[0], [("rc_attach", self.rc_pins)], None)
        except UnoQPinError as e:
            self._release()
            if e.code == -errno.EBUSY:
                raise RuntimeError(
                    f"RC receiver pins {self.rc_pins}: one shares an interrupt line "
                    "with a pin already watching edges, so only one of them can "
                    "at a time") from e
            raise
        logger.info(f"RC capture on pins {self.rc_pins} (steering, throttle, mode)")

    def _on_rc_input(self, steering_us: int, throttle_us: int,
                     mode_us: int = 0) -> None:
        """
        Called on the bridge reader thread for every pushed RC frame.
        A channel with no signal reads 0, which must not be mapped as if it
        were a real pulse -- that would look like full reverse.
        """
        try:
            if steering_us:
                self.angle = dk.utils.map_range_float(
                    float(steering_us), 1000, 2000, -1.0, 1.0)
            if throttle_us:
                if throttle_us >= self.STOPPED_PWM:
                    pwm = dk.utils.map_range_float(
                        float(throttle_us), 1500, 2000,
                        self.STOPPED_PWM, self.MAX_FORWARD)
                    self.throttle = dk.utils.map_range_float(
                        pwm, self.STOPPED_PWM, self.MAX_FORWARD, 0, 1.0)
                else:
                    pwm = dk.utils.map_range_float(
                        float(throttle_us), 1000, 1500,
                        self.MAX_REVERSE, self.STOPPED_PWM)
                    self.throttle = dk.utils.map_range_float(
                        pwm, self.MAX_REVERSE, self.STOPPED_PWM, -1.0, 0)
                if abs(self.throttle) < self.DEAD_ZONE:
                    self.throttle = 0.0
            self.last_rc_time = time.time()
            if self.SHOW_STEERING_VALUE:
                logger.info(f"UNOQ: steering={steering_us}")
            if self.debug:
                logger.info(f"angle={self.angle:.2f} throttle={self.throttle:.2f}")
        except Exception as e:
            logger.error(f"Bad rc_input frame ({steering_us}, {throttle_us}): {e}")

    def read_rc(self) -> None:
        """Polling fallback for when pushed notifications are not in use."""
        try:
            reply = self.bridge.call("get_rc")
        except UnoQBridgeError as e:
            logger.error(f"Could not read RC from the MCU: {e}")
            return
        parts = [p.strip() for p in str(reply).split(",")]
        if len(parts) < 3 or not all(p.lstrip('-').isnumeric() for p in parts[:3]):
            return
        self._on_rc_input(int(parts[0]), int(parts[1]), int(parts[2]))

    def update(self) -> None:
        while self.on:
            if self.poll:
                self.read_rc()
                time.sleep(0.025)
            else:
                # Values arrive on the bridge reader thread; nothing to do.
                time.sleep(0.05)

    def run(self, img_arr=None, mode=None, recording=None):
        return self.run_threaded(img_arr, mode, recording)

    def run_threaded(self, img_arr=None, mode=None, recording=None):
        self.img_arr = img_arr
        if mode is not None:
            self.mode = mode
        if recording is not None and recording != self.recording:
            self.recording = recording
        return self.angle, self.throttle, self.mode, self.recording

    def shutdown(self) -> None:
        self.on = False
        try:
            self.writer.stop_pin(self.rc_pins[0], [("rc_detach", ())])
        except UnoQBridgeError as e:
            logger.warning(f"Could not stop RC capture: {e}")
        self._release()

    def _release(self) -> None:
        if not self.poll:
            try:
                self.bridge.unprovide("rc_input")
            except Exception as e:
                logger.warning(f"Could not unregister rc_input: {e}")
        if self._own_writer:
            self.writer.close()


class UnoQQuadratureEncoder(AbstractEncoder):
    """
    A two-channel encoder on UNO Q header pins, decoded by the unoq_pins
    sketch: two ticks per cycle, up going forwards and down going backwards.
    It measures the direction itself, so it ignores the one Tachometer works
    out from the throttle.
    """

    def __init__(self, clock: UnoQInputPin, data: UnoQInputPin, pull: int = PinPull.PULL_NONE,
                 debounce: bool = False, writer: Optional[UnoQPinWriter] = None,
                 listener: Optional[UnoQEdgeListener] = None) -> None:
        """
        :param clock: pin of one channel; swap the two to reverse direction
        :param data: pin of the other channel
        :param pull: PinPull value, for both pins
        :param debounce: False counts by the clock pin's interrupt; True
                         samples both pins every 100 us, riding out contact
                         bounce, up to about 1000 cycles a second
        :param writer: pin writer to use; default the shared one
        :param listener: where counts arrive; default the shared one
        :except: ValueError if the pins are the same, or cannot have the pull
        """
        if clock == data:
            raise ValueError(f"A quadrature encoder needs two different pins, not {clock.value!r} twice")
        InputPinUnoQ(clock, pull)                   # these check the pull
        InputPinUnoQ(data, pull)
        self.clock = clock
        self.data = data
        self.pull = pull
        self.debounce = debounce
        self._writer = writer
        self._listener = listener
        self._ticks = 0
        self._lock = threading.Lock()
        self._started = False

    def start_ticks(self) -> None:
        """
        :except: RuntimeError if the clock pin's interrupt line is taken;
                 UnoQBridgeError if the router or the sketch does not answer,
                 or the sketch is too old
        """
        if self._started:
            return
        if self._writer is None:
            self._writer = unoq_bridge.shared_pin_writer()
        if self._listener is None:
            self._listener = unoq_bridge.shared_edge_listener()
        mode = UNOQ_PULL_MODE[self.pull]
        self._listener.register(self.clock.number, self._on_count)
        try:
            # kept by the writer, which repeats it after an MCU reset
            self._writer.start_pin(self.clock.number, [
                ("pin_mode", (self.clock.number, mode)),
                ("pin_mode", (self.data.number, mode)),
                ("watch_quadrature", (self.clock.number, self.data.number, 2 if self.debounce else 1)),
            ], None)
        except UnoQBridgeError as e:
            self._listener.unregister(self.clock.number)
            partner = self.clock.exti_partner
            if isinstance(e, UnoQPinError) and e.code == -errno.EBUSY and partner is not None:
                raise RuntimeError(f"Encoder clock pin {self.clock.value!r} cannot be used while {partner.value!r} "
                                   f"watches edges: they share an interrupt line.") from e
            if "watch_quadrature not available" in str(e):
                raise UnoQBridgeError("The sketch on the MCU is too old for quadrature encoders.  "
                                      "Flash arduino/unoq_pins/ again.") from e
            raise
        self._started = True
        logger.info(f"Quadrature encoder on {self.clock.value!r} and {self.data.value!r} started.")

    def _on_count(self, count: int, level: int) -> None:
        with self._lock:
            self._ticks += count

    def stop_ticks(self) -> None:
        if not self._started:
            return
        self._started = False
        assert self._writer is not None and self._listener is not None
        self._listener.unregister(self.clock.number)
        release = UNOQ_PULL_MODE[PinPull.PULL_NONE]
        try:
            self._writer.stop_pin(self.clock.number, [("pin_mode", (self.clock.number, release)),
                                                      ("pin_mode", (self.data.number, release))])
        except UnoQBridgeError as e:
            logger.warning(f"Quadrature encoder on {self.clock.value!r}: could not release its pins: {e}")
        logger.info(f"Quadrature encoder on {self.clock.value!r} and {self.data.value!r} stopped.")

    def poll_ticks(self, direction: int) -> None:
        """Nothing to do: counts arrive by themselves, direction included."""

    def get_ticks(self, encoder_index: int = 0) -> int:
        with self._lock:
            return self._ticks if encoder_index == 0 else 0
