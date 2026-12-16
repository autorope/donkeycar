"""
A stand-in for the UNO Q's router bridge running the arduino/unoq_pins
sketch, for tests of the pin writer and the UNOQ pin provider.
"""
import errno
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from donkeycar.parts.unoq_bridge import UnoQBridgeError

EPERM, EINVAL, EBUSY = -1, -22, -16
EIO, ENODATA = -errno.EIO, -errno.ENODATA
MODE_I2C = 6

# Arduino pin numbers sharing an EXTI line: D0/A3, D1/A2, D3/A5, D5/D20,
# D6/A4, D8/A0
EXTI_PARTNER = {0: 17, 1: 16, 3: 19, 5: 20, 6: 18, 8: 14}
EXTI_PARTNER.update({b: a for a, b in list(EXTI_PARTNER.items())})


# I2C bus -> its Arduino pin numbers on the header
I2C_PINS: Dict[int, Tuple[int, ...]] = {0: (20, 21), 1: (), 2: (18, 19)}


class FakeRegisters:
    """
    An I2C device like the PCA9685: the first byte written picks a register,
    and reads and writes step on from there, wrapping.
    """

    def __init__(self, size: int = 256) -> None:
        self.registers = bytearray(size)
        self.at = 0
        self.transfers: List[Tuple[bytes, int]] = []    # (written, bytes read)

    def transfer(self, out: bytes, in_len: int) -> bytes:
        self.transfers.append((out, in_len))
        if out:
            self.at = out[0]
        for value in out[1:]:
            self._step_write(value)
        return bytes(self._step_read() for _ in range(in_len))

    def _step_write(self, value: int) -> None:
        self.registers[self.at] = value
        self.at = (self.at + 1) % len(self.registers)

    def _step_read(self) -> int:
        value = self.registers[self.at]
        self.at = (self.at + 1) % len(self.registers)
        return value


