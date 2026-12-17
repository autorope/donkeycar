"""
GpioEncoder must work on any InputPin, whichever pin provider made it.
"""
from typing import Any, Callable, Optional

import pytest

from donkeycar.parts.pins import InputPin, PinEdge, PinPull, PinState
from donkeycar.parts.tachometer import GpioEncoder


class BareInputPin(InputPin):
    """An InputPin with nothing beyond what the base class requires."""

    def __init__(self) -> None:
        super().__init__()
        self.on_input: Optional[Callable[[], Any]] = None
        self.edge: Optional[int] = None
        self._state = PinState.NOT_STARTED

    def start(self, on_input: Optional[Callable[[], Any]] = None, edge: int = PinEdge.RISING) -> None:
        self.on_input = on_input
        self.edge = edge
        self._state = PinState.LOW

    def stop(self) -> None:
        self.on_input = None
        self._state = PinState.NOT_STARTED

    def state(self) -> int:
        return self._state

    def input(self) -> int:
        return self._state


def test_encoder_needs_only_the_input_pin_interface() -> None:
    pin = BareInputPin()
    encoder = GpioEncoder(pin)
    encoder.start_ticks()
    assert pin.edge == PinEdge.RISING
    assert pin.on_input is not None

    encoder.poll_ticks(1)
    for _ in range(3):
        pin.on_input()
    assert encoder.get_ticks() == 3

    encoder.poll_ticks(-1)
    pin.on_input()
    assert encoder.get_ticks() == 2

    encoder.stop_ticks()
    assert pin.state() == PinState.NOT_STARTED


def test_two_encoders_on_unoq_pins() -> None:
    pytest.importorskip("msgpack")
    from donkeycar.parts.pins import InputPinUnoQ, UnoQInputPin
    from donkeycar.parts.unoq_bridge import UnoQEdgeListener, UnoQPinWriter
    from .unoq_fake import FakeMCU, wait_until

    mcu = FakeMCU()
    writer = UnoQPinWriter(mcu)
    listener = UnoQEdgeListener(mcu)
    try:
        left, right = (
            GpioEncoder(InputPinUnoQ(pin, PinPull.PULL_UP, writer, listener))
            for pin in (UnoQInputPin.D8, UnoQInputPin.D9))
        for encoder in (left, right):
            encoder.start_ticks()
            encoder.poll_ticks(1)
        assert mcu.watched == {8: PinEdge.RISING, 9: PinEdge.RISING}

        mcu.push_edges(8, 5, 1)
        mcu.push_edges(9, 2, 0)
        assert wait_until(lambda: (left.get_ticks(), right.get_ticks()) == (5, 2))

        left.stop_ticks()
        right.stop_ticks()
        assert mcu.watched == {}
    finally:
        listener.close()
        writer.close()
