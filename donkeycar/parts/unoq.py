"""
unoq.py - quadrature encoder and I2C on the Arduino UNO Q.

The UNO Q's Arduino header belongs to its STM32U585, so these go through the
unoq_pins sketch on it (arduino/unoq_pins/).

    UnoQQuadratureEncoder two-channel wheel encoder, for parts/tachometer.py
    UnoQI2C               an I2C bus on the header, for Adafruit's drivers

An RC receiver is read by parts/controls/unoq.py.  The servo and ESC are
ordinary PWM pins, so a UNO Q car uses
DRIVE_TRAIN_TYPE = "PWM_STEERING_THROTTLE" with pins such as UNOQ.D2 and
UNOQ.D5 (see parts/pins.py).
"""
from typing import Any, Dict, List, Optional, Protocol, Tuple, Union
import errno
import logging
import threading

from donkeycar.parts import unoq_bridge
from donkeycar.parts.pins import UNOQ_PULL_MODE, InputPinUnoQ, PinPull, UnoQInputPin
from donkeycar.parts.tachometer import AbstractEncoder
from donkeycar.parts.unoq_bridge import (
    DEFAULT_ADDRESS, UnoQBridgeError, UnoQEdgeListener, UnoQPinError, UnoQPinWriter,
)

logger = logging.getLogger(__name__)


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


#
# ----- I2C -----
#
class _Caller(Protocol):
    """What UnoQI2C needs of a UnoQBridge."""
    def call(self, method: str, *params: Any, timeout: Optional[float] = None) -> Any: ...


# The sketch has one transfer buffer, so one transfer at a time, whatever the bus.
_i2c_transfer_lock = threading.Lock()


