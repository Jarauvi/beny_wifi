"""Tests for the Beny Wifi switch entities and platform setup."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.beny_wifi.const import (
    DLB,
    MODEL,
    SECTION_DEVICE,
    SECTION_DLB,
    SERIAL,
)
from custom_components.beny_wifi.switch import (
    BenyWifiDlbEnabledSwitch,
    BenyWifiExtremeModeSwitch,
    BenyWifiNightModeSwitch,
    async_setup_entry,
)

TEST_SERIAL = "1234567890"
TEST_MODEL = "BCP-AT1N-L"

DLB_CONFIG = {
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


def _make_coordinator(data=None, dlb_config=None) -> MagicMock:
    coordinator = MagicMock()
    coordinator.data = data if data is not None else {"dlb_config": dlb_config or DLB_CONFIG}
    coordinator._dlb_config = dlb_config if dlb_config is not None else dict(DLB_CONFIG)
    coordinator.async_set_dlb_config = AsyncMock()
    return coordinator


def _make_switch(switch_cls, key, coordinator=None):
    coordinator = coordinator or _make_coordinator()
    switch = switch_cls(coordinator, key, serial=TEST_SERIAL, device_model=TEST_MODEL)
    switch.hass = MagicMock()
    switch.async_write_ha_state = MagicMock()
    return switch, coordinator


@pytest.mark.parametrize(
    ("switch_cls", "key", "cache_field"),
    [
        (BenyWifiDlbEnabledSwitch, "dlb_enabled", "dlb_enabled"),
        (BenyWifiExtremeModeSwitch, "extreme_mode", "extreme"),
        (BenyWifiNightModeSwitch, "night_mode", "night"),
    ],
    ids=["dlb_enabled", "extreme_mode", "night_mode"],
)
def test_is_on_follows_cached_byte(switch_cls, key, cache_field):
    """Each switch reflects its own byte from the DLB config cache."""
    on_config = dict(DLB_CONFIG)
    on_config[cache_field] = 0x01
    on_switch, _ = _make_switch(switch_cls, key, _make_coordinator(dlb_config=on_config))
    off_config = dict(DLB_CONFIG)
    off_config[cache_field] = 0x00
    off_switch, _ = _make_switch(switch_cls, key, _make_coordinator(dlb_config=off_config))

    assert on_switch.is_on is True
    assert off_switch.is_on is False


def test_is_on_defaults_off_without_data():
    """Without coordinator data the cached-byte switches report off."""
    switch, _ = _make_switch(
        BenyWifiNightModeSwitch, "night_mode", _make_coordinator(data=None)
    )
    switch.coordinator.data = None

    assert switch.is_on is False


@pytest.mark.parametrize(
    ("switch_cls", "key", "method", "kwargs"),
    [
        (BenyWifiDlbEnabledSwitch, "dlb_enabled", "async_turn_on", {"dlb_enabled": True}),
        (BenyWifiDlbEnabledSwitch, "dlb_enabled", "async_turn_off", {"dlb_enabled": False}),
        (BenyWifiExtremeModeSwitch, "extreme_mode", "async_turn_on", {"extreme_mode": True}),
        (BenyWifiExtremeModeSwitch, "extreme_mode", "async_turn_off", {"extreme_mode": False}),
        (BenyWifiNightModeSwitch, "night_mode", "async_turn_on", {"night_mode": True}),
        (BenyWifiNightModeSwitch, "night_mode", "async_turn_off", {"night_mode": False}),
    ],
    ids=[
        "dlb_on", "dlb_off",
        "extreme_on", "extreme_off",
        "night_on", "night_off",
    ],
)
@pytest.mark.asyncio
async def test_turn_on_off_send_config(switch_cls, key, method, kwargs):
    """Toggling a switch resends the DLB config with only that field changed."""
    switch, coordinator = _make_switch(switch_cls, key)

    await getattr(switch, method)()

    coordinator.async_set_dlb_config.assert_awaited_once()
    assert coordinator.async_set_dlb_config.await_args.kwargs == kwargs


@pytest.mark.asyncio
async def test_optimistic_state_survives_until_refresh():
    """The switch reports the toggled state immediately, before the next poll."""
    switch, _ = _make_switch(
        BenyWifiExtremeModeSwitch, "extreme_mode", _make_coordinator(dlb_config={"extreme": 0x00})
    )

    await switch.async_turn_on()
    assert switch.is_on is True

    switch._handle_coordinator_update()
    assert switch._optimistic_state is None
    assert switch.is_on is False


def test_night_mode_attributes_expose_window():
    """The night mode switch exposes the configured window as state attributes."""
    switch, _ = _make_switch(BenyWifiNightModeSwitch, "night_mode")

    attrs = switch.extra_state_attributes
    assert attrs == {"night_start_hour": 22, "night_end_hour": 6}


def test_night_mode_attributes_empty_without_data():
    """Without coordinator data the night window attributes are omitted."""
    switch, _ = _make_switch(BenyWifiNightModeSwitch, "night_mode")
    switch.coordinator.data = None

    assert switch.extra_state_attributes == {}


def test_switch_metadata():
    """Switches expose the [serial]_[key] unique id and device info."""
    switch, _ = _make_switch(BenyWifiDlbEnabledSwitch, "dlb_enabled")

    assert switch.unique_id == f"{TEST_SERIAL}_dlb_enabled"
    assert switch.translation_key == "dlb_enabled"
    info = switch.device_info
    assert info["identifiers"] == {("beny_wifi", TEST_SERIAL)}
    assert info["manufacturer"] == "ZJ Beny"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("dlb", "expected_count"),
    [(False, 0), (True, 3)],
    ids=["no_dlb", "dlb"],
)
async def test_platform_setup_entity_counts(dlb, expected_count):
    """DLB switches are only created for DLB-equipped chargers."""
    hass = MagicMock()
    hass.data = {"beny_wifi": {"entry_1": {"coordinator": _make_coordinator()}}}
    config_entry = MagicMock()
    config_entry.entry_id = "entry_1"
    config_entry.data = {
        SECTION_DEVICE: {SERIAL: TEST_SERIAL, MODEL: TEST_MODEL},
        SECTION_DLB: {DLB: dlb},
    }

    added = []
    await async_setup_entry(hass, config_entry, added.extend)

    assert len(added) == expected_count
    if dlb:
        assert {s.key for s in added} == {"dlb_enabled", "extreme_mode", "night_mode"}
