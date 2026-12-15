"""
Tests for the UNOQ pin provider in parts/pins.py, against a fake MCU
(tests/unoq_fake.py), so no board is needed.
"""
import pytest

pytest.importorskip("msgpack")

from donkeycar.parts.pins import (  # noqa: E402
    OutputPinUnoQ, PinProvider, PinState, UnoQOutputPin, output_pin,
    output_pin_by_id,
)
from donkeycar.parts.unoq_bridge import UnoQPinWriter  # noqa: E402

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
