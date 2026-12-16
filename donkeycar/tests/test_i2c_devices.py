"""
Tests for the OLED display and BNO08x IMU parts, and the UNOQ_I2C_BUS setting,
against a fake MCU and fake devices (tests/unoq_fake.py).

Those marked `real_drivers` run Adafruit's own drivers and are skipped where
they are not installed:
    pip install adafruit-circuitpython-ssd1306 adafruit-circuitpython-bno08x
"""
from types import ModuleType, SimpleNamespace
from typing import Any, Iterator, List, Tuple
import importlib.util
import os
import sys
import threading
import time

import pytest

pytest.importorskip("msgpack")

import donkeycar as dk  # noqa: E402
from donkeycar.parts import unoq_bridge  # noqa: E402
from donkeycar.parts.unoq import UnoQI2C  # noqa: E402
from donkeycar.templates import complete  # noqa: E402

from .unoq_fake import FakeBno08x, FakeMCU, FakeSSD1306, wait_until  # noqa: E402

real_drivers = pytest.mark.skipif(
    not all(importlib.util.find_spec(name) for name in ("adafruit_ssd1306", "adafruit_bno08x")),
    reason="Adafruit's display and IMU drivers are not installed")

TEMPLATES = os.path.join(os.path.dirname(complete.__file__))


@pytest.fixture
def mcu(monkeypatch: pytest.MonkeyPatch) -> FakeMCU:
    """Also what every shared_bridge() returns."""
    fake = FakeMCU()
    monkeypatch.setattr(unoq_bridge, "shared_bridge", lambda address=None: fake)
    return fake


@pytest.fixture
def display(mcu: FakeMCU) -> FakeSSD1306:
    device = FakeSSD1306()
    mcu.i2c_devices[(0, 0x3C)] = device
    return device


@pytest.fixture
def imu_chip(mcu: FakeMCU) -> FakeBno08x:
    device = FakeBno08x()
    mcu.i2c_devices[(0, 0x4A)] = device
    return device


@pytest.fixture
def no_board(monkeypatch: pytest.MonkeyPatch) -> None:
    """`import board` fails, as it does on a UNO Q."""
    monkeypatch.setitem(sys.modules, "board", None)


class StubDisplay:
    """Stands in for the driver's display, where Adafruit's is not needed."""
    width = 128

    def __init__(self, width: int, height: int, i2c: Any) -> None:
        self.i2c = i2c
        self.shown = 0
        self.inits = 0
        self.fail = False
        self.rotation = 0

    def init_display(self) -> None:
        if self.fail:
            raise OSError("no display")
        self.inits += 1

    def fill(self, colour: int) -> None: ...
    def image(self, image: Any) -> None: ...

    def show(self) -> None:
        if self.fail:
            raise OSError("no display")
        self.shown += 1


