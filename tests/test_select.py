"""Tests for the Beny Wifi select entities and platform setup."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.beny_wifi.const import (
    CONF_RFID_ENABLED,
    DLB,
    DLB_MODE,
    MODEL,
    SECTION_DEVICE,
    SECTION_DLB,
    SERIAL,
)
from custom_components.beny_wifi.select import (
    BenyWifiChargingModeSelect,
    BenyWifiDlbModeSelect,
    async_setup_entry,
)

TEST_SERIAL = "1234567890"
TEST_MODEL = "BCP-AT1N-L"


def _make_coordinator(charge_control=None, dlb_config=None) -> MagicMock:
    coordinator = MagicMock()
    coordinator._charge_control = charge_control if charge_control is not None else {
        "rfid_control": False,
        "app_control": False,
    }
    coordinator._dlb_config = dlb_config if dlb_config is not None else {"dlb_mode": 0xFF}
    coordinator.async_set_charging_mode = AsyncMock()
    coordinator.async_set_dlb_config = AsyncMock()
    return coordinator


def _make_charging_mode_select(coordinator=None, rfid_enabled=False):
    coordinator = coordinator or _make_coordinator()
    select = BenyWifiChargingModeSelect(
        coordinator,
        "charging_mode",
        serial=TEST_SERIAL,
        device_model=TEST_MODEL,
        rfid_enabled=rfid_enabled,
    )
    select.hass = MagicMock()
    select.async_write_ha_state = MagicMock()
    return select, coordinator


def _make_dlb_mode_select(coordinator=None):
    coordinator = coordinator or _make_coordinator()
    select = BenyWifiDlbModeSelect(
        coordinator,
        "dlb_mode",
        serial=TEST_SERIAL,
        device_model=TEST_MODEL,
    )
    select.hass = MagicMock()
    select.async_write_ha_state = MagicMock()
    return select, coordinator


# --- Charging Mode select ---


def test_charging_mode_options_without_rfid():
    """Without RFID support the RFID option is not offered."""
    select, _ = _make_charging_mode_select()

    assert select.options == ["plug_and_play", "app_control"]


def test_charging_mode_options_with_rfid():
    """With RFID support the RFID option sits between plug-and-play and app control."""
    select, _ = _make_charging_mode_select(rfid_enabled=True)

    assert select.options == ["plug_and_play", "rfid_control", "app_control"]


@pytest.mark.parametrize(
    ("charge_control", "expected"),
    [
        ({"rfid_control": False, "app_control": False}, "plug_and_play"),
        ({"rfid_control": False, "app_control": True}, "app_control"),
        ({"rfid_control": True, "app_control": False}, "rfid_control"),
    ],
    ids=["plug_and_play", "app_control", "rfid_control"],
)
def test_charging_mode_current_option(charge_control, expected):
    """The current option is derived from the coordinator's access flags."""
    select, _ = _make_charging_mode_select(_make_coordinator(charge_control))

    assert select.current_option == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("option", "kwargs"),
    [
        ("plug_and_play", {"plug_and_play": True}),
        ("app_control", {"app_control": True}),
        ("rfid_control", {"rfid_control": True}),
    ],
    ids=["plug_and_play", "app_control", "rfid_control"],
)
async def test_charging_mode_select_sends_mode(option, kwargs):
    """Selecting a mode forwards it to the coordinator and snaps optimistically."""
    select, coordinator = _make_charging_mode_select()

    await select.async_select_option(option)

    coordinator.async_set_charging_mode.assert_awaited_once()
    assert coordinator.async_set_charging_mode.await_args.kwargs == kwargs
    assert select.current_option == option


def test_charging_mode_coordinator_update_clears_optimistic_state():
    """A coordinator refresh re-syncs the select with the charger's state."""
    coordinator = _make_coordinator({"rfid_control": False, "app_control": False})
    select, _ = _make_charging_mode_select(coordinator)
    select._optimistic_option = "app_control"

    select._handle_coordinator_update()

    assert select._optimistic_option is None
    assert select.current_option == "plug_and_play"


def test_charging_mode_device_info():
    """Device info carries the serial identifier, manufacturer, and model."""
    select, _ = _make_charging_mode_select()

    info = select.device_info
    assert info["identifiers"] == {("beny_wifi", TEST_SERIAL)}
    assert info["manufacturer"] == "ZJ Beny"
    assert info["model"] == TEST_MODEL


