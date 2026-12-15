"""
Tests for UnoQPinWriter, the thread that sends pin writes to the UNO Q's MCU
(ARDUINO_UNO_Q_PLAN.md, Decisions 5 and 6).  A fake MCU stands in for the
bridge and the unoq_pins sketch, so no board is needed.
"""
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest

pytest.importorskip("msgpack")

from donkeycar.parts.unoq_bridge import (  # noqa: E402
    UnoQBridgeError, UnoQPinError, UnoQPinWriter, errno_name,
)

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
            if method in ("pin_mode", "pwm_set"):
                pin = params[0]
                self.started[pin] = method
                self.values[pin] = params[1] if method == "pin_mode" else params[2]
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


@pytest.fixture
def mcu() -> FakeMCU:
    return FakeMCU()


@pytest.fixture
def writer(mcu: FakeMCU):
    w = UnoQPinWriter(mcu, timeout=1.0)
    yield w
    w.close()


def pwm(pin: int, hz: int = 60, duty: int = 0):
    return [("pwm_set", (pin, hz, duty))]


def test_start_pin_is_a_direct_call(writer, mcu):
    writer.start_pin(2, pwm(2, 60, 5898), 5898)
    assert mcu.started == {2: "pwm_set"}
    assert mcu.values[2] == 5898


def test_a_refused_start_raises_and_leaves_the_pin_unstarted(writer, mcu):
    real_call = mcu.call

    def refuse(method, *params, timeout=None):
        if method == "pwm_set":
            return -34                          # ERANGE: e.g. D5 at 30 Hz
        return real_call(method, *params, timeout=timeout)
    mcu.call = refuse
    with pytest.raises(UnoQPinError) as e:
        writer.start_pin(5, pwm(5, 30), 0)
    assert e.value.code == -34 and "ERANGE" in str(e.value)
    with pytest.raises(UnoQPinError):
        writer.write(5, 100)


def test_a_write_reaches_the_mcu(writer, mcu):
    writer.start_pin(2, pwm(2), 0)
    writer.write(2, 5898)
    assert wait_until(lambda: mcu.values.get(2) == 5898)


def test_writing_an_unstarted_pin_raises_at_once(writer):
    with pytest.raises(UnoQPinError) as e:
        writer.write(7, 1)
    assert e.value.code == EPERM


def test_a_slow_mcu_never_blocks_a_write(writer, mcu):
    """Decision 5: the drive loop must not wait for the bridge."""
    writer.start_pin(2, pwm(2), 0)
    mcu.delay = 0.3
    t0 = time.monotonic()
    for i in range(100):
        writer.write(2, i)
    assert time.monotonic() - t0 < 0.05


def test_ten_writes_during_a_round_trip_send_only_the_last(writer, mcu):
    writer.start_pin(2, pwm(2), 0)
    mcu.delay = 0.2
    writer.write(2, 1)                          # goes out, then takes 0.2 s
    assert wait_until(lambda: len(mcu.named("pin_write_many")) == 1)
    for value in range(10, 20):
        writer.write(2, value)
    assert wait_until(lambda: mcu.values.get(2) == 19)
    sent = [flat for (flat,) in mcu.named("pin_write_many")]
    assert sent == [[2, 1], [2, 19]]


def test_an_unchanged_value_is_not_resent(writer, mcu):
    """F1: PWMSteering/PWMThrottle resend the same pulse in a tight loop."""
    writer.start_pin(2, pwm(2), 0)
    for _ in range(1000):
        writer.write(2, 5898)
    assert wait_until(lambda: mcu.values.get(2) == 5898)
    time.sleep(0.05)
    assert len(mcu.named("pin_write_many")) == 1


def test_a_value_written_back_during_flight_is_resent(writer, mcu):
    """In flight: 1.  Then 2 and back to 0, the value the pin started at."""
    writer.start_pin(2, pwm(2), 0)
    mcu.delay = 0.2
    writer.write(2, 1)
    assert wait_until(lambda: len(mcu.named("pin_write_many")) == 1)
    writer.write(2, 2)
    writer.write(2, 0)
    assert wait_until(lambda: len(mcu.named("pin_write_many")) == 2, 1.0)
    assert wait_until(lambda: mcu.values.get(2) == 0)


def test_changed_pins_go_in_one_call(writer, mcu):
    """F3: an L298N car's six pins cost one round trip, not six."""
    mcu.delay = 0.1
    for pin in (2, 5, 7):
        writer.start_pin(pin, [("pin_mode", (pin, 1))], 0)
    writer.write(2, 1)
    assert wait_until(lambda: len(mcu.named("pin_write_many")) == 1)
    writer.write(5, 1)
    writer.write(7, 1)
    assert wait_until(lambda: len(mcu.named("pin_write_many")) == 2)
    assert sorted(mcu.named("pin_write_many")[1][0]) == sorted([5, 1, 7, 1])


def test_keep_alive_when_idle(writer, mcu):
    """Every 100 ms, so the sketch's 500 ms failsafe stays quiet."""
    start = len(mcu.named("keep_alive"))
    time.sleep(0.55)
    sent = len(mcu.named("keep_alive")) - start
    assert 4 <= sent <= 6


def test_no_keep_alive_while_writes_flow(writer, mcu):
    writer.start_pin(2, pwm(2), 0)
    start = len(mcu.named("keep_alive"))
    t0 = time.monotonic()
    i = 0
    while time.monotonic() - t0 < 0.4:
        i += 1
        writer.write(2, i)
        time.sleep(0.02)
    assert len(mcu.named("keep_alive")) - start <= 1


