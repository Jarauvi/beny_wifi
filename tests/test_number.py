"""Tests for the Beny Wifi number entities and platform setup."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.beny_wifi.const import (
    CONF_MAX_CURRENT_MAX,
    CONF_MAX_CURRENT_MIN,
    DLB,
    DLB_MODE,
    SECTION_CURRENT_LIMITS,
    SECTION_DEVICE,
    SECTION_DLB,
    SERIAL,
    MODEL,
)
from custom_components.beny_wifi.number import (
    BenyWifiHybridCurrentNumber,
    BenyWifiMaxCurrentNumber,
    BenyWifiNightEndNumber,
    BenyWifiNightStartNumber,
    async_setup_entry,
)
from custom_components.beny_wifi.coordinator import HYBRID_CURRENT_MAX, HYBRID_CURRENT_MIN
from homeassistant.components.number import NumberMode
from homeassistant.const import UnitOfElectricCurrent

TEST_SERIAL = "1234567890"
TEST_MODEL = "BCP-AT1N-L"


def _make_coordinator(data=None, dlb_config=None) -> MagicMock:
    coordinator = MagicMock()
    coordinator.data = data if data is not None else {"max_current": 16}
    coordinator._dlb_config = dlb_config if dlb_config is not None else {
        "dlb_enabled": 0x01,
        "extreme": 0x00,
        "dlb_mode": 0xFF,
        "night": 0x00,
        "night_start": 22,
        "night_end": 6,
        "hybrid_current": 16,
        "anti_overload": 0x00,
        "anti_overload_value": 63,
    }
    coordinator.async_set_dlb_config = AsyncMock()
    return coordinator


def _make_number(number_cls, key, coordinator=None, **kwargs):
    coordinator = coordinator or _make_coordinator()
    number = number_cls(coordinator, key, serial=TEST_SERIAL, device_model=TEST_MODEL, **kwargs)
    number.hass = MagicMock()
    number.async_write_ha_state = MagicMock()
    return number, coordinator


# --- Max Current Control ---


def test_max_current_reads_coordinator_value():
    """The slider shows the max current reported by the charger."""
    number, _ = _make_number(BenyWifiMaxCurrentNumber, "max_current_control")

    assert number.native_value == 16.0
    assert number.native_unit_of_measurement == UnitOfElectricCurrent.AMPERE
    assert number.mode == NumberMode.SLIDER


def test_max_current_falls_back_to_16_when_unreported():
    """Without a coordinator value the slider defaults to 16A."""
    number, _ = _make_number(
        BenyWifiMaxCurrentNumber, "max_current_control", _make_coordinator(data={})
    )

    assert number.native_value == 16.0


def test_max_current_invalid_coordinator_value_falls_back():
    """A non-numeric charger value falls back to the 16A default."""
    number, _ = _make_number(
        BenyWifiMaxCurrentNumber,
        "max_current_control",
        _make_coordinator(data={"max_current": "garbage"}),
    )

    assert number.native_value == 16.0


def test_max_current_honors_configured_bounds():
    """The safe-limits section of the setup defines the slider bounds."""
    number, _ = _make_number(
        BenyWifiMaxCurrentNumber,
        "max_current_control",
        min_value=8,
        max_value=20,
    )

    assert number.native_min_value == 8
    assert number.native_max_value == 20
    assert number.available is True


@pytest.mark.asyncio
async def test_max_current_set_stores_value_locally():
    """Setting the slider only stores the value locally until Send is pressed."""
    number, coordinator = _make_number(BenyWifiMaxCurrentNumber, "max_current_control")

    await number.async_set_native_value(20)

    assert number.native_value == 20.0
    coordinator.async_set_dlb_config.assert_not_awaited()


def test_max_current_local_value_wins_over_coordinator():
    """A locally stored slider value takes precedence over the polled value."""
    number, _ = _make_number(BenyWifiMaxCurrentNumber, "max_current_control")

    number._local_value = 24

    assert number.native_value == 24.0


# --- Hybrid Current Limit ---


def test_hybrid_current_reads_dlb_cache():
    """The hybrid slider reads its value from the coordinator's DLB config cache."""
    number, _ = _make_number(BenyWifiHybridCurrentNumber, "hybrid_current")

    assert number.native_value == 16.0
    assert number.native_min_value == HYBRID_CURRENT_MIN
    assert number.native_max_value == HYBRID_CURRENT_MAX


