"""Tests for the Beny Wifi sensor entities and platform setup."""
from unittest.mock import MagicMock, patch

import pytest

from custom_components.beny_wifi.const import (
    CHARGER_TYPE,
    DLB,
    DOMAIN,
    MODEL,
    SERIAL,
    SECTION_DEVICE,
    SECTION_DLB,
)
from custom_components.beny_wifi.sensor import (
    BenyWifiCurrentSensor,
    BenyWifiEnergySensor,
    BenyWifiPowerSensor,
    BenyWifiSensor,
    BenyWifiTemperatureSensor,
    async_setup_entry,
)
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import (
    UnitOfElectricCurrent,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
)

TEST_SERIAL = "1234567890"
TEST_MODEL = "BCP-AT1N-L"


def _make_coordinator(data: dict | None = None) -> MagicMock:
    """Create a coordinator mock with a data dict and healthy update state."""
    coordinator = MagicMock()
    coordinator.data = data if data is not None else {"charger_state": "charging"}
    coordinator.last_update_success = True
    coordinator.is_field_stale = MagicMock(return_value=False)
    return coordinator


def _make_sensor(sensor_cls, key, data):
    """Create a sensor wired to a mock coordinator."""
    coordinator = _make_coordinator(data)
    sensor = sensor_cls(coordinator, key, device_model=TEST_MODEL, serial=TEST_SERIAL)
    sensor.hass = MagicMock()
    return sensor


@pytest.mark.parametrize(
    ("sensor_cls", "key", "value", "unit"),
    [
        (BenyWifiPowerSensor, "power", 3.68, UnitOfPower.KILO_WATT),
        (BenyWifiCurrentSensor, "current1", 16, UnitOfElectricCurrent.AMPERE),
        (BenyWifiTemperatureSensor, "temperature", 50, UnitOfTemperature.CELSIUS),
        (BenyWifiEnergySensor, "total_kwh", 123.4, UnitOfEnergy.KILO_WATT_HOUR),
    ],
    ids=["power", "current", "temperature", "energy"],
)
def test_sensor_value_and_unit(sensor_cls, key, value, unit):
    """Typed sensors expose the coordinator value with the correct unit."""
    sensor = _make_sensor(sensor_cls, key, {key: value})

    assert sensor.native_value == value
    assert sensor.native_unit_of_measurement == unit
    assert sensor.unique_id == f"{TEST_SERIAL}_{key}"
    assert sensor.translation_key == key


@pytest.mark.parametrize(
    "sensor_cls",
    [BenyWifiSensor, BenyWifiPowerSensor, BenyWifiEnergySensor],
    ids=["base", "power", "energy"],
)
def test_sensor_device_info(sensor_cls):
    """Device info carries the serial identifier, manufacturer, and model."""
    sensor = _make_sensor(sensor_cls, "charger_state", {"charger_state": "standby"})

    with patch(
        "custom_components.beny_wifi.sensor.get_device_id",
        lambda hass, serial, model: f"Beny {model}",
    ):
        info = sensor.device_info

    assert info["identifiers"] == {(DOMAIN, TEST_SERIAL)}
    assert info["serial_number"] == TEST_SERIAL
    assert info["manufacturer"] == "ZJ Beny"
    assert info["model"] == TEST_MODEL
    assert info["name"] == f"Beny {TEST_MODEL}"


def test_sensor_missing_data_returns_none():
    """A key absent from the coordinator data yields no native value."""
    sensor = _make_sensor(BenyWifiSensor, "power", {"charger_state": "standby"})

    assert sensor.native_value is None


@pytest.mark.parametrize(
    ("key", "last_update_success", "stale", "expected_available"),
    [
        ("power", True, False, True),
        ("power", False, False, False),
        ("grid_power", True, False, True),
        ("grid_power", True, True, False),
        ("grid_power", False, False, False),
        ("house_power", True, True, False),
    ],
    ids=[
        "power_fresh",
        "power_unreachable",
        "dlb_fresh",
        "dlb_stale",
        "dlb_unreachable",
        "house_stale",
    ],
)
def test_power_sensor_availability(key, last_update_success, stale, expected_available):
    """DLB power fields go unavailable on their own stale counter; others on the coordinator."""
    sensor = _make_sensor(BenyWifiPowerSensor, key, {key: 1.0})
    sensor.coordinator.last_update_success = last_update_success
    sensor.coordinator.is_field_stale = MagicMock(return_value=stale)

    assert sensor.available is expected_available


