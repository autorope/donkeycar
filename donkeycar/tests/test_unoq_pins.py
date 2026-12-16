"""
Tests for the UNOQ pin provider in parts/pins.py, against a fake MCU
(tests/unoq_fake.py), so no board is needed.
"""
import pytest

pytest.importorskip("msgpack")

from donkeycar.parts.pins import (  # noqa: E402
    InputPinUnoQ, OutputPinUnoQ, PinEdge, PinProvider, PinPull, PinState,
    PwmPinUnoQ, UnoQInputPin, UnoQOutputPin, UnoQPwmPin, input_pin,
    input_pin_by_id, output_pin, output_pin_by_id, pwm_pin, pwm_pin_by_id,
)
from donkeycar.parts.unoq_bridge import (  # noqa: E402
    UnoQBridgeError, UnoQEdgeListener, UnoQPinWriter,
)

from .unoq_fake import FakeMCU, wait_until  # noqa: E402

ALL_22 = ["D0", "D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8", "D9", "D10",
          "D11", "D12", "D13", "A0", "A1", "A2", "A3", "A4", "A5", "D20", "D21"]


@pytest.fixture
def mcu() -> FakeMCU:
    return FakeMCU()


@pytest.fixture
def writer(mcu):
    w = UnoQPinWriter(mcu)
    yield w
    w.close()


@pytest.fixture
def no_bridge(monkeypatch):
    """Fail the test if anything tries to reach a router."""
    import donkeycar.parts.unoq_bridge as unoq_bridge

    def refuse(*args, **kwargs):
        raise AssertionError("no bridge traffic expected")
    monkeypatch.setattr(unoq_bridge, "UnoQBridge", refuse)
    unoq_bridge.reset_shared_bridges()


#
# ----- the enum -----
#
def test_every_header_pin_can_be_an_output():
    """Task 6.1 measured digital output on all 22 header pins."""
    assert [m.name for m in UnoQOutputPin] == ALL_22


def test_enum_members_are_the_pin_id_strings():
    assert UnoQOutputPin.D7 == "UNOQ.D7"
    assert isinstance(UnoQOutputPin.D7, str)
    assert UnoQOutputPin("UNOQ.A0") is UnoQOutputPin.A0


@pytest.mark.parametrize("name,number", [
    ("D0", 0), ("D13", 13), ("A0", 14), ("A5", 19), ("D20", 20), ("D21", 21),
])
def test_enum_maps_to_the_sketchs_pin_numbers(name, number):
    assert UnoQOutputPin[name].number == number
    assert UnoQOutputPin.of_number(number) is UnoQOutputPin[name]


#
# ----- the factories -----
#
def test_output_pin_by_id_makes_an_unoq_pin_without_bridge_traffic(no_bridge):
    pin = output_pin_by_id("UNOQ.D7")
    assert isinstance(pin, OutputPinUnoQ)
    assert pin.pin is UnoQOutputPin.D7
    assert pin.state() == PinState.NOT_STARTED


def test_output_pin_by_id_takes_an_enum_member(no_bridge):
    assert output_pin_by_id(UnoQOutputPin.A3).pin_number == 17


def test_output_pin_by_provider_and_number(no_bridge):
    assert output_pin(PinProvider.UNOQ, 21).pin is UnoQOutputPin.D21


@pytest.mark.parametrize("pin_id", ["UNOQ.D22", "UNOQ.D14", "UNOQ.d7", "UNOQ.7", "UNOQ"])
def test_a_name_not_in_the_enum_is_refused_without_bridge_traffic(no_bridge, pin_id):
    with pytest.raises(ValueError) as e:
        output_pin_by_id(pin_id)
    assert "Valid: D0, D1" in str(e.value)


def test_an_unknown_number_is_refused(no_bridge):
    with pytest.raises(ValueError):
        output_pin(PinProvider.UNOQ, 22)


#
# ----- the pin -----
#
@pytest.mark.parametrize("state,mode", [(PinState.LOW, 1), (PinState.HIGH, 4)])
def test_start_sets_the_mode_and_level_in_one_call(writer, mcu, state, mode):
    """The sketch's output modes set the level as they switch, so no glitch."""
    pin = OutputPinUnoQ(UnoQOutputPin.D7, writer)
    pin.start(state)
    assert mcu.named("pin_mode") == [(7, mode)]
    assert mcu.values[7] == state
    assert pin.state() == state


def test_output_reaches_the_pin(writer, mcu):
    pin = OutputPinUnoQ(UnoQOutputPin.D7, writer)
    pin.start()
    pin.output(PinState.HIGH)
    assert pin.state() == PinState.HIGH
    assert wait_until(lambda: mcu.values.get(7) == 1)
    pin.output(PinState.LOW)
    assert wait_until(lambda: mcu.values.get(7) == 0)


