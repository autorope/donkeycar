import math

import pytest

from donkeycar.parts.gps_prediction import GpsPrediction


class FakeClock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


def make_part(**kwargs):
    clock = FakeClock()
    return GpsPrediction(clock=clock, **kwargs), clock


def test_no_output_before_first_fix():
    part, clock = make_part()
    assert part.run([]) == (None, None)
    assert part.run(None) == (None, None)


def test_first_fix_is_returned_as_is():
    part, clock = make_part()
    assert part.run([(0.0, 10.0, 20.0)]) == (10.0, 20.0)


def test_ignores_invalid_fixes():
    part, clock = make_part()
    assert part.run([(0.0, 0.0, 0.0)]) == (None, None)
    assert part.run([(0.0, float('nan'), 1.0)]) == (None, None)


def test_straight_line_is_extrapolated_between_fixes():
    part, clock = make_part()
    part.run([(0.0, 100.0, 200.0)])
    clock.t = 1.0
    part.run([(1.0, 101.0, 200.0)])  # 1 m/s towards +x
    clock.t = 1.5
    x, y = part.run([])
    assert x == pytest.approx(101.5, abs=1e-6)
    assert y == pytest.approx(200.0, abs=1e-6)


def test_no_extrapolation_when_stopped():
    part, clock = make_part()
    part.run([(0.0, 5.0, 5.0)])
    clock.t = 1.0
    part.run([(1.0, 5.05, 5.0)])  # 0.05 m/s, below min_speed
    clock.t = 1.5
    assert part.run([]) == (5.05, 5.0)


def test_prediction_is_capped_after_max_predict_s():
    part, clock = make_part(max_predict_s=1.0)
    part.run([(0.0, 100.0, 200.0)])
    clock.t = 1.0
    part.run([(1.0, 101.0, 200.0)])
    clock.t = 5.0  # no fix for 4 s
    x, y = part.run([])
    assert x == pytest.approx(102.0, abs=1e-6)  # held at 1 s after the last fix


def test_turn_rate_on_a_circle():
    """1 Hz fixes on a counter-clockwise circle: the part should find the turn
    rate and predict the position between fixes within a few centimeters."""
    radius, speed = 12.5, 1.0
    w = speed / radius

    def truth(t):
        return radius * math.cos(w * t), radius * math.sin(w * t)

    part, clock = make_part()
    worst = 0.0
    for n in range(0, 20 * 30 + 1):  # 30 s at 20 Hz
        t = n * 0.05
        clock.t = t
        fixes = [(t,) + truth(t)] if n % 20 == 0 else []
        x, y = part.run(fixes)
        if t >= 3.0:
            tx, ty = truth(t)
            worst = max(worst, math.hypot(x - tx, y - ty))
    assert part.yaw_rate == pytest.approx(w, rel=0.01)
    assert part.speed == pytest.approx(speed, rel=0.01)
    assert worst < 0.05


def test_gps_jump_is_ignored():
    part, clock = make_part()
    part.run([(0.0, 100.0, 200.0)])
    clock.t = 1.0
    part.run([(1.0, 101.0, 200.0)])
    clock.t = 2.0
    x, y = part.run([(2.0, 150.0, 250.0)])  # impossible jump
    assert x == pytest.approx(102.0, abs=0.01)
    assert y == pytest.approx(200.0, abs=0.01)


def test_restarts_after_repeated_jumps():
    part, clock = make_part(max_rejects=3)
    part.run([(0.0, 10.0, 10.0)])
    for i in range(1, 4):
        clock.t = float(i)
        out = part.run([(float(i), 100.0 + i, 100.0)])
    assert out == (103.0, 100.0)


def test_correction_is_blended():
    """A new fix that disagrees with the prediction must not make the output
    jump in a single loop; after blend_s the output matches an unblended part."""
    blended, clock = make_part(blend_s=0.3)
    unblended = GpsPrediction(blend_s=0.0, clock=clock)
    fixes = {0.0: (100.0, 200.0), 1.0: (101.0, 200.0), 2.0: (102.0, 200.5)}  # last fix 0.5 m to the side
    outputs = {}
    for t in (0.0, 1.0, 1.95, 2.0, 2.5):
        clock.t = t
        new = [(t,) + fixes[t]] if t in fixes else []
        outputs[t] = (blended.run(new), unblended.run(list(new)))

    before = outputs[1.95][0]
    first = outputs[2.0][0]
    assert math.hypot(first[0] - before[0], first[1] - before[1]) < 0.1
    assert outputs[2.0][1][1] == pytest.approx(200.5)  # unblended jumps to the fix
    assert outputs[2.5][0] == pytest.approx(outputs[2.5][1])
