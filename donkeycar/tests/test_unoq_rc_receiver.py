#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
The RC receiver on an Arduino UNO Q: pulse widths in, axis changes out, and
then through complete.py's own wiring to the drivetrain.  No hardware.
"""
import time
from typing import Any
from unittest import mock

import pytest

from donkeycar.parts.controls import UnoQRCReceiver
from donkeycar.parts.unoq_bridge import UnoQBridgeError
from donkeycar.templates import complete
from donkeycar.tests.drive_harness import driving, load_template_config
from donkeycar.tests.unoq_fake import EBUSY, FakeMCU, wait_until


class FakeReceiverMCU(FakeMCU):
    """FakeMCU with the sketch's RC capture."""

    def __init__(self) -> None:
        super().__init__()
        self.attach_reply = 0
        self.unanswered_attaches = 0
        self.attached: list[int] | None = None
        self.rc = '0, 0, 0, 999999'
        self.provided: list[str] = []

    def call(self, method: str, *params: Any, timeout: float | None = None) -> Any:
        if method not in ('rc_attach', 'rc_detach', 'get_rc'):
            return super().call(method, *params, timeout=timeout)
        self.calls.append((method, params))
        if method == 'get_rc':
            return self.rc
        if method == 'rc_attach':
            if self.unanswered_attaches:
                self.unanswered_attaches -= 1
                raise UnoQBridgeError('Timed out')
            self.attached = list(params) if self.attach_reply == 0 else None
            return self.attach_reply
        self.attached = None
        return 0

    def provide(self, method: str, handler: Any) -> None:
        # as the real router, which also ignores unregistering
        if method in self.provided:
            raise UnoQBridgeError(f'route already exists: {method}')
        self.provided.append(method)
        super().provide(method, handler)

    def push(self, *widths: Any) -> None:
        self.handlers['rc_input'](*widths)


@pytest.fixture
def mcu() -> FakeReceiverMCU:
    return FakeReceiverMCU()


@pytest.fixture
def receiver(mcu):
    r = UnoQRCReceiver('UNOQ.D3', 'UNOQ.D4', 'UNOQ.D6', bridge=mcu)
    r.WAIT_S = 0.001
    assert r.init()
    yield r
    r.shutdown()


def changes(receiver: UnoQRCReceiver) -> dict[str, float]:
    """Every change waiting, by axis."""
    found = {}
    while (change := receiver.poll()).axis is not None:
        found[change.axis] = change.axis_value
    return found


def test_capture_uses_the_pins_given(receiver, mcu):
    assert mcu.attached == [3, 4, 6]


def test_without_a_mode_pin_there_is_no_switch(mcu):
    r = UnoQRCReceiver('UNOQ.A0', 'UNOQ.D12', None, bridge=mcu)
    assert r.init()
    assert mcu.attached == [14, 12, -1]
    assert r.has_control('throttle') and not r.has_control('switch')
    mcu.push(2000, 2000, 0)
    assert changes(r) == {'steering': 1.0, 'throttle': 1.0}
    r.shutdown()


@pytest.mark.parametrize('pins,message', [
    (('UNOQ.D22', 'UNOQ.D4', None), 'Valid: D0'),
    (('RPI_GPIO.BOARD.3', 'UNOQ.D4', None), 'must be a UNOQ pin'),
    (('UNOQ.D3', None, None), 'must name a pin'),
    (('UNOQ.D3', 'UNOQ.D4', 'UNOQ.D3'), 'must differ'),
])
def test_bad_pins_are_refused_before_the_car_starts(mcu, pins, message):
    with pytest.raises(ValueError, match=message):
        UnoQRCReceiver(*pins, bridge=mcu)
    assert mcu.calls == []


def test_pulse_widths_out_of_order_are_refused(mcu):
    with pytest.raises(ValueError, match='rising order'):
        UnoQRCReceiver('UNOQ.D3', 'UNOQ.D4', stopped=2000, bridge=mcu)


@pytest.mark.parametrize('width,expected', [
    (1000, -1.0), (1250, -0.5), (1750, 0.5), (2000, 1.0), (2150, 1.0), (900, -1.0),
])
def test_widths_become_positions(receiver, mcu, width, expected):
    mcu.push(width, width, width)
    assert changes(receiver) == {
        'steering': expected, 'throttle': expected, 'switch': expected}


def test_throttle_follows_the_receivers_own_range(mcu):
    """An off-centre transmitter still reaches zero and both ends."""
    r = UnoQRCReceiver('UNOQ.D3', 'UNOQ.D4', max_forward=1900, stopped=1520,
                       max_reverse=1120, bridge=mcu)
    r.WAIT_S = 0.001
    assert r.init()
    for width, expected in ((1900, 1.0), (1520, 0.0), (1710, 0.5), (1320, -0.5), (1120, -1.0)):
        mcu.push(1500, width, 0)
        assert changes(r) == {'throttle': pytest.approx(expected)}
    r.shutdown()