@pytest.mark.parametrize(
    ("charger_type", "dlb", "expected_count"),
    [("1P", False, 12), ("3P", False, 16), ("1P", True, 16), ("3P", True, 20)],
    ids=["1p_no_dlb", "3p_no_dlb", "1p_dlb", "3p_dlb"],
)
@pytest.mark.asyncio
async def test_platform_setup_entity_counts(charger_type, dlb, expected_count):
    """The platform creates the right number of sensors per charger type and DLB."""
    hass = MagicMock()
    coordinator = _make_coordinator()
    live_coordinator = _make_coordinator()
    hass.data = {DOMAIN: {"entry_1": {"coordinator": coordinator, "live_coordinator": live_coordinator}}}
    config_entry = MagicMock()
    config_entry.entry_id = "entry_1"
    config_entry.data = {
        SECTION_DEVICE: {SERIAL: TEST_SERIAL, MODEL: TEST_MODEL, CHARGER_TYPE: charger_type},
        SECTION_DLB: {DLB: dlb},
    }
    added = []
    async_add_entities = added.extend

    await async_setup_entry(hass, config_entry, async_add_entities)

    assert len(added) == expected_count
    # Slow-changing sensors sit on the main coordinator, live ones on the live coordinator.
    for sensor in added:
        if sensor.key in ("power", "current1", "current2", "current3", "max_current",
                          "voltage1", "voltage2", "voltage3",
                          "grid_power", "solar_power", "ev_power", "house_power"):
            assert sensor.coordinator is live_coordinator, sensor.key
        else:
            assert sensor.coordinator is coordinator, sensor.key


@pytest.mark.asyncio
async def test_platform_setup_dlb_sensors_present():
    """With DLB enabled the four DLB power sensors are created on the live coordinator."""
    hass = MagicMock()
    hass.data = {
        DOMAIN: {
            "entry_1": {
                "coordinator": _make_coordinator(),
                "live_coordinator": _make_coordinator(),
            }
        }
    }
    config_entry = MagicMock()
    config_entry.entry_id = "entry_1"
    config_entry.data = {
        SECTION_DEVICE: {SERIAL: TEST_SERIAL, MODEL: TEST_MODEL, CHARGER_TYPE: "1P"},
        SECTION_DLB: {DLB: True},
    }
    added = []
    await async_setup_entry(hass, config_entry, added.extend)

    dlb_sensors = {s.key for s in added if s.key.endswith("_power")}
    assert dlb_sensors == {"grid_power", "solar_power", "ev_power", "house_power"}
    assert all(isinstance(s, BenyWifiPowerSensor) for s in added if s.key.endswith("_power"))


@pytest.mark.asyncio
async def test_platform_setup_current_device_class():
    """Current sensors carry the CURRENT device class for statistics."""
    hass = MagicMock()
    hass.data = {
        DOMAIN: {
            "entry_1": {
                "coordinator": _make_coordinator(),
                "live_coordinator": _make_coordinator(),
            }
        }
    }
    config_entry = MagicMock()
    config_entry.entry_id = "entry_1"
    config_entry.data = {
        SECTION_DEVICE: {SERIAL: TEST_SERIAL, MODEL: TEST_MODEL, CHARGER_TYPE: "1P"},
        SECTION_DLB: {DLB: False},
    }
    added = []
    await async_setup_entry(hass, config_entry, added.extend)

    current_sensors = [s for s in added if isinstance(s, BenyWifiCurrentSensor)]
    assert {s.key for s in current_sensors} == {"current1", "max_current"}
    assert all(s.device_class == SensorDeviceClass.CURRENT for s in current_sensors)
