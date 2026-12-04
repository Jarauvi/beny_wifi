"""Tests for the Beny Wifi integration setup, unload, and migration."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.beny_wifi import (
    DOMAIN,
    _async_register_card,
    async_migrate_entry,
    async_setup_entry,
    async_unload_entry,
)
from custom_components.beny_wifi.const import (
    CONF_ANTI_OVERLOAD,
    CONF_ANTI_OVERLOAD_VALUE,
    CONF_MAX_CURRENT_MAX,
    CONF_MAX_CURRENT_MIN,
    CONF_PIN,
    CONF_SERIAL,
    DLB,
    IP_ADDRESS,
    MODEL,
    PORT,
    SCAN_INTERVAL,
    SECTION_CONNECTION,
    SECTION_CURRENT_LIMITS,
    SECTION_DEVICE,
    SECTION_DLB,
)
from homeassistant.exceptions import ConfigEntryNotReady

TEST_SERIAL = "1234567890"
TEST_PIN = "0cb34"
TEST_IP = "192.168.1.34"
ENTRY_ID = "entry_1"


def _make_entry() -> MagicMock:
    """Create a sectioned config entry mock."""
    entry = MagicMock()
    entry.entry_id = ENTRY_ID
    entry.unique_id = TEST_SERIAL
    entry.data = {
        SECTION_CONNECTION: {IP_ADDRESS: TEST_IP, PORT: 3333, SCAN_INTERVAL: 10},
        SECTION_DEVICE: {CONF_SERIAL: TEST_SERIAL, CONF_PIN: TEST_PIN, MODEL: "BCP-AT1N-L"},
        SECTION_DLB: {DLB: False},
    }
    entry.options = {}
    return entry


def _make_coordinator_mocks() -> tuple[MagicMock, MagicMock]:
    """Create main and live coordinator instances with async refresh hooks."""
    coordinator = MagicMock()
    coordinator.async_config_entry_first_refresh = AsyncMock()
    live_coordinator = MagicMock()
    live_coordinator.async_config_entry_first_refresh = AsyncMock()
    return coordinator, live_coordinator


@pytest.mark.asyncio
async def test_setup_entry_success():
    """Setup stores both coordinators and forwards to all platforms."""
    hass = MagicMock()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    entry = _make_entry()
    coordinator, live_coordinator = _make_coordinator_mocks()

    with (
        patch("custom_components.beny_wifi.BenyWifiUpdateCoordinator", return_value=coordinator) as coord_cls,
        patch("custom_components.beny_wifi.BenyWifiLiveCoordinator", return_value=live_coordinator) as live_cls,
        patch("custom_components.beny_wifi.async_setup_services", new_callable=AsyncMock) as setup_services,
        patch("custom_components.beny_wifi._async_register_card", new_callable=AsyncMock),
    ):
        assert await async_setup_entry(hass, entry) is True

    coord_cls.assert_called_once_with(hass, entry, TEST_IP, 3333, 10)
    live_cls.assert_called_once_with(hass, entry, TEST_IP, 3333, coordinator)
    coordinator.async_config_entry_first_refresh.assert_awaited_once()
    live_coordinator.async_config_entry_first_refresh.assert_awaited_once()
    setup_services.assert_awaited_once_with(hass)

    assert hass.data[DOMAIN][ENTRY_ID] == {
        "coordinator": coordinator,
        "live_coordinator": live_coordinator,
    }
    hass.config_entries.async_forward_entry_setups.assert_awaited_once()


@pytest.mark.asyncio
async def test_setup_entry_main_refresh_failure_raises_not_ready():
    """A failed main coordinator first refresh surfaces ConfigEntryNotReady."""
    hass = MagicMock()
    hass.data = {}
    entry = _make_entry()
    coordinator, live_coordinator = _make_coordinator_mocks()
    coordinator.async_config_entry_first_refresh.side_effect = Exception("connection refused")

    with (
        patch("custom_components.beny_wifi.BenyWifiUpdateCoordinator", return_value=coordinator),
        patch("custom_components.beny_wifi.BenyWifiLiveCoordinator", return_value=live_coordinator),
        patch("custom_components.beny_wifi.async_setup_services", new_callable=AsyncMock),
        patch("custom_components.beny_wifi._async_register_card", new_callable=AsyncMock),
    ):
        with pytest.raises(ConfigEntryNotReady):
            await async_setup_entry(hass, entry)

    assert DOMAIN not in hass.data


@pytest.mark.asyncio
async def test_setup_entry_live_refresh_failure_is_non_fatal():
    """A failed live coordinator first refresh still completes the setup."""
    hass = MagicMock()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    entry = _make_entry()
    coordinator, live_coordinator = _make_coordinator_mocks()
    live_coordinator.async_config_entry_first_refresh.side_effect = Exception("timeout")

    with (
        patch("custom_components.beny_wifi.BenyWifiUpdateCoordinator", return_value=coordinator),
        patch("custom_components.beny_wifi.BenyWifiLiveCoordinator", return_value=live_coordinator),
        patch("custom_components.beny_wifi.async_setup_services", new_callable=AsyncMock),
        patch("custom_components.beny_wifi._async_register_card", new_callable=AsyncMock),
    ):
        assert await async_setup_entry(hass, entry) is True


@pytest.mark.asyncio
async def test_setup_entry_migrates_non_string_unique_id():
    """Setup rewrites a unique_id that does not match the serial string."""
    hass = MagicMock()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    entry = _make_entry()
    entry.unique_id = 1234567890
    coordinator, live_coordinator = _make_coordinator_mocks()

    with (
        patch("custom_components.beny_wifi.BenyWifiUpdateCoordinator", return_value=coordinator),
        patch("custom_components.beny_wifi.BenyWifiLiveCoordinator", return_value=live_coordinator),
        patch("custom_components.beny_wifi.async_setup_services", new_callable=AsyncMock),
        patch("custom_components.beny_wifi._async_register_card", new_callable=AsyncMock),
    ):
        assert await async_setup_entry(hass, entry) is True

    hass.config_entries.async_update_entry.assert_called_once_with(
        entry, unique_id=TEST_SERIAL
    )


@pytest.mark.asyncio
async def test_async_register_card_registers_once():
    """Static paths and the frontend URL are registered only on the first setup."""
    hass = MagicMock()
    hass.data = {}
    hass.http.async_register_static_paths = AsyncMock()

    with patch("custom_components.beny_wifi.add_extra_js_url") as add_js:
        await _async_register_card(hass)
        await _async_register_card(hass)

    hass.http.async_register_static_paths.assert_awaited_once()
    add_js.assert_called_once()
    url = add_js.call_args.args[1]
    assert url.startswith(f"/{DOMAIN}/beny-wifi-card.js?v=")


@pytest.mark.parametrize("unload_ok", [True, False], ids=["success", "failure"])
@pytest.mark.asyncio
async def test_unload_entry(unload_ok):
    """A successful unload pops the entry's coordinators; a failed one keeps them."""
    hass = MagicMock()
    hass.data = {DOMAIN: {ENTRY_ID: {"coordinator": MagicMock()}}}
    entry = _make_entry()
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=unload_ok)

    assert await async_unload_entry(hass, entry) is unload_ok

    if unload_ok:
        assert ENTRY_ID not in hass.data[DOMAIN]
    else:
        assert ENTRY_ID in hass.data[DOMAIN]


