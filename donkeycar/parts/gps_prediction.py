"""
gps_prediction.py

Predict the car's position between GPS fixes.

Many GNSS receivers only output a position once per second (for example the
RTK modules used with Point One / Polaris corrections), while the DonkeyCar
drive loop runs at 20 Hz.  With GpsLatestPosition, the path follower keeps
steering on a position that can be up to one second old: the car corrects too
late, overshoots the path and, with enough gain, ends up driving in circles.

GpsPrediction estimates speed, heading and turn rate from the last GPS fixes
(no IMU or odometry needed) and predicts the position at every loop with a
constant turn rate and velocity (CTRV) model.  It can replace the Pipe that
copies the latest GPS position to pos/x, pos/y in the path_follow template
(see GPS_PREDICTION in cfg_path_follow.py).
"""
import logging
import math
import time

logger = logging.getLogger(__name__)


def _wrap_angle(angle: float) -> float:
    """Wrap an angle in radians to [-pi, pi)."""
    return (angle + math.pi) % (2.0 * math.pi) - math.pi


class GpsPrediction:
    """
    Donkeycar part that predicts (x, y) between GPS fixes.

    inputs:  gps/positions: list of NEW (timestamp, x, y) fixes received during
             this loop, as output by GpsNmeaPositions (usually empty).
    outputs: pos/x, pos/y: predicted position, or (None, None) until the
             first valid fix.

    :param max_speed: fixes implying a speed above this (m/s) are treated as
                      GPS jumps and ignored.
    :param min_speed: below this speed (m/s) the car is considered stopped and
                      the position is not extrapolated (heading is unreliable).
    :param max_yaw_rate: limit (rad/s) of the estimated turn rate.
    :param yaw_rate_alpha: smoothing factor (0..1) of the turn rate estimate.
    :param max_predict_s: the position is extrapolated at most this long (s)
                          after the last fix, then it is held.
    :param stale_after_s: log a warning when no fix arrived for this long (s).
    :param blend_s: when a new fix arrives, the jump between the old prediction
                    and the new one is spread over this time (s), so the
                    cross-track error does not step (which would make the D
                    term of the PID spike).
    :param max_blend_m: corrections larger than this (m) are applied at once.
    :param max_rejects: after this many GPS jumps in a row, accept the new
                        position and restart the estimate.
    :param latency_s: known GPS latency (s), added to the prediction horizon.
    :param debug: log every fix with the estimated speed, heading, turn rate.
    :param clock: time source (seconds), injectable for tests.
    """

    def __init__(self, max_speed: float = 3.0, min_speed: float = 0.2,
                 max_yaw_rate: float = 0.8, yaw_rate_alpha: float = 0.5,
                 max_predict_s: float = 1.5, stale_after_s: float = 2.5,
                 blend_s: float = 0.3, max_blend_m: float = 1.5,
                 max_rejects: int = 3, latency_s: float = 0.0,
                 debug: bool = False, clock=time.monotonic):
        self.max_speed = max_speed
        self.min_speed = min_speed
        self.max_yaw_rate = max_yaw_rate
        self.yaw_rate_alpha = yaw_rate_alpha
        self.max_predict_s = max_predict_s
        self.stale_after_s = stale_after_s
        self.blend_s = blend_s
        self.max_blend_m = max_blend_m
        self.max_rejects = max_rejects
        self.latency_s = latency_s
        self.debug = debug
        self.clock = clock

        self.last = None          # last accepted fix: (source_ts, received_at, x, y)
        self.speed = 0.0          # m/s
        self.heading = None       # rad, 0 = +x (east), counter-clockwise positive
        self.yaw_rate = 0.0       # rad/s, positive = turning left
        self.prev_chord = None    # (heading of the previous chord, its duration)
        self.rejects = 0
        self.offset = (0.0, 0.0)  # correction being blended in
        self.offset_t = None
        self.last_warning = None

    @staticmethod
    def _dt(a, b):
        """Time between two fixes: source timestamps if sane, else receive times."""
        if a[0] is not None and b[0] is not None:
            ds = b[0] - a[0]
            if 0.05 <= ds <= 10.0:
                return ds
        dr = b[1] - a[1]
        return dr if dr > 1e-3 else None

    def _predict(self, now):
        if self.last is None:
            return None
        _, received_at, x, y = self.last
        if self.heading is None or self.speed <= 0.0:
            return x, y
        tau = min(max(0.0, now - received_at + self.latency_s), self.max_predict_s)
        v, h, w = self.speed, self.heading, self.yaw_rate
        if abs(w) < 1e-4:
            return x + v * tau * math.cos(h), y + v * tau * math.sin(h)
        return (x + v / w * (math.sin(h + w * tau) - math.sin(h)),
                y + v / w * (math.cos(h) - math.cos(h + w * tau)))

    def _output(self, now):
        """Prediction plus the part of the last correction still being blended."""
        out = self._predict(now)
        if out is None:
            return None
        if self.offset_t is not None and self.blend_s > 0.0:
            k = 1.0 - (now - self.offset_t) / self.blend_s
            if k > 0.0:
                return out[0] + k * self.offset[0], out[1] + k * self.offset[1]
        return out

    def _reset(self, fix):
        self.last = fix
        self.speed = 0.0
        self.heading = None
        self.yaw_rate = 0.0
        self.prev_chord = None
        self.rejects = 0

    def _update(self, fix) -> bool:
        """Add a new fix. Returns True if it was accepted."""
        if self.last is None:
            self._reset(fix)
            return True

        dt = self._dt(self.last, fix)
        if dt is None:
            return False
        dx, dy = fix[2] - self.last[2], fix[3] - self.last[3]
        distance = math.hypot(dx, dy)
        speed = distance / dt

        if speed > self.max_speed:
            self.rejects += 1
            if self.rejects >= self.max_rejects:
                logger.warning(f"GpsPrediction: {self.rejects} gps jumps in a row, restarting from the new fix")
                self._reset(fix)
                return True
            logger.warning(f"GpsPrediction: ignoring gps jump of {distance:.2f} m in {dt:.2f} s")
            return False

        self.rejects = 0
        if speed < self.min_speed:
            # stopped: the heading cannot be estimated, do not extrapolate
            self.speed = 0.0
            self.heading = None
            self.yaw_rate = 0.0
            self.prev_chord = None
        else:
            chord = math.atan2(dy, dx)  # average heading since the previous fix
            if self.prev_chord is not None:
                prev_heading, prev_dt = self.prev_chord
                w = _wrap_angle(chord - prev_heading) / (0.5 * (dt + prev_dt))
                w = max(-self.max_yaw_rate, min(self.max_yaw_rate, w))
                a = self.yaw_rate_alpha
                self.yaw_rate = (1.0 - a) * self.yaw_rate + a * w
            else:
                self.yaw_rate = 0.0
            self.prev_chord = (chord, dt)
            # the chord heading is the heading in the middle of the interval;
            # move it forward by half an interval to get the heading now
            self.heading = _wrap_angle(chord + self.yaw_rate * dt / 2.0)
            self.speed = speed
        self.last = fix
        return True

    def run(self, positions):
        now = self.clock()
        before = self._output(now)
        accepted = False

        for position in positions or []:
            try:
                ts, x, y = position[0], float(position[1]), float(position[2])
            except (TypeError, ValueError, IndexError):
                continue
            if not (math.isfinite(x) and math.isfinite(y)) or (x == 0.0 and y == 0.0):
                continue
            try:
                ts = float(ts)
                if not math.isfinite(ts):
                    ts = None
            except (TypeError, ValueError):
                ts = None
            if self._update((ts, now, x, y)):
                accepted = True

        if accepted:
            after = self._predict(now)
            correction = 0.0
            if before is not None and after is not None:
                ox, oy = before[0] - after[0], before[1] - after[1]
                correction = math.hypot(ox, oy)
                if correction <= self.max_blend_m:
                    self.offset, self.offset_t = (ox, oy), now
                else:
                    self.offset, self.offset_t = (0.0, 0.0), None
            if self.debug:
                heading = "none" if self.heading is None else f"{math.degrees(self.heading):+.0f} deg"
                logger.info(f"GpsPrediction: fix speed={self.speed:.2f} m/s heading={heading} "
                            f"yaw_rate={self.yaw_rate:+.3f} rad/s correction={correction:.2f} m")

        out = self._output(now)
        if out is None:
            return None, None

        age = now - self.last[1]
        if age > self.stale_after_s:
            if self.last_warning is None or now - self.last_warning >= 1.0:
                logger.warning(f"GpsPrediction: no gps fix for {age:.1f} s, holding position")
                self.last_warning = now
        return out

    def shutdown(self):
        pass
