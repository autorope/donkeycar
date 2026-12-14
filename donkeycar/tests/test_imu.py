import math
import sys
import types

import numpy as np
import pytest

from donkeycar.parts.gps_imu_fusion import EKFFusion
from donkeycar.parts.imu import IMU, Bno08xIMU, MountRotation
from donkeycar.templates.complete import add_imu

ACCEL = (1.0, 2.0, 9.81)
GYRO = (0.1, -0.2, 0.3)
MAG = (20.0, -5.0, 40.0)


def yaw_quaternion(yaw):
    """(i, j, k, real) quaternion of a rotation by yaw radians about z."""
    return 0.0, 0.0, math.sin(yaw / 2), math.cos(yaw / 2)


def quaternion_to_matrix(q):
    qi, qj, qk, qr = q
    return np.array([
        [1 - 2 * (qj * qj + qk * qk), 2 * (qi * qj - qk * qr), 2 * (qi * qk + qj * qr)],
        [2 * (qi * qj + qk * qr), 1 - 2 * (qi * qi + qk * qk), 2 * (qj * qk - qi * qr)],
        [2 * (qi * qk - qj * qr), 2 * (qj * qk + qi * qr), 1 - 2 * (qi * qi + qj * qj)]])


@pytest.fixture
def fake_bno08x(monkeypatch):
    """Fake board, busio and adafruit_bno08x modules returning fixed readings."""
    class FakeBNO08X:
        acceleration = ACCEL
        gyro = GYRO
        quaternion = yaw_quaternion(math.radians(30))

        def __init__(self, i2c, address):
            pass

        def enable_feature(self, feature):
            pass

    board = types.ModuleType('board')
    board.SCL, board.SDA = 'SCL', 'SDA'
    busio = types.ModuleType('busio')
    busio.I2C = lambda scl, sda: None
    bno08x = types.ModuleType('adafruit_bno08x')
    bno08x.BNO_REPORT_ACCELEROMETER = 1
    bno08x.BNO_REPORT_GYROSCOPE = 2
    bno08x.BNO_REPORT_ROTATION_VECTOR = 5
    bno08x_i2c = types.ModuleType('adafruit_bno08x.i2c')
    bno08x_i2c.BNO08X_I2C = FakeBNO08X
    for name, module in [('board', board), ('busio', busio), ('adafruit_bno08x', bno08x),
                         ('adafruit_bno08x.i2c', bno08x_i2c)]:
        monkeypatch.setitem(sys.modules, name, module)
    return FakeBNO08X


@pytest.fixture
def fake_mpu(monkeypatch):
    """Fake mpu6050 and mpu9250_jmdev modules returning fixed readings."""
    class FakeMPU6050:
        def __init__(self, addr):
            pass

        def get_all_data(self):
            accel = dict(zip('xyz', ACCEL))
            gyro = dict(zip('xyz', GYRO))
            return accel, gyro, 25.0

    class FakeMPU9250:
        def __init__(self, **kwargs):
            pass

        def calibrateMPU6500(self):
            pass

        def configure(self):
            pass

        def getAllData(self):
            # [timestamp, accel (g), gyro, ..., mag at 13-15, temperature]
            return [0.0, *(a / 9.8 for a in ACCEL), *GYRO, 0, 0, 0, 0, 0, 0, *MAG, 25.0]

    mpu6050 = types.ModuleType('mpu6050')
    mpu6050.mpu6050 = FakeMPU6050
    jmdev = types.ModuleType('mpu9250_jmdev')
    registers = types.ModuleType('mpu9250_jmdev.registers')
    for name in ['AK8963_ADDRESS', 'GFS_1000', 'AFS_4G', 'AK8963_BIT_16', 'AK8963_MODE_C100HZ']:
        setattr(registers, name, 0)
    registers.GRAVITY = 9.8
    mpu_9250 = types.ModuleType('mpu9250_jmdev.mpu_9250')
    mpu_9250.MPU9250 = FakeMPU9250
    for name, module in [('mpu6050', mpu6050), ('mpu9250_jmdev', jmdev),
                         ('mpu9250_jmdev.registers', registers), ('mpu9250_jmdev.mpu_9250', mpu_9250)]:
        monkeypatch.setitem(sys.modules, name, module)


def test_yaw_180_flips_x_and_y():
    rotation = MountRotation((0, 0, 180))
    np.testing.assert_allclose(rotation.rotate_vector((1.0, 2.0, 3.0)), (-1.0, -2.0, 3.0), atol=1e-12)


def test_yaw_90_maps_imu_x_to_car_left():
    rotation = MountRotation((0, 0, 90))
    np.testing.assert_allclose(rotation.rotate_vector((1.0, 0.0, 0.0)), (0.0, 1.0, 0.0), atol=1e-12)


def test_roll_90_maps_imu_z_to_car_y():
    # IMU rolled 90 degrees about the car's x axis: its z axis points to the right
    rotation = MountRotation((90, 0, 0))
    np.testing.assert_allclose(rotation.rotate_vector((0.0, 0.0, 1.0)), (0.0, -1.0, 0.0), atol=1e-12)
    np.testing.assert_allclose(rotation.rotate_vector((0.0, 1.0, 0.0)), (0.0, 0.0, 1.0), atol=1e-12)


def test_upside_down_gravity_points_up():
    rotation = MountRotation((180, 0, 0))
    np.testing.assert_allclose(rotation.rotate_vector((0.0, 0.0, -9.81)), (0.0, 0.0, 9.81), atol=1e-12)