def test_output_does_not_wait_for_the_mcu(writer, mcu):
    pin = OutputPinUnoQ(UnoQOutputPin.D7, writer)
    pin.start()
    mcu.delay = 0.3
    import time
    t0 = time.monotonic()
    for i in range(50):
        pin.output(i % 2)
    assert time.monotonic() - t0 < 0.05


def test_starting_twice_raises(writer):
    pin = OutputPinUnoQ(UnoQOutputPin.D7, writer)
    pin.start()
    with pytest.raises(RuntimeError):
        pin.start()


def test_output_before_start_raises(writer):
    with pytest.raises(RuntimeError):
        OutputPinUnoQ(UnoQOutputPin.D7, writer).output(PinState.HIGH)


@pytest.mark.parametrize("bad", [2, -1, PinState.NOT_STARTED])
def test_output_refuses_a_level_that_is_not_low_or_high(writer, bad):
    pin = OutputPinUnoQ(UnoQOutputPin.D7, writer)
    pin.start()
    with pytest.raises(ValueError):
        pin.output(bad)


def test_stop_releases_the_pin_to_an_input(writer, mcu):
    pin = OutputPinUnoQ(UnoQOutputPin.D7, writer)
    pin.start(PinState.HIGH)
    pin.stop()
    assert pin.state() == PinState.NOT_STARTED
    assert mcu.named("pin_mode")[-1] == (7, 0)
    assert 7 not in mcu.started
    pin.stop()                                  # a second stop is harmless
    pin.start()                                 # and it can start again
    assert pin.state() == PinState.LOW


def test_stop_survives_an_unreachable_mcu(writer, mcu):
    pin = OutputPinUnoQ(UnoQOutputPin.D7, writer)
    pin.start()
    mcu.fail = "Timed out"
    pin.stop()                                  # logs, does not raise
    assert pin.state() == PinState.NOT_STARTED


def test_start_uses_the_shared_writer_by_default(monkeypatch):
    import donkeycar.parts.unoq_bridge as unoq_bridge
    fakes = []

    def fake_bridge(address):
        fakes.append(FakeMCU())
        return fakes[-1]
    monkeypatch.setattr(unoq_bridge, "UnoQBridge", fake_bridge)
    monkeypatch.setattr(FakeMCU, "close", lambda self: None, raising=False)
    unoq_bridge.reset_shared_bridges()
    try:
        a = output_pin_by_id("UNOQ.D7")
        b = output_pin_by_id("UNOQ.D8")
        a.start()
        b.start(PinState.HIGH)
        assert len(fakes) == 1                  # one connection for both
        assert fakes[0].values == {7: 0, 8: 1}
    finally:
        unoq_bridge.reset_shared_bridges()


#
# ----- PWM -----
#
PWM_13 = ["D2", "D3", "D5", "D6", "D7", "D8", "D9", "D10", "D11", "D12",
          "D13", "D20", "D21"]
SIXTEEN_BIT = {"D5", "D7", "D11", "D12", "D13"}     # TIM1 and TIM8


def test_the_pwm_pins_are_the_13_measured():
    assert [m.name for m in UnoQPwmPin] == PWM_13


@pytest.mark.parametrize("name", PWM_13)
def test_pwm_limits_match_the_sketch(name):
    """The sketch's pwm_limits() answered these on the board (task 6.3)."""
    pin = UnoQPwmPin[name]
    if name in SIXTEEN_BIT:
        assert (pin.min_hz, pin.max_hz) == (39, 25_000)
    else:
        assert (pin.min_hz, pin.max_hz) == (1, 320_000)


def test_timer_partners():
    assert [m.name for m in UnoQPwmPin.D2.timer_partners] == ["D20", "D21"]
    assert UnoQPwmPin.D7.timer_partners == []
    assert UnoQPwmPin.D5.timer == "TIM1"


def test_pwm_pin_by_id_makes_an_unoq_pin_without_bridge_traffic(no_bridge):
    pin = pwm_pin_by_id("UNOQ.D2", 60)
    assert isinstance(pin, PwmPinUnoQ)
    assert (pin.pin, pin.frequency_hz) == (UnoQPwmPin.D2, 60)
    assert pin.state() == PinState.NOT_STARTED
    assert pwm_pin(PinProvider.UNOQ, 13, frequency_hz=50).pin is UnoQPwmPin.D13