def test_a_refused_write_is_raised_from_that_pins_next_write(writer, mcu):
    writer.start_pin(2, pwm(2), 0)
    writer.start_pin(5, pwm(5), 0)
    mcu.refuse[2] = EINVAL
    writer.write(2, 70000)
    writer.write(5, 100)
    assert wait_until(lambda: mcu.values.get(5) == 100)
    assert wait_until(lambda: writer._pins[2].error is not None)
    writer.write(5, 200)                        # the other pin is unaffected
    with pytest.raises(UnoQPinError) as e:
        writer.write(2, 1)
    assert e.value.pin == 2 and e.value.code == EINVAL
    del mcu.refuse[2]
    writer.write(2, 1)                          # raised once, then carries on
    assert wait_until(lambda: mcu.values.get(2) == 1)


def test_a_failed_call_is_not_raised_and_the_latest_values_follow(writer, mcu):
    """
    Decision 6 as amended: a timeout or a restarting MCU must not raise from
    write().  PWMThrottle's update() loop has no try, so a raise would end it
    and leave the writer holding its last throttle (F15).
    """
    writer.start_pin(2, pwm(2), 0)
    writer.start_pin(5, pwm(5), 0)
    mcu.fail = "Timed out calling 'pin_write_many' after 1.0s"
    writer.write(2, 10)
    writer.write(5, 10)
    assert wait_until(lambda: len(mcu.named("pin_write_many")) >= 2)
    for value in (20, 30):
        writer.write(2, value)                  # must not raise
        writer.write(5, value)
    mcu.fail = None
    assert wait_until(lambda: mcu.values.get(2) == 30 and mcu.values.get(5) == 30)


def test_a_failed_call_is_logged_once_per_outage(writer, mcu, caplog):
    writer.start_pin(2, pwm(2), 0)
    mcu.fail = "Timed out"
    with caplog.at_level("WARNING"):
        writer.write(2, 1)
        assert wait_until(lambda: len(mcu.named("pin_write_many")) >= 3)
    held = [r for r in caplog.records if "holding writes" in r.message]
    assert len(held) == 1
    mcu.fail = None
    assert wait_until(lambda: mcu.values.get(2) == 1)


def test_an_mcu_reset_sets_pins_up_again_and_resends(writer, mcu):
    """Decision 6: without this a reset would leave the car stopped."""
    writer.start_pin(2, pwm(2, 60, 0), 0)
    writer.start_pin(7, [("pin_mode", (7, 1))], 0)
    writer.write(2, 5898)
    writer.write(7, 1)
    assert wait_until(lambda: mcu.values == {2: 5898, 7: 1})
    mcu.reset()
    assert wait_until(lambda: mcu.values == {2: 5898, 7: 1})
    assert mcu.started == {2: "pwm_set", 7: "pin_mode"}
    assert writer.resets_seen == 1


def test_refusals_from_the_batch_that_finds_a_reset_are_not_raised(writer, mcu):
    """The restarted MCU refuses the first batch (EPERM): not the caller's
    error, since the writer sets the pins up again and resends."""
    writer.start_pin(2, pwm(2), 0)
    writer.write(2, 100)
    assert wait_until(lambda: mcu.values.get(2) == 100)
    mcu.reset()
    writer.write(2, 200)
    assert wait_until(lambda: mcu.values.get(2) == 200)
    assert writer.resets_seen == 1
    writer.write(2, 300)                        # must not raise
    assert wait_until(lambda: mcu.values.get(2) == 300)


def test_a_failsafe_trip_resends_every_value(writer, mcu):
    writer.start_pin(2, pwm(2), 0)
    writer.write(2, 5898)
    assert wait_until(lambda: mcu.values.get(2) == 5898)
    with mcu.lock:                              # the sketch zeroes PWM pins
        mcu.trips += 1
        mcu.values[2] = 0
    assert wait_until(lambda: mcu.values.get(2) == 5898)
    assert writer.trips_seen == 1


def test_a_stopped_pin_gets_no_more_writes(writer, mcu):
    writer.start_pin(2, pwm(2), 0)
    writer.stop_pin(2, [("pwm_stop", (2,))])
    assert 2 not in mcu.started
    with pytest.raises(UnoQPinError):
        writer.write(2, 1)


def test_the_wrong_sketch_is_reported_at_construction():
    class OtherSketch:
        def call(self, method, *params, timeout=None):
            raise UnoQBridgeError(f"Remote error from {method!r}: method not found")
    with pytest.raises(UnoQBridgeError):
        UnoQPinWriter(OtherSketch())


def test_close_stops_the_thread(mcu):
    w = UnoQPinWriter(mcu)
    w.close()
    assert not w._thread.is_alive()
    count = len(mcu.calls)
    time.sleep(0.25)
    assert len(mcu.calls) == count


def test_errno_names():
    assert errno_name(-16) == "EBUSY"
    assert errno_name(-34) == "ERANGE"
    assert errno_name(-9999) == "-9999"


def test_shared_pin_writer_is_one_per_address(monkeypatch):
    import donkeycar.parts.unoq_bridge as unoq_bridge
    fakes: List[FakeMCU] = []

    def fake_bridge(address):
        fakes.append(FakeMCU())
        return fakes[-1]

    monkeypatch.setattr(unoq_bridge, "UnoQBridge", fake_bridge)
    monkeypatch.setattr(FakeMCU, "close", lambda self: None, raising=False)
    unoq_bridge.reset_shared_bridges()
    try:
        w = unoq_bridge.shared_pin_writer()
        assert unoq_bridge.shared_pin_writer() is w
        assert len(fakes) == 1
    finally:
        unoq_bridge.reset_shared_bridges()
    assert not w._thread.is_alive()
