"""
The pose parts must work from each template's own configuration, with the
encoders on Arduino UNO Q header pins (a fake MCU, tests/unoq_fake.py).
"""
import os
import time
from typing import Any, Iterator

import pytest

pytest.importorskip("msgpack")

import donkeycar.parts.unoq_bridge as unoq_bridge  # noqa: E402
from donkeycar.config import Config  # noqa: E402
from donkeycar.parts.pins import PinEdge, input_pin_by_id  # noqa: E402
from donkeycar.parts.pose import BicyclePose, UnicyclePose  # noqa: E402
from donkeycar.templates import complete  # noqa: E402
from donkeycar.vehicle import Vehicle  # noqa: E402

from .unoq_fake import FakeMCU, wait_until  # noqa: E402

INPUT, INPUT_PULLUP, INPUT_PULLDOWN = 0, 2, 3       # the sketch's pin modes


@pytest.fixture(params=["cfg_complete.py", "cfg_path_follow.py"])
def cfg(request: pytest.FixtureRequest) -> Config:
    config = Config()
    config.from_pyfile(os.path.join(os.path.dirname(complete.__file__), request.param))
    config.HAVE_ODOM = True
    return config


@pytest.fixture
def unoq_cfg(cfg: Config) -> Config:
    cfg.ODOM_PIN = "UNOQ.D8"
    cfg.ODOM_PIN_2 = "UNOQ.D9"
    return cfg


@pytest.fixture
def mcu(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeMCU]:
    fake = FakeMCU()
    writer = unoq_bridge.UnoQPinWriter(fake)
    listener = unoq_bridge.UnoQEdgeListener(fake)
    monkeypatch.setattr(unoq_bridge, "shared_pin_writer", lambda *args: writer)
    monkeypatch.setattr(unoq_bridge, "shared_edge_listener", lambda *args: listener)
    yield fake
    listener.close()
    writer.close()


