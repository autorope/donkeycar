"""
Tests for UnoQI2C in parts/unoq.py, against a fake MCU (tests/unoq_fake.py),
so no board is needed.
"""
import errno
from typing import Any, Callable, List

import pytest

pytest.importorskip("msgpack")

from donkeycar.parts import unoq_bridge  # noqa: E402
from donkeycar.parts.unoq import UnoQI2C, shared_i2c  # noqa: E402
from donkeycar.parts.unoq_bridge import UnoQBridgeError  # noqa: E402

from .unoq_fake import FakeMCU, FakeRegisters  # noqa: E402


@pytest.fixture
def device() -> FakeRegisters:
    return FakeRegisters()


@pytest.fixture
def mcu(device: FakeRegisters) -> FakeMCU:
    fake = FakeMCU()
    fake.i2c_devices[(0, 0x40)] = device
    return fake


@pytest.fixture
def i2c(mcu: FakeMCU) -> UnoQI2C:
    return UnoQI2C(0, bridge=mcu)


def test_scan_finds_the_device(i2c: UnoQI2C) -> None:
    assert i2c.scan() == [0x40]


def test_short_transfers_take_one_call_each(mcu: FakeMCU, i2c: UnoQI2C) -> None:
    i2c.writeto(0x40, b"\x06\x12\x34")
    result = bytearray(2)
    i2c.writeto_then_readfrom(0x40, b"\x06", result)
    assert result == b"\x12\x34"
    assert mcu.named("i2c_transfer") == [(0, 0x40, b"\x06\x12\x34", 0), (0, 0x40, b"\x06", 2)]


@pytest.mark.parametrize("size", [63, 64, 65, 128, 129, 1024, 1100])
def test_long_write_is_one_transfer_on_the_wire(i2c: UnoQI2C, device: FakeRegisters, size: int) -> None:
    """A display's 1025 bytes must not be cut up: only the first has its control byte."""
    data = bytes(n * 7 % 251 for n in range(size))
    i2c.writeto(0x40, data)
    assert device.transfers == [(data, 0)]


@pytest.mark.parametrize("size", [1, 64, 65, 200, 1100])
def test_long_read_is_one_transfer_on_the_wire(i2c: UnoQI2C, device: FakeRegisters, size: int) -> None:
    device.registers[:] = bytes(range(256))
    result = bytearray(size)
    i2c.writeto_then_readfrom(0x40, b"\x05", result)
    assert result == bytes((5 + n) % 256 for n in range(size))
    assert device.transfers == [(b"\x05", size)]


def test_long_write_and_long_read_together(i2c: UnoQI2C, device: FakeRegisters) -> None:
    out = b"\x00" + bytes(range(256))
    result = bytearray(100)
    i2c.writeto_then_readfrom(0x40, out, result)
    assert device.transfers == [(out, 100)]
    assert result == bytes(range(100))


def test_start_and_end_pick_part_of_the_buffers(i2c: UnoQI2C, device: FakeRegisters) -> None:
    """Adafruit's drivers reuse one buffer and pass ranges of it."""
    i2c.writeto(0x40, b"xx\x06\x11\x22yy", start=2, end=5)
    assert device.transfers[-1] == (b"\x06\x11\x22", 0)
    result = bytearray(b"......")
    i2c.writeto_then_readfrom(0x40, b"x\x06", result, out_start=1, in_start=2, in_end=4)
    assert result == b"..\x11\x22.."
    i2c.writeto(0x40, b"\x06")
    view = bytearray(3)
    i2c.readfrom_into(0x40, memoryview(view), end=1)
    assert view == b"\x11\x00\x00"


TRANSFERS: List[Callable[[UnoQI2C], Any]] = [
    lambda i2c: i2c.writeto(0x41, b""),
    lambda i2c: i2c.writeto(0x41, b"\x00"),
    lambda i2c: i2c.writeto(0x41, bytes(1025)),
    lambda i2c: i2c.readfrom_into(0x41, bytearray(1)),
    lambda i2c: i2c.readfrom_into(0x41, bytearray(300)),
]


@pytest.mark.parametrize("transfer", TRANSFERS)
def test_no_device_is_an_os_error(i2c: UnoQI2C, transfer: Callable[[UnoQI2C], Any]) -> None:
    with pytest.raises(OSError, match="0x41") as e:
        transfer(i2c)
    assert e.value.errno == errno.EIO