def test_only_changes_are_reported(receiver, mcu):
    mcu.push(1750, 1750, 1000)
    assert len(changes(receiver)) == 3
    mcu.push(1750, 1750, 1000)
    assert changes(receiver) == {}


@pytest.mark.parametrize('width', [2000, 1000])
def test_losing_the_signal_centres_the_throttle(receiver, mcu, width, caplog):
    """
    A silent channel reads 0.  Mapping that as a pulse would be full reverse,
    and ignoring it would hold the last throttle.
    """
    mcu.push(1700, width, 1000)
    changes(receiver)
    mcu.push(0, 0, 0)
    assert changes(receiver) == {'throttle': 0.0}   # and not steering or switch
    mcu.push(0, 0, 0)
    assert changes(receiver) == {}
    assert caplog.text.count('RC signal lost') == 1
    mcu.push(1700, width, 1000)
    assert abs(changes(receiver)['throttle']) == 1.0


def test_losing_only_steering_keeps_the_throttle(receiver, mcu):
    mcu.push(1700, 1750, 1000)
    changes(receiver)
    mcu.push(0, 1750, 1000)
    assert changes(receiver) == {}


def test_values_that_stop_arriving_centre_the_throttle(receiver, mcu, caplog):
    receiver.SIGNAL_TIMEOUT_S = 0.05
    mcu.push(1700, 2000, 1000)
    assert changes(receiver)['throttle'] == 1.0
    time.sleep(0.1)
    assert changes(receiver) == {'throttle': 0.0}
    assert changes(receiver) == {}
    assert caplog.text.count('RC signal lost') == 1


@pytest.mark.parametrize('widths', [('nonsense', None, 0), (), (1500,)])
def test_garbled_values_are_ignored(receiver, mcu, widths):
    mcu.push(*widths)
    assert changes(receiver) == {}


def test_capture_is_turned_on_again_after_an_mcu_reset(receiver, mcu):
    mcu.attached = None
    mcu.reset()
    assert wait_until(lambda: mcu.attached == [3, 4, 6])


def test_an_mcu_that_does_not_answer_is_tried_again(mcu):
    mcu.unanswered_attaches = 2
    r = UnoQRCReceiver('UNOQ.D3', 'UNOQ.D4', bridge=mcu)
    assert [r.init(), r.init(), r.init()] == [False, False, True]
    mcu.push(1500, 2000, 0)
    assert changes(r) == {'throttle': 1.0}
    r.shutdown()


def test_a_taken_interrupt_line_is_explained(mcu):
    mcu.attach_reply = EBUSY
    r = UnoQRCReceiver('UNOQ.D3', 'UNOQ.D4', bridge=mcu)
    with pytest.raises(RuntimeError, match='interrupt line'):
        r.init()
    r.shutdown()


def test_shutdown_stops_capture_and_can_be_repeated(receiver, mcu):
    receiver.shutdown()
    assert mcu.attached is None
    assert 'rc_input' not in mcu.handlers
    receiver.shutdown()
    assert len(mcu.named('rc_detach')) == 1


def test_polling_the_mcu_instead(mcu):
    r = UnoQRCReceiver('UNOQ.D3', 'UNOQ.D4', poll_mcu=True, bridge=mcu)
    assert r.init()
    assert mcu.provided == []
    mcu.rc = '2000, 1000, 1500, 12'
    assert changes(r) == {'steering': 1.0, 'throttle': -1.0}
    mcu.rc = 'garbage'
    assert changes(r) == {}
    mcu.rc = '0, 0, 0, 999999'
    assert changes(r) == {'throttle': 0.0}
    r.shutdown()


@pytest.mark.parametrize('template_config', [
    {}, {'UNOQ_RC_STEERING_PIN': 'UNOQ.D9'}])
def test_the_complete_template_drives_from_it(tmp_path, mcu, template_config):
    """
    Through complete.drive() with no behavior map of the car's own: the right
    way round, unscaled, and stopped when the signal is lost.
    """
    cfg = load_template_config(str(tmp_path), CONTROLLER_TYPE='UNOQ', **template_config)

    def receiver(**kwargs: Any) -> UnoQRCReceiver:
        r = UnoQRCReceiver(bridge=mcu, **kwargs)
        r.WAIT_S = 0.001
        return r

    frames = [(1750, 2000, 1000), (1750, 2000, 1000), (0, 0, 0), (1250, 1250, 1000)]
    steps = [lambda f=f: mcu.push(*f) for f in frames]
    with driving(complete, cfg, steps,
                 [mock.patch('donkeycar.parts.controls.UnoQRCReceiver', receiver)]) as (drivetrain, _):
        assert mcu.named('rc_attach') == [(9 if template_config else 3, 4, 6)]
        assert drivetrain.received == [(0.5, 1.0), (0.5, 1.0), (0.5, 0.0), (-0.5, -0.5)]
