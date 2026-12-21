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


class _RecordingPin:
    """Stand-in for an output/PWM pin that records what it was told."""
    def __init__(self):
        self.duty = None
        self.state = None

    def start(self, *args, **kwargs):
        pass

    def duty_cycle(self, value):
        self.duty = value

    def output(self, state):
        self.state = state

    def stop(self):
        pass


@pytest.mark.parametrize("throttle", [-1, -0.5, 0, 0.5, 1])
def test_L298N_HBridge_2pin_zero_max_duty_keeps_motor_off(throttle):
    from donkeycar.parts.actuator import L298N_HBridge_2pin
    forward, backward = _RecordingPin(), _RecordingPin()
    motor = L298N_HBridge_2pin(forward, backward, max_duty=0)
    motor.run(throttle)
    assert forward.duty == 0
    assert backward.duty == 0


@pytest.mark.parametrize("throttle", [-1, -0.5, 0, 0.5, 1])
def test_L298N_HBridge_3pin_zero_max_duty_keeps_motor_off(throttle):
    from donkeycar.parts.actuator import L298N_HBridge_3pin
    from donkeycar.parts.pins import PinState
    forward, backward, pwm = _RecordingPin(), _RecordingPin(), _RecordingPin()
    motor = L298N_HBridge_3pin(forward, backward, pwm, max_duty=0)
    motor.run(throttle)
    assert pwm.duty == 0
    assert forward.state == PinState.LOW
    assert backward.state == PinState.LOW