# --- DLB Mode select ---


@pytest.mark.parametrize(
    ("raw_mode", "expected"),
    [
        (0x00, "pure_pv"),
        (0x63, "full_speed"),
        (0xFF, "dlb_box"),
        (16, "hybrid"),
        (98, "hybrid"),
    ],
    ids=["pure_pv", "full_speed", "dlb_box", "hybrid_min", "hybrid_max"],
)
def test_dlb_mode_current_option_from_raw_byte(raw_mode, expected):
    """The DLB mode byte is mapped to its label; 1–98 means Hybrid with that limit."""
    select, _ = _make_dlb_mode_select(_make_coordinator(dlb_config={"dlb_mode": raw_mode}))

    assert select.current_option == expected


def test_dlb_mode_defaults_to_dlb_box_without_data():
    """Without a cached mode the select falls back to the safe DLB Box default."""
    select, _ = _make_dlb_mode_select(_make_coordinator(dlb_config={}))

    assert select.current_option == "dlb_box"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "expected_mode"),
    [
        ("pure_pv", DLB_MODE.PURE_PV),
        ("hybrid", DLB_MODE.HYBRID),
        ("full_speed", DLB_MODE.FULL_SPEED),
        ("dlb_box", DLB_MODE.DLB_BOX),
    ],
    ids=["pure_pv", "hybrid", "full_speed", "dlb_box"],
)
async def test_dlb_mode_select_sends_mode(label, expected_mode):
    """Selecting a DLB mode label sends the matching DLB_MODE enum value."""
    select, coordinator = _make_dlb_mode_select()

    await select.async_select_option(label)

    coordinator.async_set_dlb_config.assert_awaited_once()
    assert coordinator.async_set_dlb_config.await_args.kwargs["dlb_mode"] is expected_mode
    assert select.current_option == label


def test_dlb_mode_coordinator_update_clears_optimistic_state():
    """A coordinator refresh re-syncs the select with the charger's DLB config."""
    coordinator = _make_coordinator(dlb_config={"dlb_mode": 0x00})
    select, _ = _make_dlb_mode_select(coordinator)
    select._optimistic_label = "full_speed"

    select._handle_coordinator_update()

    assert select._optimistic_label is None
    assert select.current_option == "pure_pv"


# --- Platform setup ---


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("dlb", "rfid_enabled", "expected_keys"),
    [
        (False, False, {"charging_mode"}),
        (True, False, {"charging_mode", "dlb_mode"}),
        (False, True, {"charging_mode"}),
        (True, True, {"charging_mode", "dlb_mode"}),
    ],
    ids=["no_dlb", "dlb", "rfid_only", "dlb_and_rfid"],
)
async def test_platform_setup_entity_counts(dlb, rfid_enabled, expected_keys):
    """The DLB select only exists for DLB chargers; the charging mode always exists."""
    hass = MagicMock()
    hass.data = {"beny_wifi": {"entry_1": {"coordinator": _make_coordinator()}}}
    config_entry = MagicMock()
    config_entry.entry_id = "entry_1"
    config_entry.data = {
        SECTION_DEVICE: {
            SERIAL: TEST_SERIAL,
            MODEL: TEST_MODEL,
            CONF_RFID_ENABLED: rfid_enabled,
        },
        SECTION_DLB: {DLB: dlb},
    }

    added = []
    await async_setup_entry(hass, config_entry, added.extend)

    assert {s.key for s in added} == expected_keys


@pytest.mark.asyncio
async def test_platform_setup_charging_mode_gets_rfid_flag():
    """The RFID support flag from setup reaches the charging mode select."""
    hass = MagicMock()
    hass.data = {"beny_wifi": {"entry_1": {"coordinator": _make_coordinator()}}}
    config_entry = MagicMock()
    config_entry.entry_id = "entry_1"
    config_entry.data = {
        SECTION_DEVICE: {
            SERIAL: TEST_SERIAL,
            MODEL: TEST_MODEL,
            CONF_RFID_ENABLED: True,
        },
        SECTION_DLB: {DLB: False},
    }

    added = []
    await async_setup_entry(hass, config_entry, added.extend)

    charging_mode = next(s for s in added if s.key == "charging_mode")
    assert charging_mode.options == ["plug_and_play", "rfid_control", "app_control"]