@pytest.mark.parametrize("pin_id", ["UNOQ.D4", "UNOQ.A0", "UNOQ.D0", "UNOQ.D22"])
def test_a_pin_without_pwm_is_refused_with_the_valid_list(no_bridge, pin_id):
    with pytest.raises(ValueError) as e:
        pwm_pin_by_id(pin_id)
    assert "Valid: D2, D3, D5" in str(e.value)


def test_a_16_bit_pin_below_39_hz_is_refused_with_the_reason(no_bridge):
    with pytest.raises(ValueError) as e:
        pwm_pin_by_id("UNOQ.D5", 30)
    msg = str(e.value)
    assert "30 Hz" in msg and "TIM1" in msg and "39..25000" in msg and "16-bit" in msg
    pwm_pin_by_id("UNOQ.D5", 39)                # the floor itself is fine


def test_a_32_bit_pin_runs_slow(no_bridge):
    assert pwm_pin_by_id("UNOQ.D3", 1).frequency_hz == 1


@pytest.mark.parametrize("hz", [0, -60, 320_001, 60.5, True])
def test_impossible_frequencies_are_refused(no_bridge, hz):
    with pytest.raises(ValueError):
        pwm_pin_by_id("UNOQ.D2", hz)


@pytest.fixture
def d2(writer):
    return PwmPinUnoQ(UnoQPwmPin.D2, 60, writer)


def test_pwm_start_sets_frequency_and_duty_in_one_call(d2, mcu):
    d2.start(0.09)
    assert mcu.named("pwm_set") == [(2, 60, round(0.09 * 65536))]
    assert d2.state() == 0.09


@pytest.mark.parametrize("duty,units", [(0, 0), (0.5, 32768), (1, 65536)])
def test_duty_cycle_reaches_the_pin_in_65536ths(d2, mcu, duty, units):
    d2.start()
    d2.duty_cycle(duty)
    assert wait_until(lambda: mcu.values.get(2) == units)
    assert d2.state() == duty


def test_a_servo_pulse_from_pulse_controller(writer, mcu):
    """PulseController's 12-bit pulse 368 is ~1.5 ms at 60 Hz."""
    from donkeycar.parts.actuator import PulseController
    pin = PwmPinUnoQ(UnoQPwmPin.D2, 60, writer)
    PulseController(pin).set_pulse(368)
    expected = round(368 / 4095 * 65536)
    assert wait_until(lambda: mcu.values.get(2) == expected)
    assert abs(expected / 65536 / 60 * 1e6 - 1498) < 2     # microseconds


@pytest.mark.parametrize("bad", [-0.1, 1.01])
def test_duty_outside_0_to_1_is_refused(d2, bad):
    with pytest.raises(ValueError):
        d2.start(bad)
    d2.start()
    with pytest.raises(ValueError):
        d2.duty_cycle(bad)


def test_pwm_start_twice_and_write_before_start_raise(d2):
    with pytest.raises(RuntimeError):
        d2.duty_cycle(0.5)
    d2.start()
    with pytest.raises(RuntimeError):
        d2.start()


def test_a_busy_timer_is_a_value_error_naming_the_partners(writer, mcu):
    real_call = mcu.call

    def busy(method, *params, timeout=None):
        if method == "pwm_set" and params[0] == 20:
            return -16                          # the sketch: TIM2 busy
        return real_call(method, *params, timeout=timeout)
    mcu.call = busy
    PwmPinUnoQ(UnoQPwmPin.D2, 60, writer).start()
    d20 = PwmPinUnoQ(UnoQPwmPin.D20, 50, writer)
    with pytest.raises(ValueError) as e:
        d20.start()
    assert "TIM2" in str(e.value) and "D2, D21" in str(e.value)
    assert d20.state() == PinState.NOT_STARTED


def test_a_frequency_the_sketch_refuses_is_a_value_error(writer, mcu):
    real_call = mcu.call

    def out_of_range(method, *params, timeout=None):
        if method == "pwm_set":
            return -34
        return real_call(method, *params, timeout=timeout)
    mcu.call = out_of_range
    with pytest.raises(ValueError) as e:
        PwmPinUnoQ(UnoQPwmPin.D2, 60, writer).start()
    assert "ERANGE" in str(e.value)


def test_pwm_stop(d2, mcu):
    d2.start(0.5)
    d2.stop()
    assert d2.state() == PinState.NOT_STARTED
    assert mcu.named("pwm_stop") == [(2,)]
    assert 2 not in mcu.started
    d2.stop()                                   # harmless


#
# ----- inputs -----
#
@pytest.fixture
def listener(mcu):
    edges = UnoQEdgeListener(mcu)
    yield edges
    edges.close()


