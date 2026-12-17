"""
Tests for the arguments of `donkey calibrate`.  No hardware needed: they stop
before anything is opened.
"""
from typing import List

import pytest

from donkeycar.management.base import CalibrateCar


@pytest.mark.parametrize("args, expected", [
    ([], "--pwm-pin"),
    (["--pwmFreq", "50"], "--pwm-pin"),
    (["--arduino"], "--arduino needs --channel"),
    (["--arduino", "--pwm-pin", "UNOQ.D2"], "--arduino needs --channel"),
])
def test_calibrate_without_a_pin_says_what_is_missing(
        args: List[str], expected: str, capsys: pytest.CaptureFixture) -> None:
    with pytest.raises(SystemExit) as e:
        CalibrateCar().run(args)
    assert e.value.code == 2
    assert expected in capsys.readouterr().err


@pytest.mark.parametrize("args", [
    ["--pwm-pin", "UNOQ.D2"],
    ["--channel", "0"],
    ["--arduino", "--channel", "6"],
])
def test_calibrate_accepts_a_pin_or_a_channel(args: List[str]) -> None:
    CalibrateCar().parse_args(args)
