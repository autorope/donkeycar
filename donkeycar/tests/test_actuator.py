from .setup import on_pi

from donkeycar.parts.actuator import PCA9685, PWMSteering, PWMThrottle
import pytest


@pytest.mark.skipif(on_pi() == False, reason='Not on RPi')
def test_PCA9685():
    c = PCA9685(0)

@pytest.mark.skipif(on_pi() == False, reason='Not on RPi')
def test_PWMSteering():
    c = PCA9685(0)
    s = PWMSteering(c, 300, 440)


class StubPulseController:
    def __init__(self):
        self.pulses = []

    def set_pulse(self, pulse):
        self.pulses.append(pulse)


def test_PWMSteering_rejects_equal_pulses():
    c = StubPulseController()
    with pytest.raises(ValueError, match="steering calibration"):
        PWMSteering(c, left_pulse=300, right_pulse=300)


def test_PWMSteering_valid_pulses():
    c = StubPulseController()
    s = PWMSteering(c, left_pulse=460, right_pulse=290)
    assert s.pulse == 375
    s.run(-1)
    assert c.pulses[-1] == 460
    s.run(1)
    assert c.pulses[-1] == 290