@pytest.fixture
def oled(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    """parts/oled.py with a stub driver, whether or not the real one is here."""
    driver = ModuleType("adafruit_ssd1306")
    driver.SSD1306_I2C = StubDisplay        # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "adafruit_ssd1306", driver)
    sys.modules.pop("donkeycar.parts.oled", None)
    import donkeycar.parts.oled as module
    monkeypatch.setattr(module.OLEDPart, "REFRESH_S", 0.02)
    yield module
    sys.modules.pop("donkeycar.parts.oled", None)
    if hasattr(dk.parts, "oled"):
        delattr(dk.parts, "oled")


class StubBus:
    closed = 0

    def deinit(self) -> None:
        self.closed += 1


#
# ----- the display part -----
#
def test_display_uses_the_boards_own_bus_by_default(oled: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    made: List[Tuple[str, str]] = []

    def bus(scl: str, sda: str) -> str:
        made.append((scl, sda))
        return "the board's bus"
    monkeypatch.setitem(sys.modules, "board", SimpleNamespace(SCL="SCL", SDA="SDA"))
    monkeypatch.setitem(sys.modules, "busio", SimpleNamespace(I2C=bus))
    part = oled.OLEDPart(0, 1)
    assert made == [("SCL", "SDA")]
    assert part.oled.display.i2c == "the board's bus"
    part.shutdown()


def run_display(part: Any) -> threading.Thread:
    thread = threading.Thread(target=part.update, daemon=True)
    thread.start()
    return thread


def test_given_bus_redraws_only_when_the_text_changes(oled: ModuleType, no_board: None) -> None:
    bus = StubBus()
    part = oled.OLEDPart(0, 1, i2c=bus)
    thread = run_display(part)
    display = part.oled.display
    assert wait_until(lambda: display.shown == 2)       # cleared, then first text
    time.sleep(0.2)
    assert display.shown == 2
    part.run_threaded(True, 7, "user")
    assert wait_until(lambda: display.shown == 3)
    part.shutdown()
    thread.join(1)
    assert not thread.is_alive()
    assert bus.closed == 1


def test_display_comes_back_after_a_fault(oled: ModuleType, no_board: None) -> None:
    """Also set up again, as it may have lost power."""
    part = oled.OLEDPart(0, 1, i2c=StubBus())
    display = part.oled.display
    thread = run_display(part)
    assert wait_until(lambda: display.shown == 2)
    display.fail = True
    part.run_threaded(False, 8, "user")
    time.sleep(0.1)
    assert thread.is_alive()
    display.fail = False
    assert wait_until(lambda: display.shown == 3)
    assert display.inits == 1
    part.shutdown()


#
# ----- the setting -----
#
@pytest.mark.parametrize("name", ["cfg_complete.py", "cfg_path_follow.py", "cfg_cv_control.py"])
def test_setting_is_off_by_default(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(unoq_bridge, "shared_bridge", lambda *args: pytest.fail("no bridge wanted"))
    cfg = dk.load_config(os.path.join(TEMPLATES, name))
    assert cfg.UNOQ_I2C_BUS is None
    assert complete.configured_i2c(cfg) is None


def test_setting_absent_is_off() -> None:
    """A car made before the setting existed."""
    assert complete.configured_i2c(SimpleNamespace()) is None


def test_setting_picks_the_bus(mcu: FakeMCU) -> None:
    i2c = complete.configured_i2c(SimpleNamespace(UNOQ_I2C_BUS=2))
    assert isinstance(i2c, UnoQI2C) and i2c.bus == 2
    i2c.deinit()


def test_other_imus_are_refused(mcu: FakeMCU) -> None:
    cfg = SimpleNamespace(HAVE_IMU=True, IMU_SENSOR="mpu6050", IMU_ADDRESS=0x68, IMU_DLP_CONFIG=0, UNOQ_I2C_BUS=0)
    with pytest.raises(ValueError, match="mpu6050"):
        complete.add_imu(dk.Vehicle(), cfg)


#
# ----- fewer transfers for the IMU -----
#
def test_header_is_read_once_per_packet(mcu: FakeMCU, imu_chip: FakeBno08x) -> None:
    from donkeycar.parts.imu import _ReadHeaderOnce
    bus = _ReadHeaderOnce(UnoQI2C(0, bridge=mcu))
    assert bus.try_lock()                       # the rest of the bus passes through
    bus.unlock()
    header, packet = bytearray(4), bytearray(20)

    def transfers() -> int:
        return len(mcu.named("i2c_transfer"))

    bus.readfrom_into(0x4A, header)             # nothing waiting: ask each time
    bus.readfrom_into(0x4A, header)
    assert transfers() == 2
    for value in (1, 2):
        imu_chip.packets.append(bytes([20, 0, 3, value]) + bytes([value]) * 16)
    for value in (1, 2):
        before = transfers()
        bus.readfrom_into(0x4A, header)
        bus.readfrom_into(0x4A, packet, end=4)  # as the driver does, into its big buffer
        assert header == packet[:4] == bytes([20, 0, 3, value])
        bus.readfrom_into(0x4A, packet, end=20)
        assert packet == bytes([20, 0, 3, value]) + bytes([value]) * 16
        assert transfers() == before + 2


#
# ----- Adafruit's own drivers -----
#
@real_drivers
def test_real_display_driver(mcu: FakeMCU, display: FakeSSD1306, no_board: None) -> None:
    from donkeycar.parts.oled import OLEDPart
    part = OLEDPart(0, 1, i2c=UnoQI2C(0, bridge=mcu))
    assert display.is_on
    part.run_threaded(False, 3, "user")
    part.update_slots()
    assert any(display.frames[-1])              # some pixels are lit
    part.shutdown()
    assert mcu.call("pin_mode", 20, 0) == 0     # the pins are free again


@real_drivers
def test_real_imu_driver(mcu: FakeMCU, imu_chip: FakeBno08x, no_board: None) -> None:
    from donkeycar.parts.imu import Bno08xIMU
    imu = Bno08xIMU(i2c=UnoQI2C(0, bridge=mcu), report_interval_us=100_000)
    assert imu_chip.interval == {1: 0.1, 2: 0.1, 5: 0.1}
    time.sleep(0.15)
    accel, gyro, quat = imu.run()
    assert accel == (1.0, 2.0, 10.0)
    assert gyro == (1.0, -1.0, 0.5)
    assert quat == (0.0, 0.0, 0.0, 1.0)
    imu.shutdown()


@real_drivers
def test_drive_with_both(mcu: FakeMCU, display: FakeSSD1306, imu_chip: FakeBno08x, no_board: None,
                         tmp_path: Any) -> None:
    """The complete template, with nothing but this in myconfig.py."""
    from donkeycar.management.base import CreateCar
    path = str(tmp_path / "car")
    CreateCar().create_car(path=path, template="complete", overwrite=True)
    with open(os.path.join(path, "myconfig.py"), "wt") as myconfig:
        myconfig.write("CAMERA_TYPE = 'MOCK'\n"
                       "DRIVE_TRAIN_TYPE = 'None'\n"
                       "UNOQ_I2C_BUS = 0\n"
                       "USE_SSD1306_128_32 = True\n"
                       "HAVE_IMU = True\n"
                       "IMU_SENSOR = 'bno08x'\n"
                       "IMU_ADDRESS = 0x4A\n")
    cfg = dk.load_config(os.path.join(path, "config.py"))
    cfg.MAX_LOOPS = 20
    complete.drive(cfg=cfg)
    assert any(any(frame) for frame in display.frames)
    assert imu_chip.reports_sent > 0
    assert len(mcu.named("i2c_open")) == 1      # one bus, shared