def test_bridge_failure_is_an_os_error_and_not_retried(mcu: FakeMCU, i2c: UnoQI2C) -> None:
    mcu.fail = "Timed out"
    with pytest.raises(OSError, match="Timed out"):
        i2c.writeto(0x40, b"\x00\x01")
    assert len(mcu.named("i2c_transfer")) == 1


def test_works_after_an_mcu_reset(mcu: FakeMCU, i2c: UnoQI2C, device: FakeRegisters) -> None:
    mcu.reset()
    i2c.writeto(0x40, b"\x06\x55")
    assert device.registers[6] == 0x55


def test_reset_part_way_sends_nothing(mcu: FakeMCU, i2c: UnoQI2C, device: FakeRegisters,
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """Half a display frame must not go out as if it were a whole one."""
    real = mcu.call

    def call(method: str, *params: Any, **kwargs: Any) -> Any:
        if method == "i2c_fill" and params[0] == 128:
            mcu.reset()
        return real(method, *params, **kwargs)
    monkeypatch.setattr(mcu, "call", call)
    with pytest.raises(OSError) as e:
        i2c.writeto(0x40, bytes(300))
    assert e.value.errno == errno.ENODATA
    assert device.transfers == []


def test_lock_is_like_busio(i2c: UnoQI2C) -> None:
    assert i2c.try_lock()
    assert not i2c.try_lock()
    i2c.unlock()
    assert i2c.try_lock()
    i2c.unlock()
    with pytest.raises(ValueError):
        i2c.unlock()


def test_pins_are_claimed_and_given_back(mcu: FakeMCU) -> None:
    with UnoQI2C(0, bridge=mcu):
        assert mcu.call("pin_mode", 20, 0) == -errno.EBUSY
    assert mcu.call("pin_mode", 20, 0) == 0


def test_pins_in_use_are_refused(mcu: FakeMCU) -> None:
    mcu.call("pin_mode", 21, 1)
    with pytest.raises(RuntimeError, match="D21"):
        UnoQI2C(0, bridge=mcu)
    UnoQI2C(2, bridge=mcu)      # other pins


@pytest.mark.parametrize("bus", [-1, 3, "0", None, True])
def test_unknown_bus(mcu: FakeMCU, bus: Any) -> None:
    with pytest.raises(ValueError, match="bus"):
        UnoQI2C(bus, bridge=mcu)
    assert mcu.calls == []


def test_bad_transfers_never_reach_the_mcu(mcu: FakeMCU, i2c: UnoQI2C) -> None:
    before = len(mcu.calls)
    with pytest.raises(ValueError, match="address"):
        i2c.writeto(0x80, b"")
    with pytest.raises(ValueError, match="1100"):
        i2c.writeto(0x40, bytes(1101))
    with pytest.raises(ValueError, match="1100"):
        i2c.readfrom_into(0x40, bytearray(1101))
    assert len(mcu.calls) == before


def test_old_sketch_says_to_flash_again(mcu: FakeMCU) -> None:
    mcu.old_sketch = True
    with pytest.raises(RuntimeError, match="Flash arduino/unoq_pins/ again"):
        UnoQI2C(0, bridge=mcu)


def test_uses_the_shared_connection(mcu: FakeMCU, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(unoq_bridge, "shared_bridge", lambda: mcu)
    assert UnoQI2C(0).scan() == [0x40]


def test_shared_bus_is_one_object_until_closed(mcu: FakeMCU, monkeypatch: pytest.MonkeyPatch) -> None:
    """Devices on one bus must share its lock."""
    monkeypatch.setattr(unoq_bridge, "shared_bridge", lambda address: mcu)
    first = shared_i2c(0)
    assert shared_i2c(0) is first
    assert shared_i2c(2) is not first
    first.deinit()
    assert shared_i2c(0) is not first


def test_closed_bus_is_not_opened_again_by_a_late_transfer(mcu: FakeMCU, i2c: UnoQI2C) -> None:
    i2c.deinit()
    i2c.deinit()
    with pytest.raises(OSError, match="closed"):
        i2c.writeto(0x40, b"\x00")
    assert mcu.call("pin_mode", 20, 1) == 0


def test_deinit_survives_a_dead_bridge(mcu: FakeMCU, i2c: UnoQI2C) -> None:
    mcu.fail = "Bridge is closed"
    i2c.deinit()


def test_other_start_errors_are_not_hidden(mcu: FakeMCU) -> None:
    mcu.fail = "Timed out"
    with pytest.raises(UnoQBridgeError, match="Timed out"):
        UnoQI2C(0, bridge=mcu)