def in_pin(name, writer, listener, pull=PinPull.PULL_NONE):
    return InputPinUnoQ(UnoQInputPin[name], pull, writer, listener)


def test_every_header_pin_can_be_an_input():
    assert [m.name for m in UnoQInputPin] == ALL_22


def test_exti_partners_are_the_measured_pairs():
    pairs = {m.name: m.exti_partner.name for m in UnoQInputPin if m.exti_partner}
    assert pairs == {"D0": "A3", "A3": "D0", "D1": "A2", "A2": "D1",
                     "D3": "A5", "A5": "D3", "D5": "D20", "D20": "D5",
                     "D6": "A4", "A4": "D6", "D8": "A0", "A0": "D8"}


def test_input_pin_by_id_makes_an_unoq_pin_without_bridge_traffic(no_bridge):
    pin = input_pin_by_id("UNOQ.D8", PinPull.PULL_UP)
    assert isinstance(pin, InputPinUnoQ)
    assert (pin.pin, pin.pull) == (UnoQInputPin.D8, PinPull.PULL_UP)
    assert pin.input() == PinState.NOT_STARTED
    assert input_pin(PinProvider.UNOQ, 14).pin is UnoQInputPin.A0


@pytest.mark.parametrize("pin_id", ["UNOQ.D20", "UNOQ.D21"])
def test_pull_down_on_the_i2c_pins_is_refused(no_bridge, pin_id):
    """F7: the board's pull-ups beat the internal pull-down."""
    with pytest.raises(ValueError) as e:
        input_pin_by_id(pin_id, PinPull.PULL_DOWN)
    assert "pull-up on the board" in str(e.value)
    input_pin_by_id(pin_id, PinPull.PULL_UP)


def test_a_bad_input_id_is_refused(no_bridge):
    with pytest.raises(ValueError) as e:
        input_pin_by_id("UNOQ.D22")
    assert "Valid: D0" in str(e.value)


@pytest.mark.parametrize("pull,mode", [
    (PinPull.PULL_NONE, 0), (PinPull.PULL_UP, 2), (PinPull.PULL_DOWN, 3),
])
def test_start_sets_the_pull_and_reads_the_pin(writer, listener, mcu, pull, mode):
    mcu.levels[8] = 1
    pin = in_pin("D8", writer, listener, pull)
    pin.start()
    assert mcu.modes[8] == mode
    assert pin.state() == PinState.HIGH
    assert 8 not in mcu.watched                 # no on_input, no edges


def test_input_reads_the_mcu_each_time(writer, listener, mcu):
    pin = in_pin("D8", writer, listener)
    pin.start()
    mcu.levels[8] = 1
    assert pin.input() == PinState.HIGH
    mcu.levels[8] = 0
    assert pin.input() == PinState.LOW
    assert pin.state() == PinState.LOW


@pytest.mark.parametrize("edge", [PinEdge.RISING, PinEdge.FALLING, PinEdge.BOTH])
def test_on_input_starts_edge_watching(writer, listener, mcu, edge):
    pin = in_pin("D8", writer, listener)
    pin.start(on_input=lambda: None, edge=edge)
    assert mcu.watched == {8: edge}


def test_on_input_is_called_once_per_counted_edge(writer, listener, mcu):
    calls = []
    pin = in_pin("D8", writer, listener)
    pin.start(on_input=lambda: calls.append(1), edge=PinEdge.BOTH)
    mcu.push_edges(8, 3, 1)
    mcu.push_edges(8, 2, 0)
    mcu.push_edges(7, 5, 1)                     # another pin's edges: ignored
    assert wait_until(lambda: len(calls) == 5)
    assert pin.state() == PinState.LOW          # the level pushed last


def test_on_input_may_read_the_pin(writer, listener, mcu):
    """
    The pins CLI's on_input calls input(): that is a bridge call, which must
    not run on the thread that delivers bridge replies.
    """
    seen = []
    pin = in_pin("D8", writer, listener)
    pin.start(on_input=lambda: seen.append(pin.input()), edge=PinEdge.RISING)
    mcu.levels[8] = 1
    mcu.push_edges(8, 1, 1)
    assert wait_until(lambda: seen == [PinState.HIGH])


def test_a_failing_callback_does_not_stop_later_edges(writer, listener, mcu):
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
    pin = in_pin("D8", writer, listener)
    pin.start(on_input=flaky)
    mcu.push_edges(8, 1, 1)
    mcu.push_edges(8, 1, 1)
    assert wait_until(lambda: len(calls) == 2)