def test_euler_angles_order():
    # yaw about z, then pitch about the new y, then roll about the new x
    roll, pitch, yaw = 10.0, -20.0, 30.0
    rotation = MountRotation((roll, pitch, yaw))
    rz = MountRotation((0, 0, yaw)).matrix
    ry = MountRotation((0, pitch, 0)).matrix
    rx = MountRotation((roll, 0, 0)).matrix
    np.testing.assert_allclose(rotation.matrix, rz @ ry @ rx, atol=1e-12)


def test_matrix_overrides_euler_angles():
    matrix = [[0, -1, 0], [1, 0, 0], [0, 0, 1]]
    rotation = MountRotation(matrix)
    np.testing.assert_array_equal(rotation.matrix, matrix)
    np.testing.assert_allclose(rotation.rotate_vector((1.0, 0.0, 0.0)), (0.0, 1.0, 0.0), atol=1e-12)


@pytest.mark.parametrize('rotation', [
    [[1, 0, 0], [0, 1, 0], [0, 0, -1]],     # reflection
    [[2, 0, 0], [0, 1, 0], [0, 0, 1]],      # not orthonormal
    (0, 0),                                 # wrong shape
])
def test_invalid_rotation_is_rejected(rotation):
    with pytest.raises(ValueError):
        MountRotation(rotation)


def test_dict_readings_keep_their_form():
    rotation = MountRotation((0, 0, 180))
    assert rotation.rotate_vector({'x': 1.0, 'y': 2.0, 'z': 3.0}) == pytest.approx({'x': -1.0, 'y': -2.0, 'z': 3.0})


def test_is_identity():
    assert MountRotation.is_identity(None)
    assert MountRotation.is_identity((0, 0, 0))
    assert MountRotation.is_identity(np.eye(3))
    assert not MountRotation.is_identity((0, 0, 180))


@pytest.mark.parametrize('mount', [(0, 0, 180), (0, 0, 90), (180, 0, 0), (0, 180, 0), (12, -34, 56)])
def test_quaternion_is_vehicle_orientation(mount):
    rotation = MountRotation(mount)
    rng = np.random.default_rng(0)
    for _ in range(10):
        q = rng.normal(size=4)
        imu_quat = tuple(q / np.linalg.norm(q))
        vehicle_quat = rotation.rotate_quaternion(imu_quat)
        # world_from_vehicle = world_from_imu @ imu_from_vehicle
        expected = quaternion_to_matrix(imu_quat) @ rotation.matrix.T
        np.testing.assert_allclose(quaternion_to_matrix(vehicle_quat), expected, atol=1e-12)


def test_bno08x_default_mount_is_unchanged(fake_bno08x):
    imu = Bno08xIMU()
    accel, gyro, quat = imu.run()
    assert accel == ACCEL
    assert gyro == GYRO
    assert quat == fake_bno08x.quaternion


def test_bno08x_mounted_backwards(fake_bno08x):
    imu = Bno08xIMU(mount_rotation=(0, 0, 180))
    accel, gyro, quat = imu.run()
    np.testing.assert_allclose(accel, (-ACCEL[0], -ACCEL[1], ACCEL[2]), atol=1e-12)
    np.testing.assert_allclose(gyro, (-GYRO[0], -GYRO[1], GYRO[2]), atol=1e-12)
    # The IMU's x axis is heading 30 degrees, so the car is heading 30 - 180 degrees
    yaw = EKFFusion()._quat_to_yaw(*quat)
    assert math.degrees(yaw) == pytest.approx(-150.0)


def test_mpu6050_mount_rotation(fake_mpu):
    accel, gyro, temp = IMU(sensor='mpu6050').run()
    assert accel == dict(zip('xyz', ACCEL))
    assert gyro == dict(zip('xyz', GYRO))
    accel, gyro, temp = IMU(sensor='mpu6050', mount_rotation=(0, 0, 180)).run()
    assert accel == pytest.approx({'x': -ACCEL[0], 'y': -ACCEL[1], 'z': ACCEL[2]})
    assert gyro == pytest.approx({'x': -GYRO[0], 'y': -GYRO[1], 'z': GYRO[2]})
    assert temp == 25.0


def test_mpu9250_mount_rotation(fake_mpu):
    imu = IMU(sensor='mpu9250', mount_rotation=(180, 0, 0))
    accel, gyro, temp = imu.run()
    np.testing.assert_allclose(accel, (ACCEL[0], -ACCEL[1], -ACCEL[2]), atol=1e-12)
    np.testing.assert_allclose(gyro, (GYRO[0], -GYRO[1], -GYRO[2]), atol=1e-12)
    np.testing.assert_allclose(imu.mag, (MAG[0], -MAG[1], -MAG[2]), atol=1e-12)


class FakeVehicle:
    def __init__(self):
        self.parts = []

    def add(self, part, **kwargs):
        self.parts.append(part)


@pytest.mark.parametrize('sensor', ['bno08x', 'mpu6050', 'mpu9250'])
def test_add_imu_passes_mount_rotation(fake_bno08x, fake_mpu, sensor):
    cfg = types.SimpleNamespace(HAVE_IMU=True, IMU_SENSOR=sensor, IMU_ADDRESS=0x68, IMU_DLP_CONFIG=0,
                                IMU_MOUNT_ROTATION=(0, 0, 180))
    imu = add_imu(FakeVehicle(), cfg)
    np.testing.assert_allclose(imu.mount_rotation.matrix, MountRotation((0, 0, 180)).matrix)
    # Configs created before IMU_MOUNT_ROTATION existed keep working
    del cfg.IMU_MOUNT_ROTATION
    assert add_imu(FakeVehicle(), cfg).mount_rotation is None
