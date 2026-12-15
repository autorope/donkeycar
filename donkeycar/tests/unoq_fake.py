"""
A stand-in for the UNO Q's router bridge running the arduino/unoq_pins
sketch, for tests of the pin writer and the UNOQ pin provider.
"""
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from donkeycar.parts.unoq_bridge import UnoQBridgeError

EPERM, EINVAL = -1, -22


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
            raise UnoQBridgeError(f"method not found: {method}")

    def reset(self) -> None:
        """An MCU restart: every pin forgotten, boot count up."""
        with self.lock:
            self.boot += 1
            self.started.clear()
            self.values.clear()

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