def test_watching_a_pin_whose_partner_watches_is_a_runtime_error(writer, listener, mcu):
    """Decision 7: D8 and A0 share EXTI line 4."""
    in_pin("D8", writer, listener).start(on_input=lambda: None)
    a0 = in_pin("A0", writer, listener)
    with pytest.raises(RuntimeError) as e:
        a0.start(on_input=lambda: None)
    assert "UNOQ.D8" in str(e.value) and "interrupt line" in str(e.value)
    assert a0.state() == PinState.NOT_STARTED
    a0.start()                                  # reading without edges is fine


def test_a_partner_can_watch_after_the_other_stops(writer, listener, mcu):
    d8 = in_pin("D8", writer, listener)
    d8.start(on_input=lambda: None)
    d8.stop()
    in_pin("A0", writer, listener).start(on_input=lambda: None)
    assert mcu.watched == {14: PinEdge.RISING}


def test_stop_stops_edges_and_callbacks(writer, listener, mcu):
    calls = []
    pin = in_pin("D8", writer, listener)
    pin.start(on_input=lambda: calls.append(1))
    pin.stop()
    assert 8 not in mcu.watched and mcu.modes[8] == 0
    assert pin.state() == PinState.NOT_STARTED
    assert pin.input() == PinState.NOT_STARTED
    mcu.handlers["pin_edges"](8, 4, 1)          # a push already on its way
    import time
    time.sleep(0.05)
    assert calls == []
    pin.stop()                                  # harmless


def test_starting_an_input_twice_raises(writer, listener):
    pin = in_pin("D8", writer, listener)
    pin.start()
    with pytest.raises(RuntimeError):
        pin.start()


def test_an_mcu_reset_sets_the_input_and_its_edges_up_again(writer, listener, mcu):
    pin = in_pin("D8", writer, listener, PinPull.PULL_UP)
    pin.start(on_input=lambda: None, edge=PinEdge.BOTH)
    mcu.reset()
    assert wait_until(lambda: mcu.watched == {8: PinEdge.BOTH} and mcu.modes.get(8) == 2)
    import time
    time.sleep(0.15)
    assert mcu.named("pin_write_many") == []    # an input is never written


#
# ----- an L298N motor on UNOQ pins -----


def debounced_pin(name, writer, listener):
    return InputPinUnoQ(UnoQInputPin[name], PinPull.PULL_NONE, writer, listener, debounce=True)


def test_a_debounced_pin_does_not_need_its_interrupt_line(writer, listener, mcu):
    in_pin("D8", writer, listener).start(on_input=lambda: None)
    debounced_pin("A0", writer, listener).start(on_input=lambda: None, edge=PinEdge.BOTH)
    assert mcu.watched == {8: PinEdge.RISING, 14: PinEdge.BOTH + 4}


def test_an_mcu_reset_sets_debouncing_up_again(writer, listener, mcu):
    debounced_pin("D8", writer, listener).start(on_input=lambda: None)
    mcu.reset()
    assert wait_until(lambda: mcu.watched == {8: PinEdge.RISING + 4})


def test_debouncing_with_an_old_sketch_says_to_flash_it(writer, listener, mcu):
    mcu.old_sketch = True
    with pytest.raises(UnoQBridgeError, match="Flash arduino/unoq_pins"):
        debounced_pin("D8", writer, listener).start(on_input=lambda: None)


#
def test_reversing_an_l298n_never_drives_both_directions(mcu):
    """
    The motor part sets one direction pin LOW, then the other HIGH, from the
    drive loop, while the writer sends from its own thread.  When the writer
    catches it half way, the MCU must see both LOW (coasting), never both
    HIGH.
    """
    import time
    from donkeycar.parts.actuator import L298N_HBridge_3pin
    states = []

    class SlowOutputPin(OutputPinUnoQ):
        """Gives the writer time to send between the part's pin writes."""
        def output(self, state):
            super().output(state)
            time.sleep(0.003)

    real_call = mcu.call

    def call(method, *params, **kw):
        result = real_call(method, *params, **kw)
        if method == "pin_write_many":
            states.append((mcu.values.get(15), mcu.values.get(16)))
        return result

    mcu.call = call
    writer = UnoQPinWriter(mcu)
    try:
        motor = L298N_HBridge_3pin(
            SlowOutputPin(UnoQOutputPin.A1, writer),
            SlowOutputPin(UnoQOutputPin.A2, writer),
            PwmPinUnoQ(UnoQPwmPin.D9, writer=writer))
        for i in range(60):
            motor.run(0.6 if i % 2 else -0.6)
        assert wait_until(lambda: states[-1] == (1, 0))
    finally:
        writer.close()
    assert (1, 1) not in states
    assert (0, 1) in states
    assert states.count((0, 0)) > 10        # the writer did send half way