@pytest.mark.asyncio
async def test_hybrid_current_resends_when_in_hybrid_mode():
    """Changing the limit while in Hybrid mode immediately resends the config."""
    coordinator = _make_coordinator(dlb_config={"dlb_mode": 16, "hybrid_current": 10})
    number, coordinator = _make_number(
        BenyWifiHybridCurrentNumber, "hybrid_current", coordinator
    )

    await number.async_set_native_value(20)

    coordinator.async_set_dlb_config.assert_awaited_once_with(
        coordinator.async_set_dlb_config.await_args.args[0],
        dlb_mode=DLB_MODE.HYBRID,
        hybrid_current=20,
    )
    assert coordinator._dlb_config["hybrid_current"] == 20


@pytest.mark.asyncio
async def test_hybrid_current_stores_when_not_in_hybrid_mode():
    """Outside Hybrid mode the new limit is cached and applied on the next mode switch."""
    coordinator = _make_coordinator(dlb_config={"dlb_mode": 0xFF, "hybrid_current": 10})
    number, coordinator = _make_number(
        BenyWifiHybridCurrentNumber, "hybrid_current", coordinator
    )

    await number.async_set_native_value(24)

    coordinator.async_set_dlb_config.assert_not_awaited()
    assert coordinator._dlb_config["hybrid_current"] == 24


# --- Night Mode hours ---


@pytest.mark.parametrize(
    ("number_cls", "key", "cache_key", "default"),
    [
        (BenyWifiNightStartNumber, "night_start_hour", "night_start", 22),
        (BenyWifiNightEndNumber, "night_end_hour", "night_end", 6),
    ],
    ids=["night_start", "night_end"],
)
def test_night_hours_read_dlb_cache(number_cls, key, cache_key, default):
    """Night hour numbers read from the DLB cache and default sensibly."""
    number, _ = _make_number(number_cls, key)
    assert number.native_value == float(default)

    empty_number, _ = _make_number(number_cls, key, _make_coordinator(dlb_config={}))
    assert empty_number.native_value == float(default)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("number_cls", "field"),
    [
        (BenyWifiNightStartNumber, "night_start"),
        (BenyWifiNightEndNumber, "night_end"),
    ],
    ids=["night_start", "night_end"],
)
async def test_night_hours_send_config(number_cls, field):
    """Changing a night hour resends the DLB config with the new hour."""
    number, coordinator = _make_number(number_cls, "night_start_hour")

    await number.async_set_native_value(5)

    coordinator.async_set_dlb_config.assert_awaited_once()
    assert coordinator.async_set_dlb_config.await_args.kwargs[field] == 5


# --- Platform setup ---


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("dlb", "expected_keys"),
    [
        (False, {"max_current_control"}),
        (
            True,
            {"max_current_control", "hybrid_current", "night_start_hour", "night_end_hour"},
        ),
    ],
    ids=["no_dlb", "dlb"],
)
async def test_platform_setup_entity_counts(dlb, expected_keys):
    """DLB numbers are only created for DLB-equipped chargers."""
    hass = MagicMock()
    hass.data = {"beny_wifi": {"entry_1": {"coordinator": _make_coordinator()}}}
    config_entry = MagicMock()
    config_entry.entry_id = "entry_1"
    config_entry.data = {
        SECTION_DEVICE: {SERIAL: TEST_SERIAL, MODEL: TEST_MODEL},
        SECTION_CURRENT_LIMITS: {CONF_MAX_CURRENT_MIN: 6, CONF_MAX_CURRENT_MAX: 32},
        SECTION_DLB: {DLB: dlb},
    }

    added = []

    def async_add_entities(ents, **kwargs):
        added.extend(ents)

    await async_setup_entry(hass, config_entry, async_add_entities)

    assert {n.key for n in added} == expected_keys


def test_unique_ids_and_translation_keys():
    """All numbers expose the [serial]_[key] unique id and their translation key."""
    for cls, key in [
        (BenyWifiMaxCurrentNumber, "max_current_control"),
        (BenyWifiHybridCurrentNumber, "hybrid_current"),
        (BenyWifiNightStartNumber, "night_start_hour"),
        (BenyWifiNightEndNumber, "night_end_hour"),
    ]:
        number, _ = _make_number(cls, key)
        assert number.unique_id == f"{TEST_SERIAL}_{key}"
        assert number.translation_key == key