def _legacy_entry(version: int) -> MagicMock:
    """Create a v1-style entry with flat data and a known model."""
    entry = MagicMock()
    entry.version = version
    entry.data = {
        SECTION_DEVICE: {MODEL: "BCP-AT1N-L"},
        CONF_SERIAL: TEST_SERIAL,
        CONF_PIN: TEST_PIN,
        DLB: False,
        PORT: 3333,
        IP_ADDRESS: TEST_IP,
        SCAN_INTERVAL: 10,
    }
    return entry


@pytest.mark.parametrize("version", [1, 2], ids=["version_1", "version_2"])
@pytest.mark.asyncio
async def test_migrate_entry_legacy_versions(version):
    """Migration converts flat v1/v2 data into the sectioned v3 layout."""
    hass = MagicMock()
    entry = _legacy_entry(version)

    assert await async_migrate_entry(hass, entry) is True

    update = hass.config_entries.async_update_entry
    update.assert_called_once()
    assert update.call_args.kwargs["version"] == 3
    new_data = update.call_args.kwargs["data"]

    assert new_data[SECTION_CONNECTION] == {PORT: 3333, IP_ADDRESS: TEST_IP, SCAN_INTERVAL: 10}
    assert new_data[SECTION_DEVICE][CONF_SERIAL] == TEST_SERIAL
    assert new_data[SECTION_DEVICE][CONF_PIN] == TEST_PIN
    assert new_data[SECTION_DEVICE][MODEL] == "BCP-AT1N-L"
    assert new_data[SECTION_CURRENT_LIMITS] == {
        CONF_MAX_CURRENT_MIN: 6,
        CONF_MAX_CURRENT_MAX: 32,
    }
    assert new_data[SECTION_DLB] == {
        DLB: False,
        CONF_ANTI_OVERLOAD: False,
        CONF_ANTI_OVERLOAD_VALUE: 15,
    }


@pytest.mark.asyncio
async def test_migrate_entry_current_version_is_noop():
    """A v3 entry passes through without being rewritten."""
    hass = MagicMock()
    entry = _make_entry()
    entry.version = 3

    assert await async_migrate_entry(hass, entry) is True

    hass.config_entries.async_update_entry.assert_not_called()
