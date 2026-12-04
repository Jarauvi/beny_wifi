"""Tests for the Beny Wifi binary sensor entities and platform setup."""
from unittest.mock import MagicMock

import pytest

from custom_components.beny_wifi.binary_sensor import (
    BenyWifiBinarySensor,
    async_setup_entry,
)
from custom_components.beny_wifi.const import MODEL, SECTION_DEVICE, SERIAL
from homeassistant.components.binary_sensor import BinarySensorDeviceClass

TEST_SERIAL = "1234567890"
TEST_MODEL = "BCP-AT1N-L"


def _make_coordinator(data: dict | None = None) -> MagicMock:
    """Create a coordinator mock with a data dict."""
    coordinator = MagicMock()
    coordinator.data = data if data is not None else {}
    return coordinator


def _make_sensor(key, data):
    """Create a binary sensor wired to a mock coordinator."""
    sensor = BenyWifiBinarySensor(
        _make_coordinator(data),
        key,
        BinarySensorDeviceClass.SAFETY,
        TEST_SERIAL,
        TEST_MODEL,
        icon="mdi:alert",
    )
    sensor.hass = MagicMock()
    return sensor


@pytest.mark.parametrize(
    ("key", "data", "expected"),
    [
        ("overload_fault", {"overload_fault": True}, True),
        ("overload_fault", {"overload_fault": False}, False),
        ("leakage_fault", {}, False),
        ("emergency_stop_fault", {"emergency_stop_fault": True}, True),
        ("high_temperature_fault", {"high_temperature_fault": False}, False),
    ],
    ids=["on", "off", "missing_key", "emergency_on", "high_temp_off"],
)
def test_is_on_reflects_coordinator_data(key, data, expected):
    """is_on reads the matching fault flag from the coordinator data."""
    assert _make_sensor(key, data).is_on is expected


def test_is_on_with_no_data():
    """Without coordinator data the sensor reports off, not an error."""
    sensor = BenyWifiBinarySensor(
        _make_coordinator(None),
        "overload_fault",
        BinarySensorDeviceClass.PROBLEM,
        TEST_SERIAL,
        TEST_MODEL,
    )
    sensor.hass = MagicMock()

    assert sensor.is_on is False


def test_sensor_metadata():
    """Unique id, translation key, device class and icon are exposed."""
    sensor = _make_sensor("leakage_fault", {})

    assert sensor.unique_id == f"{TEST_SERIAL}_leakage_fault"
    assert sensor.translation_key == "leakage_fault"
    assert sensor.device_class == BinarySensorDeviceClass.SAFETY
    assert sensor.icon == "mdi:alert"


def test_device_info():
    """Device info carries the serial identifier, manufacturer, and model."""
    sensor = _make_sensor("overload_fault", {})

    info = sensor.device_info
    assert info["identifiers"] == {("beny_wifi", TEST_SERIAL)}
    assert info["manufacturer"] == "ZJ Beny"
    assert info["model"] == TEST_MODEL
    assert info["serial_number"] == TEST_SERIAL


@pytest.mark.asyncio
async def test_platform_setup_creates_four_fault_sensors():
    """Platform setup wires exactly the four fault binary sensors to the coordinator."""
    hass = MagicMock()
    coordinator = _make_coordinator()
    hass.data = {"beny_wifi": {"entry_1": {"coordinator": coordinator}}}
    config_entry = MagicMock()
    config_entry.entry_id = "entry_1"
    config_entry.data = {
        SECTION_DEVICE: {SERIAL: TEST_SERIAL, MODEL: TEST_MODEL},
    }

    added = []
    await async_setup_entry(hass, config_entry, added.extend)

    assert {s.key for s in added} == {
        "emergency_stop_fault",
        "high_temperature_fault",
        "leakage_fault",
        "overload_fault",
    }
    assert all(s.coordinator is coordinator for s in added)