class FakeMCU:
    """
    Answers the calls the writer makes the way the unoq_pins sketch does,
    and records them.  `delay` makes every call slow; `fail` makes the next
    calls raise, as a timeout or a closed bridge would.
    """

    def __init__(self) -> None:
        self.boot = 1
        self.trips = 0
        self.delay = 0.0
        self.fail: Optional[str] = None
        self.started: Dict[int, str] = {}       # pin -> setup method
        self.values: Dict[int, int] = {}
        self.refuse: Dict[int, int] = {}        # pin -> errno for its writes
        self.calls: List[Tuple[str, Tuple[Any, ...]]] = []
        self.lock = threading.Lock()
        self.modes: Dict[int, int] = {}         # pin -> last pin_mode
        self.levels: Dict[int, int] = {}        # pin -> level an input reads
        self.watched: Dict[int, int] = {}       # pin -> edge, +4 debounced
        self.quad_data: Dict[int, int] = {}     # quadrature clock -> data pin
        self.old_sketch = False                 # True: no watch_debounced
        self.handlers: Dict[str, Callable[..., Any]] = {}
        self.i2c_devices: Dict[Tuple[int, int], FakeRegisters] = {}   # (bus, address)
        self.i2c_open: Dict[int, bool] = {}
        self.i2c_filled = b""
        self.i2c_received = b""

    def call(self, method: str, *params: Any, timeout: Optional[float] = None) -> Any:
        if self.delay:
            time.sleep(self.delay)
        with self.lock:
            self.calls.append((method, params))
            if self.fail:
                raise UnoQBridgeError(self.fail)
            if method == "keep_alive":
                return [self.boot, self.trips]
            if method == "pin_mode":
                pin, mode = params
                if self.modes.get(pin) == MODE_I2C:
                    return EBUSY
                self.modes[pin] = mode
                self.watched.pop(pin, None)
                if mode in (1, 4):                  # output, low or high
                    self.started[pin] = method
                    self.values[pin] = 1 if mode == 4 else 0
                else:                               # an input: writes refused
                    self.started.pop(pin, None)
                    self.values.pop(pin, None)
                return 0
            if method == "pwm_set":
                pin = params[0]
                self.started[pin] = method
                self.values[pin] = params[2]
                return 0
            if method == "digital_read":
                return self.levels.get(params[0], 0)
            if method == "watch_edges":
                pin, edge = params
                if self.modes.get(pin) not in (0, 2, 3):
                    return EPERM
                if self._line_taken(pin):
                    return EBUSY
                self.watched[pin] = edge
                return 0
            if method == "watch_debounced" and not self.old_sketch:
                pin, edge = params
                if self.modes.get(pin) not in (0, 2, 3):
                    return EPERM
                self.watched[pin] = edge + 4        # takes no EXTI line
                return 0
            if method == "watch_quadrature" and not self.old_sketch:
                clock, data, mode = params
                if any(self.modes.get(p) not in (0, 2, 3) for p in (clock, data)):
                    return EPERM
                if mode == 1 and self._line_taken(clock):
                    return EBUSY
                self.watched[clock] = mode + 7
                self.quad_data[clock] = data
                return 0
            if method == "unwatch_edges":
                self.watched.pop(params[0], None)
                return 0
            if method == "pwm_stop":
                self.started.pop(params[0], None)
                return 0
            if method == "pin_write_many":
                flat = params[0]
                assert flat, "the bridge cannot send an empty list (F10)"
                reply = [self.boot, self.trips]
                for pin, value in zip(flat[::2], flat[1::2]):
                    code = self.refuse.get(pin, 0 if pin in self.started else EPERM)
                    if code:
                        reply += [pin, code]
                    else:
                        self.values[pin] = value
                return reply
            if method.startswith("i2c_") and not self.old_sketch:
                assert all(len(p) <= 200 for p in params if isinstance(p, bytes)), \
                    "a request must fit in the bridge's 256 bytes"
                return getattr(self, "_" + method)(*params)
            raise UnoQBridgeError(f"Remote error from {method!r}: [2, 'method {method} not available']")

    def _i2c_open(self, bus: int) -> int:
        if self.i2c_open.get(bus):
            return 0
        if any(self.modes.get(p, 0) not in (0, 2, 3) or p in self.watched for p in I2C_PINS[bus]):
            return EBUSY
        self.modes.update({p: MODE_I2C for p in I2C_PINS[bus]})
        self.i2c_open[bus] = True
        return 0

    def _i2c_close(self, bus: int) -> int:
        self.i2c_open[bus] = False
        self.modes.update({p: 0 for p in I2C_PINS[bus]})
        return 0

    def _i2c_run(self, bus: int, address: int, out: bytes, in_len: int) -> Tuple[int, bytes]:
        code = self._i2c_open(bus)
        if code:
            return code, b""
        device = self.i2c_devices.get((bus, address))
        return (0, device.transfer(out, in_len)) if device else (EIO, b"")

    def _i2c_transfer(self, bus: int, address: int, out: bytes, in_len: int) -> bytes:
        code, data = self._i2c_run(bus, address, out, in_len)
        return bytes([-code]) + data

    def _i2c_fill(self, offset: int, data: bytes) -> int:
        if offset == 0:
            self.i2c_filled = b""
        if offset != len(self.i2c_filled):
            return ENODATA
        self.i2c_filled += data
        return 0

    def _i2c_exchange(self, bus: int, address: int, out_len: int, in_len: int) -> int:
        self.i2c_received = b""
        if out_len and out_len != len(self.i2c_filled):
            return ENODATA
        out, self.i2c_filled = self.i2c_filled[:out_len], b""
        code, self.i2c_received = self._i2c_run(bus, address, out, in_len)
        return code

    def _i2c_fetch(self, offset: int, size: int) -> bytes:
        if offset + size > len(self.i2c_received):
            return bytes([-ENODATA])
        return b"\0" + self.i2c_received[offset:offset + size]

    def _i2c_scan(self, bus: int) -> bytes:
        return b"\0" + bytes(sorted(a for b, a in self.i2c_devices if b == bus))

    def _line_taken(self, pin: int) -> bool:
        """Whether the pin's EXTI partner uses their interrupt line."""
        return self.watched.get(EXTI_PARTNER.get(pin, -1), 0) in (1, 2, 3, 4, 8)

    def provide(self, method: str, handler: Callable[..., Any]) -> None:
        self.handlers[method] = handler

    def unprovide(self, method: str) -> None:
        self.handlers.pop(method, None)

    def push_edges(self, pin: int, count: int, level: int) -> None:
        """What the sketch's loop() sends for a watched pin."""
        self.levels[pin] = level
        self.handlers["pin_edges"](pin, count, level)

    def reset(self) -> None:
        """An MCU restart: every pin forgotten, boot count up."""
        with self.lock:
            self.boot += 1
            self.started.clear()
            self.values.clear()
            self.modes.clear()
            self.watched.clear()
            self.i2c_open.clear()
            self.i2c_filled = self.i2c_received = b""

    def named(self, method: str) -> List[Tuple[Any, ...]]:
        with self.lock:
            return [p for m, p in self.calls if m == method]


def wait_until(check: Callable[[], bool], timeout: float = 2.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.005)
    return check()