class UnoQI2C:
    """
    An I2C bus on the Arduino UNO Q's header, with busio.I2C's methods, so
    Adafruit's CircuitPython drivers can use it in place of one:

        i2c = UnoQI2C(0)
        pca = adafruit_pca9685.PCA9685(i2c)

    The header belongs to the MCU, so each transfer is a call to the
    unoq_pins sketch: about 8 ms for a few bytes, and roughly 1 ms more for
    every 8 bytes.  However long it is, it is one transaction on the wire.
    While it goes over the link to the MCU, pin writes have to wait, so
    transfers longer than PIECE are sent in pieces that pins can slip between.

    A failed transfer raises OSError, as busio's do, and is not retried:
    repeating a write is not always harmless.
    """
    # Bus number -> its header pins.  As the Arduino core numbers them.
    PINS = {0: "D20 (SDA) and D21 (SCL)", 1: "the core's Wire1, not on the header",
            2: "A4 (SDA) and A5 (SCL)"}
    PIECE = 64             # bytes of data per bridge call
    MAX_TRANSFER = 1100    # the sketch's I2C_BUFFER
    # A stuck bus holds a transfer for up to 0.5 s on the MCU; a scan stops there.
    _TIMEOUT = 2.0

    def __init__(self, bus: int = 0, bridge: Optional[_Caller] = None) -> None:
        """
        :param bus: 0 for D20/D21, 2 for A4/A5; see PINS
        :param bridge: a connection to use instead of the shared one
        :except: ValueError for a bus that does not exist; RuntimeError if its
                 pins are in use, or the sketch is too old to do I2C;
                 UnoQBridgeError if the router cannot be reached
        """
        if bus not in self.PINS or isinstance(bus, bool):
            raise ValueError(f"UNO Q I2C bus must be one of {sorted(self.PINS)}, not {bus!r}")
        self.bus = bus
        self.bridge: _Caller = bridge if bridge is not None else unoq_bridge.shared_bridge()
        self._lock = threading.Lock()       # try_lock/unlock, for the drivers
        self.closed = False
        try:
            code = self.bridge.call("i2c_open", bus, timeout=self._TIMEOUT)
        except UnoQBridgeError as e:
            if "not available" in str(e):
                raise RuntimeError(
                    "The sketch on the UNO Q has no I2C. Flash arduino/unoq_pins/ again.") from e
            raise
        if code == -errno.EBUSY:
            raise RuntimeError(
                f"UNO Q I2C bus {bus} needs {self.PINS[bus]}, and one of them is in use as a UNOQ pin.")
        if code:
            raise RuntimeError(f"UNO Q I2C bus {bus} would not start: {unoq_bridge.errno_name(code)}")

    def deinit(self) -> None:
        """Give the pins back: they become plain inputs.  Idempotent."""
        if self.closed:
            return
        self.closed = True
        try:
            self.bridge.call("i2c_close", self.bus, timeout=self._TIMEOUT)
        except UnoQBridgeError as e:
            logger.warning(f"UNO Q I2C bus {self.bus}: could not release the pins: {e}")

    def __enter__(self) -> "UnoQI2C":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.deinit()

    def try_lock(self) -> bool:
        """Claim the bus for a driver.  False if another has it."""
        return self._lock.acquire(blocking=False)

    def unlock(self) -> None:
        """:except: ValueError if not locked, as busio does"""
        try:
            self._lock.release()
        except RuntimeError as e:
            raise ValueError("Not locked") from e

    def scan(self) -> List[int]:
        """:return: every address that answers"""
        with _i2c_transfer_lock:
            return list(self._data("i2c_scan", self.bus))

    def writeto(self, address: int, buffer: Union[bytes, bytearray, memoryview], *,
                start: int = 0, end: Optional[int] = None) -> None:
        """
        Write buffer[start:end].  An empty one asks if the address answers.
        :except: OSError if the device does not acknowledge
        """
        self._transfer(address, bytes(buffer[start:end]), 0)

    def readfrom_into(self, address: int, buffer: Union[bytearray, memoryview], *,
                      start: int = 0, end: Optional[int] = None) -> None:
        """
        Fill buffer[start:end].
        :except: OSError if the device does not acknowledge
        """
        self.writeto_then_readfrom(address, b"", buffer, in_start=start, in_end=end)

    def writeto_then_readfrom(self, address: int,
                              buffer_out: Union[bytes, bytearray, memoryview],
                              buffer_in: Union[bytearray, memoryview], *,
                              out_start: int = 0, out_end: Optional[int] = None,
                              in_start: int = 0, in_end: Optional[int] = None) -> None:
        """
        Write, then read without releasing the bus in between.
        :except: OSError if the device does not acknowledge
        """
        begin, stop, _ = slice(in_start, in_end).indices(len(buffer_in))
        size = max(0, stop - begin)
        data = self._transfer(address, bytes(buffer_out[out_start:out_end]), size)
        buffer_in[begin:begin + size] = data

    def _transfer(self, address: int, out: bytes, in_len: int) -> bytes:
        if not 0 <= address <= 0x7F:
            raise ValueError(f"I2C address must be 0..0x7F, not {address!r}")
        if len(out) > self.MAX_TRANSFER or in_len > self.MAX_TRANSFER:
            raise ValueError(f"An I2C transfer is at most {self.MAX_TRANSFER} bytes each way, "
                             f"not {len(out)} out and {in_len} in")
        with _i2c_transfer_lock:
            if len(out) <= self.PIECE and in_len <= self.PIECE:
                data = self._data("i2c_transfer", self.bus, address, out, in_len, address=address)
            else:
                for at in range(0, len(out), self.PIECE):
                    self._check(self._call("i2c_fill", at, out[at:at + self.PIECE]), address)
                self._check(self._call("i2c_exchange", self.bus, address, len(out), in_len), address)
                data = b"".join(
                    self._data("i2c_fetch", at, min(self.PIECE, in_len - at), address=address)
                    for at in range(0, in_len, self.PIECE))
        if len(data) != in_len:
            raise OSError(errno.EIO, f"I2C device 0x{address:02x}: {len(data)} bytes read, not {in_len}")
        return data

    def _call(self, method: str, *params: Any) -> Any:
        if self.closed:     # the sketch would open it again
            raise OSError(errno.ENODEV, f"UNO Q I2C bus {self.bus} is closed")
        try:
            return self.bridge.call(method, *params, timeout=self._TIMEOUT)
        except UnoQBridgeError as e:
            raise OSError(errno.EIO, f"UNO Q I2C bus {self.bus}: {e}") from e

    def _data(self, method: str, *params: Any, address: Optional[int] = None) -> bytes:
        """For the calls that answer with an errno byte, then data."""
        reply = self._call(method, *params)
        self._check(-reply[0], address)
        return reply[1:]

    def _check(self, code: int, address: Optional[int]) -> None:
        if code:
            device = "" if address is None else f", device 0x{address:02x}"
            raise OSError(-code, f"UNO Q I2C bus {self.bus}{device}: {unoq_bridge.errno_name(code)}")


_shared_i2c: Dict[int, UnoQI2C] = {}
_shared_i2c_lock = threading.Lock()


def shared_i2c(bus: int, address: str = DEFAULT_ADDRESS) -> UnoQI2C:
    """
    The process-wide object for an I2C bus, so that devices on one bus share
    its lock.  Whichever part shuts down first closes it for all.
    :param bus: as for UnoQI2C
    :param address: the router's address
    :except: as for UnoQI2C
    """
    bridge = unoq_bridge.shared_bridge(address)
    with _shared_i2c_lock:
        existing = _shared_i2c.get(bus)
        if existing is None or existing.closed or existing.bridge is not bridge:
            existing = UnoQI2C(bus, bridge=bridge)
            _shared_i2c[bus] = existing
        return existing
