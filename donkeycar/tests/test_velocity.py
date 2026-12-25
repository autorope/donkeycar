import unittest

from donkeycar.parts.velocity import StepSpeedController

STEP = 0.01


class TestStepSpeedController(unittest.TestCase):

    def setUp(self):
        self.controller = StepSpeedController(
            min_speed=0.5, max_speed=3.0, throttle_step=STEP, min_throttle=0.1)

    def test_too_slow_forward_increases_throttle(self):
        self.assertAlmostEqual(0.4 + STEP, self.controller.run(0.4, 1.0, 2.0))

    def test_too_fast_forward_decreases_throttle(self):
        self.assertAlmostEqual(0.4 - STEP, self.controller.run(0.4, 2.0, 1.0))

    def test_too_slow_reverse_increases_reverse_throttle(self):
        self.assertAlmostEqual(-0.4 - STEP, self.controller.run(-0.4, -1.0, -2.0))

    def test_too_fast_reverse_decreases_reverse_throttle(self):
        self.assertAlmostEqual(-0.4 + STEP, self.controller.run(-0.4, -2.0, -1.0))

    def test_at_target_speed_keeps_throttle(self):
        self.assertAlmostEqual(0.4, self.controller.run(0.4, 1.0, 1.0))
        self.assertAlmostEqual(-0.4, self.controller.run(-0.4, -1.0, -1.0))

    def test_throttle_stays_in_range(self):
        # target speed can't be reached, so throttle stays at the maximum
        self.assertEqual(1.0, self.controller.run(1.0, 2.0, 2.5))
        self.assertEqual(-1.0, self.controller.run(-1.0, -2.0, -2.5))
        # slowing down must not turn into driving in the other direction
        self.assertEqual(0.0, self.controller.run(0.0, 2.0, 1.0))
        self.assertEqual(0.0, self.controller.run(0.0, -2.0, -1.0))

    def test_reaches_target_speed(self):
        """ drive a simple car model whose speed follows the throttle """
        for target_speed in (1.0, 2.0, -1.5):
            throttle, speed = 0.0, 0.0
            for _ in range(500):
                throttle = self.controller.run(throttle, speed, target_speed)
                speed += 0.1 * (3.0 * throttle * abs(throttle) - speed)
            self.assertAlmostEqual(target_speed, speed, delta=0.15)


if __name__ == '__main__':
    unittest.main()