def test_default_pins_are_valid_pin_ids(cfg: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    made = []
    monkeypatch.setattr("donkeycar.parts.pins.InputPinGpio", lambda *args: made.append(args))
    input_pin_by_id(cfg.ODOM_PIN)
    input_pin_by_id(cfg.ODOM_PIN_2)
    assert len(made) == 2


def test_one_encoder_measures_distance(unoq_cfg: Config, mcu: FakeMCU) -> None:
    pose = BicyclePose(unoq_cfg)
    pose.run(0.5, 0.0)                              # sets the direction
    mcu.push_edges(8, unoq_cfg.ENCODER_PPR, 1)      # one wheel turn
    turn = 2 * 3.14159 * unoq_cfg.WHEEL_RADIUS
    assert wait_until(lambda: pose.run(0.5, 0.0)[0] == pytest.approx(turn, rel=1e-3))
    pose.shutdown()


def test_two_encoders_measure_a_turn(unoq_cfg: Config, mcu: FakeMCU) -> None:
    pose = UnicyclePose(unoq_cfg)
    assert mcu.watched == {8: PinEdge.RISING, 9: PinEdge.RISING}
    pose.run(0.5, 0.0)
    mcu.push_edges(9, unoq_cfg.ENCODER_PPR, 1)      # only the right wheel
    half_turn = 3.14159 * unoq_cfg.WHEEL_RADIUS     # the centre goes half as far
    assert wait_until(lambda: pose.run(0.5, 0.0)[0] == pytest.approx(half_turn, rel=1e-3))
    pose.shutdown()


@pytest.mark.parametrize("pull, mode", [("NONE", INPUT), ("UP", INPUT_PULLUP), ("DOWN", INPUT_PULLDOWN)])
def test_encoder_pull(unoq_cfg: Config, mcu: FakeMCU, pull: str, mode: int) -> None:
    unoq_cfg.ENCODER_PULL = pull
    pose = UnicyclePose(unoq_cfg)
    assert (mcu.modes[8], mcu.modes[9]) == (mode, mode)
    pose.shutdown()


def test_a_config_without_the_new_settings_still_works(unoq_cfg: Config, mcu: FakeMCU) -> None:
    del unoq_cfg.ENCODER_PULL
    del unoq_cfg.ENCODER_MODE
    del unoq_cfg.ODOM_DATA_PIN
    pose = BicyclePose(unoq_cfg)
    assert mcu.modes[8] == INPUT
    assert mcu.watched == {8: PinEdge.RISING}
    pose.shutdown()


def test_an_unknown_pull_is_refused_with_the_choices(unoq_cfg: Config, mcu: FakeMCU) -> None:
    unoq_cfg.ENCODER_PULL = "SIDEWAYS"
    with pytest.raises(ValueError, match="ENCODER_PULL.*NONE.*UP.*DOWN"):
        BicyclePose(unoq_cfg)
    assert mcu.watched == {}


@pytest.mark.parametrize("two", [False, True])
def test_stopping_the_vehicle_stops_the_encoders(unoq_cfg: Config, mcu: FakeMCU, two: bool) -> None:
    unoq_cfg.HAVE_ODOM_2 = two
    vehicle = Vehicle()
    complete.add_odometry(vehicle, unoq_cfg)
    assert len(mcu.watched) == (2 if two else 1)
    vehicle.start(rate_hz=50, max_loop_count=5)     # calls stop() at the end
    assert mcu.watched == {}
    pose: Any = vehicle.parts[0]["part"]
    assert not pose.running
    time.sleep(0.05)
    assert not vehicle.parts[0]["thread"].is_alive()


@pytest.mark.parametrize("two", [False, True])
@pytest.mark.parametrize("smoothing", [1, 5])
def test_speed_honours_odom_smoothing(unoq_cfg: Config, mcu: FakeMCU, two: bool, smoothing: int) -> None:
    """Ticks arriving in every other reading: a steady speed, seen in lumps."""
    unoq_cfg.ODOM_SMOOTHING = smoothing
    unoq_cfg.TACHOMETER_MODE = unoq_cfg.FORWARD_ONLY
    pose: Any = UnicyclePose(unoq_cfg) if two else BicyclePose(unoq_cfg)
    encoders = pose.encoder if two else [pose.encoder]
    pose.run(0.5, 0.0, timestamp=100.0)
    speeds = []
    for i in range(1, 41):
        if i % 2 == 0:
            for encoder in encoders:
                encoder.counter += 6
        speeds.append(pose.run(0.5, 0.0, timestamp=100.0 + i * 0.01)[1])
    pose.shutdown()

    metres_per_tick = 2 * 3.141592653589793 * unoq_cfg.WHEEL_RADIUS / unoq_cfg.ENCODER_PPR
    true_speed = 3 * metres_per_tick / 0.01
    settled = [speed / true_speed for speed in speeds[10:]]
    if smoothing == 1:                              # as it always was
        assert sorted({round(s, 3) for s in settled}) == [0.0, 2.0]
    else:                                           # 2 or 3 lumps in 5 readings
        assert sorted({round(s, 3) for s in settled}) == [0.8, 1.2]


def test_smoothing_does_not_change_the_position(unoq_cfg: Config, mcu: FakeMCU) -> None:
    ends = []
    for smoothing in (1, 10):
        unoq_cfg.ODOM_SMOOTHING = smoothing
        pose: Any = BicyclePose(unoq_cfg)
        for i in range(50):
            pose.encoder.poll_ticks(1)
            pose.encoder.counter += i % 4
            reading = pose.run(0.5, 0.3, timestamp=100.0 + i * 0.01)
        ends.append((reading[0],) + reading[2:5])
        pose.shutdown()
    assert ends[0] == ends[1]


@pytest.mark.parametrize("two", [False, True])
def test_debounced_mode_counts_both_edges(unoq_cfg: Config, mcu: FakeMCU, two: bool) -> None:
    unoq_cfg.ENCODER_MODE = "DEBOUNCED"
    unoq_cfg.ENCODER_PPR = 40                       # 20 slots
    pose: Any = UnicyclePose(unoq_cfg) if two else BicyclePose(unoq_cfg)
    both = PinEdge.BOTH + 4
    assert mcu.watched == ({8: both, 9: both} if two else {8: both})
    pose.run(0.5, 0.0)
    for pin in mcu.watched:
        mcu.push_edges(pin, 40, 1)                  # one wheel turn
    turn = 2 * 3.14159 * unoq_cfg.WHEEL_RADIUS
    assert wait_until(lambda: pose.run(0.5, 0.0)[0] == pytest.approx(turn, rel=1e-3))
    pose.shutdown()
    assert mcu.watched == {}


def test_interrupt_mode_is_the_default(cfg: Config) -> None:
    assert cfg.ENCODER_MODE == "INTERRUPT"


def test_an_unknown_mode_is_refused_with_the_choices(unoq_cfg: Config, mcu: FakeMCU) -> None:
    unoq_cfg.ENCODER_MODE = "POLLED"
    with pytest.raises(ValueError, match="ENCODER_MODE.*INTERRUPT.*DEBOUNCED"):
        BicyclePose(unoq_cfg)


@pytest.mark.parametrize("pin_id", ["RPI_GPIO.BOARD.13", "PIGPIO.BCM.27"])
def test_debounced_mode_is_refused_on_other_pins(cfg: Config, pin_id: str) -> None:
    cfg.ENCODER_MODE = "DEBOUNCED"
    cfg.ODOM_PIN = pin_id
    with pytest.raises(ValueError, match="DEBOUNCED.*only UNOQ pins"):
        BicyclePose(cfg)


#
# ----- quadrature -----
#
@pytest.fixture
def quad_cfg(unoq_cfg: Config) -> Config:
    unoq_cfg.ODOM_PIN, unoq_cfg.ODOM_DATA_PIN = "UNOQ.D8", "UNOQ.D10"
    unoq_cfg.ODOM_PIN_2, unoq_cfg.ODOM_DATA_PIN_2 = "UNOQ.D9", "UNOQ.D11"
    return unoq_cfg


def test_no_data_pin_by_default(cfg: Config) -> None:
    assert cfg.ODOM_DATA_PIN is None
    assert cfg.ODOM_DATA_PIN_2 is None


@pytest.mark.parametrize("mode, code", [("INTERRUPT", 8), ("DEBOUNCED", 9)])
def test_quadrature_setup(quad_cfg: Config, mcu: FakeMCU, mode: str, code: int) -> None:
    quad_cfg.ENCODER_MODE = mode
    quad_cfg.ENCODER_PULL = "UP"
    pose = UnicyclePose(quad_cfg)
    assert mcu.watched == {8: code, 9: code}
    assert mcu.quad_data == {8: 10, 9: 11}
    assert [mcu.modes[pin] for pin in (8, 9, 10, 11)] == [INPUT_PULLUP] * 4
    pose.shutdown()
    assert mcu.watched == {}
    assert [mcu.modes[pin] for pin in (8, 9, 10, 11)] == [INPUT] * 4


@pytest.mark.parametrize("throttle", [0.5, 0.0, -0.5])
def test_quadrature_direction_ignores_the_throttle(quad_cfg: Config, mcu: FakeMCU, throttle: float) -> None:
    """A car rolling back down a hill under forward throttle goes backwards."""
    pose = BicyclePose(quad_cfg)
    pose.run(throttle, 0.0)
    mcu.push_edges(8, 3 * quad_cfg.ENCODER_PPR, 1)
    mcu.push_edges(8, -4 * quad_cfg.ENCODER_PPR, 0)
    turn = 2 * 3.14159 * quad_cfg.WHEEL_RADIUS
    assert wait_until(lambda: pose.run(throttle, 0.0)[0] == pytest.approx(-turn, rel=1e-3))
    pose.shutdown()


def test_an_mcu_reset_sets_quadrature_up_again(quad_cfg: Config, mcu: FakeMCU) -> None:
    pose = BicyclePose(quad_cfg)
    mcu.reset()
    assert wait_until(lambda: mcu.watched == {8: 8})
    pose.shutdown()


def test_quadrature_clock_whose_interrupt_line_is_taken(quad_cfg: Config, mcu: FakeMCU) -> None:
    quad_cfg.ODOM_PIN_2 = "UNOQ.A0"                 # shares a line with D8
    with pytest.raises(RuntimeError, match="UNOQ.A0.*UNOQ.D8.*interrupt line"):
        UnicyclePose(quad_cfg)
    quad_cfg.ENCODER_MODE = "DEBOUNCED"             # needs no interrupt line
    mcu.reset()
    UnicyclePose(quad_cfg).shutdown()


@pytest.mark.parametrize("pins, message", [
    (("RPI_GPIO.BOARD.13", "UNOQ.D10"), "UNOQ pins, not 'RPI_GPIO.BOARD.13'"),
    (("UNOQ.D8", "PIGPIO.BCM.27"), "UNOQ pins, not 'PIGPIO.BCM.27'"),
    (("UNOQ.D8", "UNOQ.D8"), "two different pins"),
])
def test_bad_quadrature_pins_are_refused(quad_cfg: Config, mcu: FakeMCU, pins: Any, message: str) -> None:
    quad_cfg.ODOM_PIN, quad_cfg.ODOM_DATA_PIN = pins
    with pytest.raises(ValueError, match=message):
        BicyclePose(quad_cfg)
    assert mcu.watched == {}


def test_quadrature_with_an_old_sketch_says_to_flash_it(quad_cfg: Config, mcu: FakeMCU) -> None:
    mcu.old_sketch = True
    with pytest.raises(unoq_bridge.UnoQBridgeError, match="Flash arduino/unoq_pins"):
        BicyclePose(quad_cfg)
