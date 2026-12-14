#!/usr/bin/env python3
import math
import time

import numpy as np

SENSOR_MPU6050 = 'mpu6050'
SENSOR_MPU9250 = 'mpu9250'

DLP_SETTING_DISABLED = 0
CONFIG_REGISTER = 0x1A


class MountRotation:
    """
    Rotates IMU readings from the sensor frame into the vehicle frame,
    so the IMU can be mounted on the car in any orientation.

    The vehicle frame has x pointing forward, y to the left and z up.
    The mounting is given either as
    - (roll, pitch, yaw) in degrees: the orientation of the IMU's axes
      relative to the car's axes, applied as yaw about z, then pitch about
      the new y, then roll about the new x.  For instance (0, 0, 180) when
      the IMU's x axis points to the back of the car, (0, 0, 90) when it
      points to the left, and (180, 0, 0) when the IMU is mounted upside
      down with its x axis pointing forward.
    - a 3x3 rotation matrix R such that v_vehicle = R @ v_imu; its columns
      are the IMU's x, y and z axes expressed in the vehicle frame.
    """

    def __init__(self, rotation):
        self.matrix = self.to_matrix(rotation)
        # rotation of the vehicle frame relative to the IMU frame, as an
        # (i, j, k, real) quaternion, to re-express the IMU orientation
        self._vehicle_in_imu = self._conjugate(self._matrix_to_quaternion(self.matrix))

    @staticmethod
    def to_matrix(rotation):
        """
        Return the 3x3 rotation matrix for (roll, pitch, yaw) in degrees
        or for a 3x3 matrix, after checking that it is a proper rotation.
        """
        rotation = np.asarray(rotation, dtype=float)
        if rotation.shape == (3,):
            roll, pitch, yaw = np.radians(rotation)
            cr, sr = math.cos(roll), math.sin(roll)
            cp, sp = math.cos(pitch), math.sin(pitch)
            cy, sy = math.cos(yaw), math.sin(yaw)
            return np.array([
                [cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr],
                [sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr],
                [-sp, cp * sr, cp * cr]])
        if rotation.shape == (3, 3):
            if not (np.allclose(rotation @ rotation.T, np.eye(3), atol=1e-6)
                    and np.isclose(np.linalg.det(rotation), 1.0, atol=1e-6)):
                raise ValueError("IMU mount rotation matrix must be a rotation "
                                 "(orthonormal with determinant 1)")
            return rotation
        raise ValueError("IMU mount rotation must be (roll, pitch, yaw) in "
                         "degrees or a 3x3 rotation matrix")

    @staticmethod
    def is_identity(rotation):
        return rotation is None or np.array_equal(
            MountRotation.to_matrix(rotation), np.eye(3))

    @staticmethod
    def _matrix_to_quaternion(m):
        """Convert a rotation matrix to an (i, j, k, real) quaternion."""
        trace = m[0, 0] + m[1, 1] + m[2, 2]
        if trace > 0:
            s = 2.0 * math.sqrt(trace + 1.0)
            q = (
                (m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s,
                (m[1, 0] - m[0, 1]) / s, 0.25 * s)
        elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
            s = 2.0 * math.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2])
            q = (
                0.25 * s, (m[0, 1] + m[1, 0]) / s,
                (m[0, 2] + m[2, 0]) / s, (m[2, 1] - m[1, 2]) / s)
        elif m[1, 1] > m[2, 2]:
            s = 2.0 * math.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2])
            q = (
                (m[0, 1] + m[1, 0]) / s, 0.25 * s,
                (m[1, 2] + m[2, 1]) / s, (m[0, 2] - m[2, 0]) / s)
        else:
            s = 2.0 * math.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1])
            q = (
                (m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s,
                0.25 * s, (m[1, 0] - m[0, 1]) / s)
        return tuple(float(v) for v in q)

    @staticmethod
    def _conjugate(q):
        qi, qj, qk, qr = q
        return -qi, -qj, -qk, qr

    @staticmethod
    def _multiply(a, b):
        """Hamilton product of two (i, j, k, real) quaternions."""
        ai, aj, ak, ar = a
        bi, bj, bk, br = b
        return (
            ar * bi + ai * br + aj * bk - ak * bj,
            ar * bj - ai * bk + aj * br + ak * bi,
            ar * bk + ai * bj - aj * bi + ak * br,
            ar * br - ai * bi - aj * bj - ak * bk)

    def rotate_vector(self, vector):
        """
        Rotate an (x, y, z) reading, given as a tuple/list or as a dict with
        'x', 'y' and 'z' keys, into the vehicle frame.  The reading is
        returned in the same form.
        """
        if isinstance(vector, dict):
            x, y, z = self.matrix @ [vector['x'], vector['y'], vector['z']]
            return {**vector, 'x': float(x), 'y': float(y), 'z': float(z)}
        return tuple(float(v) for v in self.matrix @ np.asarray(vector, dtype=float))

    def rotate_quaternion(self, quat):
        """
        Re-express an (i, j, k, real) orientation quaternion of the IMU as
        the orientation of the vehicle.
        """
        return self._multiply(quat, self._vehicle_in_imu)


class IMU:
    '''
    Installation:

    - MPU6050
    sudo apt install python3-smbus
    or
    sudo apt-get install i2c-tools libi2c-dev python-dev python3-dev
    git clone https://github.com/pimoroni/py-smbus.git
    cd py-smbus/library
    python setup.py build
    sudo python setup.py install

    pip install mpu6050-raspberrypi

    - MPU9250
    pip install mpu9250-jmdev

    '''

    def __init__(self, addr=0x68, poll_delay=0.0166, sensor=SENSOR_MPU6050, dlp_setting=DLP_SETTING_DISABLED,
                 mount_rotation=None):
        self.sensortype = sensor
        self.mount_rotation = None if MountRotation.is_identity(mount_rotation) \
            else MountRotation(mount_rotation)
        if self.sensortype == SENSOR_MPU6050:
            from mpu6050 import mpu6050 as MPU6050
            self.sensor = MPU6050(addr)

            if (dlp_setting > 0):
                self.sensor.bus.write_byte_data(self.sensor.address, CONFIG_REGISTER, dlp_setting)

        else:
            from mpu9250_jmdev.registers import AK8963_ADDRESS, GFS_1000, AFS_4G, AK8963_BIT_16, AK8963_MODE_C100HZ
            from mpu9250_jmdev.mpu_9250 import MPU9250

            self.sensor = MPU9250(
                address_ak=AK8963_ADDRESS,
                address_mpu_master=addr,  # In 0x68 Address
                address_mpu_slave=None,
                bus=1,
                gfs=GFS_1000,
                afs=AFS_4G,
                mfs=AK8963_BIT_16,
                mode=AK8963_MODE_C100HZ)

            if (dlp_setting > 0):
                self.sensor.writeSlave(CONFIG_REGISTER, dlp_setting)
            self.sensor.calibrateMPU6500()
            self.sensor.configure()

        # self.accel = {'x': 0., 'y': 0., 'z': 0.}
        # self.gyro = {'x': 0., 'y': 0., 'z': 0.}
        # self.quat = {'i': 0., 'j': 0., 'k': 0., 'real': 0.}
        self.accel = (0., 0., 0.)
        self.gyro = (0., 0., 0.)
        self.quat = (0., 0., 0., 0.)
        self.poll_delay = poll_delay
        self.on = True

    def update(self):
        while self.on:
            self.poll()
            time.sleep(self.poll_delay)

    def poll(self):
        try:
            if self.sensortype == SENSOR_MPU6050:
                self.accel, self.gyro, self.temp = self.sensor.get_all_data()
            else:
                from mpu9250_jmdev.registers import GRAVITY
                ret = self.sensor.getAllData()
                self.accel = (ret[1] * GRAVITY, ret[2] * GRAVITY, ret[3] * GRAVITY)
                self.gyro = (ret[4], ret[5], ret[6])
                self.mag = (ret[13], ret[14], ret[15])
                self.temp = ret[16]
            if self.mount_rotation is not None:
                self.accel = self.mount_rotation.rotate_vector(self.accel)
                self.gyro = self.mount_rotation.rotate_vector(self.gyro)
                if self.sensortype != SENSOR_MPU6050:
                    self.mag = self.mount_rotation.rotate_vector(self.mag)
        except:
            print('failed to read imu!!')

    def run_threaded(self):
        return self.accel, self.gyro, self.temp

    def run(self):
        self.poll()
        return self.accel, self.gyro, self.temp

    def shutdown(self):
        self.on = False


class Bno08xIMU:
    """
    Installation:
    pip install adafruit-circuitpython-bno08x
    """

    def __init__(self, poll_delay=0.0166, addr=0x4A, mount_rotation=None):
        import board
        import busio
        from adafruit_bno08x.i2c import BNO08X_I2C
        from adafruit_bno08x import BNO_REPORT_ACCELEROMETER, BNO_REPORT_GYROSCOPE, BNO_REPORT_ROTATION_VECTOR

        # Initialize I2C bus
        self.i2c = busio.I2C(board.SCL, board.SDA)
        self.sensor = BNO08X_I2C(self.i2c, address=addr)

        # Explicitly enable the streams needed for navigation and fusion
        self.sensor.enable_feature(BNO_REPORT_ACCELEROMETER)
        self.sensor.enable_feature(BNO_REPORT_GYROSCOPE)
        self.sensor.enable_feature(BNO_REPORT_ROTATION_VECTOR)

        # self.accel = {'x': 0., 'y': 0., 'z': 0.}
        # self.gyro = {'x': 0., 'y': 0., 'z': 0.}
        # self.quat = {'i': 0., 'j': 0., 'k': 0., 'real': 0.}
        self.accel = (0., 0., 0.)
        self.gyro = (0., 0., 0.)
        self.quat = (0., 0., 0., 0.)
        self.mount_rotation = None if MountRotation.is_identity(mount_rotation) \
            else MountRotation(mount_rotation)
        self.poll_delay = poll_delay
        self.on = True

    def update(self):
        import time
        while self.on:
            self.poll()
            time.sleep(self.poll_delay)

    def poll(self):
        try:
            ax, ay, az = self.sensor.acceleration
            self.accel = (ax, ay, az)

            gx, gy, gz = self.sensor.gyro
            self.gyro = (gx, gy, gz)

            # Quaternions are ideal for avoiding gimbal lock during fusion
            qi, qj, qk, qr = self.sensor.quaternion
            self.quat = (qi, qj, qk, qr)

            if self.mount_rotation is not None:
                self.accel = self.mount_rotation.rotate_vector(self.accel)
                self.gyro = self.mount_rotation.rotate_vector(self.gyro)
                self.quat = self.mount_rotation.rotate_quaternion(self.quat)
        except Exception as e:
            print(f"Failed to read BNO08x: {e}")

    # Instead of returning flat scalars:
    # return self.accel['x'], self.accel['y'], self.accel['z'], self.gyro['x'] ...

    def run_threaded(self):
        accel = self.accel  # (ax, ay, az)
        gyro = self.gyro  # (gx, gy, gz)
        
        # If using the BNO08x, include the quaternion tuple as well
        if hasattr(self, 'quat'):
            quat = self.quat  # (qi, qj, qk, qr)
            return accel, gyro, quat
            
        return accel, gyro, self.temp

    def run(self):
        self.poll()
        return self.run_threaded()

    def shutdown(self):
        self.on = False


if __name__ == "__main__":
    iter = 0
    import sys

    sensor_type = SENSOR_MPU6050
    dlp_setting = DLP_SETTING_DISABLED
    if len(sys.argv) > 1:
        sensor_type = sys.argv[1]
    if len(sys.argv) > 2:
        dlp_setting = int(sys.argv[2])

    if sensor_type.lower() == 'bno08x':
        p = Bno08xIMU()
    else:
        p = IMU(sensor=sensor_type)

    while iter < 100:
        data = p.run()
        print(data)
        time.sleep(0.1)
        iter += 1
