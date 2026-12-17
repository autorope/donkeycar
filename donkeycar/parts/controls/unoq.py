#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
A radio-control receiver on an Arduino UNO Q's header pins, read by the
board's MCU with the arduino/unoq_pins sketch.
"""

import errno
import logging
import threading
import time
from collections import deque

from donkeycar.parts.controls.device import (
    NO_CHANGE,
    AbstractInputController,
    ControlChange,
)
from donkeycar.parts.unoq_bridge import (
    DEFAULT_ADDRESS,
    UnoQBridge,
    UnoQBridgeError,
    UnoQPinError,
    UnoQPinWriter,
    shared_bridge,
    shared_pin_writer,
)

logger = logging.getLogger(__name__)

#: A servo channel's pulse width in microseconds at each end of its travel.
MIN_PULSE_WIDTH = 1000.0
MID_PULSE_WIDTH = 1500.0
MAX_PULSE_WIDTH = 2000.0


def _pin_number(setting: str, pin_id: str) -> int:
    # here, not at the top: pins.py logs about every GPIO library it lacks
    from donkeycar.parts.pins import UnoQInputPin

    if not pin_id:
        raise ValueError(f"{setting} must name a pin, like 'UNOQ.D3'")
    if str(pin_id).partition('.')[0] != 'UNOQ':
        raise ValueError(
            f"{setting} = {pin_id!r} must be a UNOQ pin, like 'UNOQ.D3'")
    return int(UnoQInputPin.of(str(pin_id)).number)


class UnoQRCReceiver(AbstractInputController):
    """
    A two or three-channel RC receiver wired to a UNO Q's header.

    The MCU times each pulse and pushes the widths here 40 times a second,
    as `rc_input`.  They are reported as the axes steering, throttle and
    switch over -1.0 to 1.0, named as for RCReceiver, and like there what
    the switch does is left to the behavior map.

    Losing the signal centres the throttle.  The MCU reports a channel with
    no pulses as 0, and values can also stop arriving altogether; nothing
    else would stop the car in either case, because the program is still
    running and so keeps the MCU's own failsafe quiet, and UserThrottle
    holds the last position it was given.  It is not reported as a lost
    controller, since that is final and a signal comes back.  Steering and
    the switch keep their last position.

    NOT VERIFIED with a real receiver, only with simulated pulses.
    """

    CHANNEL_NAMES = ('steering', 'throttle', 'switch')

    SIGNAL_TIMEOUT_S = 0.5  # values normally arrive every 25 ms
    WAIT_S = 0.05           # longest poll() waits for one
    POLL_MCU_S = 0.025      # between calls when poll_mcu is set

    def __init__(
        self,
        steering_pin: str,
        throttle_pin: str,
        mode_pin: str | None = None,
        address: str = DEFAULT_ADDRESS,
        max_forward: float = MAX_PULSE_WIDTH,
        stopped: float = MID_PULSE_WIDTH,
        max_reverse: float = MIN_PULSE_WIDTH,
        show_steering: bool = False,
        poll_mcu: bool = False,
        bridge: UnoQBridge | None = None,
        writer: UnoQPinWriter | None = None,
    ) -> None:
        """
        steering_pin, throttle_pin: pin ids, like 'UNOQ.D3'
        mode_pin:      pin id of the switch's channel, or None
        address:       the arduino-router socket
        max_forward, stopped, max_reverse: the receiver's throttle pulse
                       widths in microseconds
        show_steering: print each steering reading, for calibration
        poll_mcu:      ask the MCU for values rather than have it push them
        bridge:        a connection to use instead of the shared one
        writer:        likewise for the pin writer; with only a bridge given
                       this makes its own

        Raises ValueError for settings that cannot work, so that the car
        does not start rather than start without its controller.
        """
        pins = [_pin_number('UNOQ_RC_STEERING_PIN', steering_pin),
                _pin_number('UNOQ_RC_THROTTLE_PIN', throttle_pin)]
        if mode_pin:
            pins.append(_pin_number('UNOQ_RC_MODE_PIN', mode_pin))
        if len(set(pins)) != len(pins):
            raise ValueError(f'The RC receiver pins must differ: {pins}')
        if not max_reverse < stopped < max_forward:
            raise ValueError(
                'UNOQ_MAX_REVERSE, UNOQ_STOPPED_PWM and UNOQ_MAX_FORWARD must '
                f'be in rising order, not {max_reverse}, {stopped}, '
                f"{max_forward}; to reverse the throttle use the "
                "transmitter's reverse switch")

        self._names = self.CHANNEL_NAMES[:len(pins)]
        self._pins = (pins + [-1])[:3]  # the sketch takes -1 for no channel
        self._address = address
        self._max_forward = max_forward
        self._stopped = stopped
        self._max_reverse = max_reverse
        self._show_steering = show_steering
        self._poll_mcu = poll_mcu
        self._given_bridge = bridge
        self._given_writer = writer

        self._bridge: UnoQBridge | None = None
        self._writer: UnoQPinWriter | None = None
        self._provided = False
        self._initialized = False

        self._states = {name: 0.0 for name in self._names}
        self._pending: deque[ControlChange] = deque()
        self._has_signal = False

        # the latest values, set on the bridge's thread
        self._arrived = threading.Condition()
        self._widths: tuple[float, ...] | None = None
        self._arrived_at = 0.0

    @property
    def axis_map(self) -> tuple[str, ...]:
        return self._names

    @property
    def description(self) -> str:
        return f'{type(self).__name__} on Arduino pins {self._pins}'

    def has_control(self, name: str) -> bool | None:
        return name in self._names

    def init(self) -> bool:
        if self._initialized:
            return True
        try:
            self._start()
        except UnoQPinError as e:
            if e.code == -errno.EBUSY:
                raise RuntimeError(
                    f'RC receiver pins {self._pins}: one shares an interrupt '
                    'line with a pin already watching edges, so only one of '
                    'them can at a time') from e
            raise
        except UnoQBridgeError as e:
            logger.warning(f'{type(self).__name__} not initialized: {e}')
            return False
        self._arrived_at = time.monotonic()
        self._initialized = True
        return True

    def _start(self) -> None:
        if self._bridge is None:
            self._bridge = self._given_bridge or shared_bridge(self._address)
        if self._writer is None:
            if self._given_writer is not None:
                self._writer = self._given_writer
            elif self._given_bridge is not None:
                self._writer = UnoQPinWriter(self._given_bridge)
            else:
                self._writer = shared_pin_writer(self._address)
        if not self._poll_mcu and not self._provided:
            # once only: the router refuses a second registration
            self._bridge.provide('rc_input', self._on_rc_input)
            self._provided = True
        # through the writer, so that it is done again if the MCU restarts
        self._writer.start_pin(
            self._pins[0], [('rc_attach', tuple(self._pins))], None)

    def show_map(self) -> bool:
        if not self._initialized:
            return False
        print(f'{len(self._names)} RC channels: {", ".join(self._names)}')
        return True

    def poll(self) -> ControlChange:
        if not self._initialized:
            return NO_CHANGE
        if not self._pending:
            self._scan()
        if not self._pending:
            return NO_CHANGE
        return self._pending.popleft()

    def shutdown(self) -> None:
        if self._initialized and self._writer is not None:
            self._initialized = False
            try:
                self._writer.stop_pin(self._pins[0], [('rc_detach', ())])
            except UnoQBridgeError as e:
                logger.warning(f'Could not stop RC capture: {e}')
        if self._provided and self._bridge is not None:
            self._provided = False
            self._bridge.unprovide('rc_input')
        if self._writer is not None and self._given_writer is None \
                and self._given_bridge is not None:
            self._writer.close()
        self._pending.clear()

    def _on_rc_input(self, *widths: float) -> None:
        """
        Called on the bridge's thread with each channel's pulse width in
        microseconds, or 0 for one that has had no pulse for 100 ms.
        """
        try:
            values = tuple(float(width) for width in widths)
            if len(values) < 2:
                raise ValueError('too few channels')
        except (TypeError, ValueError) as e:
            logger.error(f'Bad rc_input {widths}: {e}')
            return
        with self._arrived:
            self._widths = values
            self._arrived_at = time.monotonic()
            self._arrived.notify()

    def _ask_mcu(self) -> None:
        assert self._bridge is not None
        time.sleep(self.POLL_MCU_S)
        try:
            reply = str(self._bridge.call('get_rc'))
        except UnoQBridgeError as e:
            logger.error(f'Could not read RC from the MCU: {e}')
            return
        self._on_rc_input(*reply.split(',')[:3])  # type: ignore[arg-type]

    def _scan(self) -> None:
        if self._poll_mcu:
            self._ask_mcu()
        with self._arrived:
            if self._widths is None and not self._poll_mcu:
                self._arrived.wait(self.WAIT_S)
            widths, self._widths = self._widths, None
            silent_for = time.monotonic() - self._arrived_at
        if widths is None:
            if silent_for > self.SIGNAL_TIMEOUT_S:
                self._report('throttle', 0.0)
                self._note_signal(False)
            return

        for name, width in zip(self._names, widths):
            if name == 'throttle':
                self._report(name, self._to_throttle(width) if width else 0.0)
                self._note_signal(width > 0)
            elif width:
                self._report(name, self._to_axis(width))
        if self._show_steering:
            print(f'UNOQ: steering={widths[0]:.0f}')

    def _note_signal(self, has_signal: bool) -> None:
        if has_signal == self._has_signal:
            return
        self._has_signal = has_signal
        if has_signal:
            logger.info('RC signal received')
        else:
            logger.warning('RC signal lost; throttle stopped')

    def _to_throttle(self, width: float) -> float:
        """Each side of stopped is scaled to its own end of the travel."""
        span = (self._max_forward - self._stopped if width >= self._stopped
                else self._stopped - self._max_reverse)
        return self._clamp((width - self._stopped) / span)

    def _to_axis(self, width: float) -> float:
        span = MAX_PULSE_WIDTH - MID_PULSE_WIDTH
        return self._clamp((width - MID_PULSE_WIDTH) / span)

    @staticmethod
    def _clamp(value: float) -> float:
        return round(max(-1.0, min(1.0, value)), 4)

    def _report(self, name: str, value: float) -> None:
        if value != self._states[name]:
            self._states[name] = value
            self._pending.append(ControlChange(axis=name, axis_value=value))
