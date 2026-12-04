"""Tests for the Beny Wifi service handlers."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.beny_wifi.const import DLB, DLB_MODE, DOMAIN, SECTION_DLB
from custom_components.beny_wifi.services import async_setup_services

DEVICE_ID = "device-abc"


def _make_hass(dlb: bool = False) -> MagicMock:
    """Create a hass mock with one registered integration entry."""
    hass = MagicMock()
    coordinator = MagicMock()
    coordinator.config_entry.data = {SECTION_DLB: {DLB: dlb}}
    hass.data = {DOMAIN: {"entry_1": {"coordinator": coordinator}}}
    hass.services.has_service.return_value = False
    return hass, coordinator


def _make_call(data: dict) -> MagicMock:
    call = MagicMock()
    call.data = {**data, "device_id": DEVICE_ID}
    return call


def _device_registry_mocks(name="Beny"):
    """Patch the device registry lookup used for the device name."""
    device_entry = MagicMock()
    device_entry.name = name
    device_entry.config_entries = ["entry_1"]
    config_entry = MagicMock()
    config_entry.domain = DOMAIN
    registry = MagicMock()
    registry.async_get.return_value = device_entry

    def async_get_entry(_entry_id):
        return config_entry

    return device_entry, registry, async_get_entry


async def _run_service(hass, name, data, supports_response=False):
    """Register services and invoke one handler with patched device lookup."""
    device_entry, registry, async_get_entry = _device_registry_mocks()
    hass.config_entries.async_get_entry = MagicMock(side_effect=async_get_entry)
    with patch("custom_components.beny_wifi.services.dr.async_get", return_value=registry):
        await async_setup_services(hass)
        registered = {
            call.args[1]: call.args[2]
            for call in hass.services.async_register.call_args_list
        }
        handler = registered[name]
        if supports_response:
            return await handler(_make_call(data))
        return await handler(_make_call(data))


# --- Registration ---


@pytest.mark.asyncio
async def test_standard_services_are_registered():
    """All standard service names are registered on the beny_wifi domain."""
    hass, _ = _make_hass()

    with patch("custom_components.beny_wifi.services.dr.async_get"):
        await async_setup_services(hass)

    names = {call.args[1] for call in hass.services.async_register.call_args_list}
    assert names == {
        "start_charging",
        "stop_charging",
        "set_maximum_monthly_consumption",
        "set_maximum_session_consumption",
        "set_timer",
        "reset_timer",
        "set_weekly_schedule",
        "set_max_current",
        "request_weekly_schedule",
    }


@pytest.mark.asyncio
async def test_set_dlb_config_registered_only_with_dlb_entry():
    """set_dlb_config is only registered when some entry has DLB capability."""
    hass, _ = _make_hass(dlb=False)
    with patch("custom_components.beny_wifi.services.dr.async_get"):
        await async_setup_services(hass)
    names = {call.args[1] for call in hass.services.async_register.call_args_list}
    assert "set_dlb_config" not in names

    hass, _ = _make_hass(dlb=True)
    with patch("custom_components.beny_wifi.services.dr.async_get"):
        await async_setup_services(hass)
    names = {call.args[1] for call in hass.services.async_register.call_args_list}
    assert "set_dlb_config" in names


@pytest.mark.asyncio
async def test_request_weekly_schedule_supports_response():
    """request_weekly_schedule is registered with response support."""
    hass, _ = _make_hass()

    with patch("custom_components.beny_wifi.services.dr.async_get"):
        await async_setup_services(hass)

    request_call = next(
        call
        for call in hass.services.async_register.call_args_list
        if call.args[1] == "request_weekly_schedule"
    )
    assert request_call.kwargs["supports_response"] is not None


# --- Handler routing ---


@pytest.mark.parametrize(
    ("service", "data", "expected_method", "expected_args"),
    [
        ("start_charging", {}, "async_toggle_charging", ("Beny", "start")),
        ("stop_charging", {}, "async_toggle_charging", ("Beny", "stop")),
        (
            "set_maximum_monthly_consumption",
            {"maximum_consumption": 500},
            "async_set_max_monthly_consumption",
            ("Beny", 500),
        ),
        (
            "set_maximum_session_consumption",
            {"maximum_consumption": 50},
            "async_set_max_session_consumption",
            ("Beny", 50),
        ),
        (
            "set_timer",
            {"start_time": "08:00", "end_time": "10:00"},
            "async_set_timer",
            ("Beny", "08:00", "10:00"),
        ),
        ("reset_timer", {}, "async_reset_timer", ("Beny",)),
        (
            "set_max_current",
            {"max_current": 16},
            "async_set_max_current",
            ("Beny", 16),
        ),
    ],
    ids=[
        "start", "stop",
        "monthly_limit", "session_limit",
        "timer", "reset_timer", "max_current",
    ],
)
@pytest.mark.asyncio
async def test_service_routes_to_coordinator(service, data, expected_method, expected_args):
    """Each standard service calls its coordinator method with resolved device name."""
    hass, coordinator = _make_hass()
    coordinator.async_toggle_charging = AsyncMock()
    coordinator.async_set_max_monthly_consumption = AsyncMock()
    coordinator.async_set_max_session_consumption = AsyncMock()
    coordinator.async_set_timer = AsyncMock()
    coordinator.async_reset_timer = AsyncMock()
    coordinator.async_set_max_current = AsyncMock()

    await _run_service(hass, service, data)

    method = getattr(coordinator, expected_method)
    method.assert_awaited_once_with(*expected_args)


@pytest.mark.asyncio
async def test_set_weekly_schedule_builds_weekday_list():
    """Weekday toggles are passed to the coordinator in sunday-first order."""
    hass, coordinator = _make_hass()
    coordinator.async_set_schedule = AsyncMock()

    await _run_service(
        hass,
        "set_weekly_schedule",
        {
            "monday": True,
            "tuesday": False,
            "wednesday": True,
            "thursday": False,
            "friday": False,
            "saturday": False,
            "sunday": True,
            "start_time": "06:00",
            "end_time": "08:00",
        },
    )

    coordinator.async_set_schedule.assert_awaited_once()
    args = coordinator.async_set_schedule.await_args.args
    assert args[0] == "Beny"
    # Coordinator order is sunday-first: sun, mon, tue, wed, thu, fri, sat.
    assert args[1] == [True, True, False, True, False, False, False]
    assert args[2] == "06:00"
    assert args[3] == "08:00"


@pytest.mark.asyncio
async def test_request_weekly_schedule_returns_value():
    """The response-capable service returns the coordinator's schedule."""
    hass, coordinator = _make_hass()
    coordinator.async_request_weekly_schedule = AsyncMock(return_value={"days": 3})

    result = await _run_service(hass, "request_weekly_schedule", {})

    coordinator.async_request_weekly_schedule.assert_awaited_once_with("Beny")
    assert result == {"days": 3}


# --- set_dlb_config handler ---


@pytest.mark.asyncio
async def test_set_dlb_config_maps_mode_string():
    """The dlb_mode string option is translated to the DLB_MODE enum."""
    hass, coordinator = _make_hass(dlb=True)
    coordinator.async_set_dlb_config = AsyncMock()

    await _run_service(
        hass,
        "set_dlb_config",
        {"dlb_mode": "hybrid", "hybrid_current": 20},
    )

    coordinator.async_set_dlb_config.assert_awaited_once()
    kwargs = coordinator.async_set_dlb_config.await_args.kwargs
    assert kwargs["dlb_mode"] is DLB_MODE.HYBRID
    assert kwargs["hybrid_current"] == 20


@pytest.mark.asyncio
async def test_set_dlb_config_unknown_mode_is_rejected():
    """An unknown dlb_mode value aborts the call without sending anything."""
    hass, coordinator = _make_hass(dlb=True)
    coordinator.async_set_dlb_config = AsyncMock()

    await _run_service(hass, "set_dlb_config", {"dlb_mode": "turbo"})

    coordinator.async_set_dlb_config.assert_not_awaited()


@pytest.mark.asyncio
async def test_set_dlb_config_passes_through_all_fields():
    """All supplied fields reach the coordinator, unsupplied ones stay None."""
    hass, coordinator = _make_hass(dlb=True)
    coordinator.async_set_dlb_config = AsyncMock()

    data = {
        "dlb_enabled": True,
        "extreme_mode": False,
        "night_mode": True,
        "night_start": 22,
        "night_end": 6,
        "anti_overload": True,
        "anti_overload_value": 63,
    }
    await _run_service(hass, "set_dlb_config", data)

    kwargs = coordinator.async_set_dlb_config.await_args.kwargs
    assert kwargs["dlb_enabled"] is True
    assert kwargs["extreme_mode"] is False
    assert kwargs["night_mode"] is True
    assert kwargs["night_start"] == 22
    assert kwargs["night_end"] == 6
    assert kwargs["anti_overload"] is True
    assert kwargs["anti_overload_value"] == 63


# --- Missing device handling ---


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "service",
    [
        "start_charging",
        "stop_charging",
        "set_maximum_monthly_consumption",
        "set_maximum_session_consumption",
        "set_timer",
        "reset_timer",
        "set_weekly_schedule",
        "set_max_current",
    ],
)
async def test_handlers_log_error_when_coordinator_missing(service):
    """A call resolving to no coordinator logs an error and sends nothing."""
    hass, coordinator = _make_hass()
    coordinator.async_toggle_charging = AsyncMock()
    coordinator.async_set_max_monthly_consumption = AsyncMock()
    coordinator.async_set_max_session_consumption = AsyncMock()
    coordinator.async_set_timer = AsyncMock()
    coordinator.async_reset_timer = AsyncMock()
    coordinator.async_set_schedule = AsyncMock()
    coordinator.async_set_max_current = AsyncMock()

    with patch(
        "custom_components.beny_wifi.services._get_coordinator_from_device",
        return_value={"coordinator": None},
    ):
        await async_setup_services(hass)
        registered = {
            call.args[1]: call.args[2]
            for call in hass.services.async_register.call_args_list
        }
        await registered[service](_make_call({}))

    for method in (
        coordinator.async_toggle_charging,
        coordinator.async_set_max_monthly_consumption,
        coordinator.async_set_max_session_consumption,
        coordinator.async_set_timer,
        coordinator.async_reset_timer,
        coordinator.async_set_schedule,
        coordinator.async_set_max_current,
    ):
        method.assert_not_awaited()


@pytest.mark.asyncio
async def test_request_weekly_schedule_returns_none_without_coordinator():
    """The response-capable service returns None when no coordinator resolves."""
    hass, coordinator = _make_hass()
    coordinator.async_request_weekly_schedule = AsyncMock()

    with patch(
        "custom_components.beny_wifi.services._get_coordinator_from_device",
        return_value={"coordinator": None},
    ):
        await async_setup_services(hass)
        registered = {
            call.args[1]: call.args[2]
            for call in hass.services.async_register.call_args_list
        }
        result = await registered["request_weekly_schedule"](_make_call({}))

    assert result is None
    coordinator.async_request_weekly_schedule.assert_not_awaited()


@pytest.mark.asyncio
async def test_set_dlb_config_returns_without_coordinator():
    """set_dlb_config aborts silently when no coordinator resolves."""
    hass, coordinator = _make_hass(dlb=True)
    coordinator.async_set_dlb_config = AsyncMock()

    with patch(
        "custom_components.beny_wifi.services._get_coordinator_from_device",
        return_value={"coordinator": None},
    ):
        await async_setup_services(hass)
        registered = {
            call.args[1]: call.args[2]
            for call in hass.services.async_register.call_args_list
        }
        await registered["set_dlb_config"](_make_call({}))

    coordinator.async_set_dlb_config.assert_not_awaited()


# --- Multi-device coordinator lookup ---


def _multi_device_hass(with_card_flag: bool = False):
    """Create a hass mock with two integration entries for lookup tests."""
    hass = MagicMock()
    coord1, coord2 = MagicMock(), MagicMock()
    hass.data = {
        DOMAIN: {
            "entry_1": {"coordinator": coord1},
            "entry_2": {"coordinator": coord2},
        }
    }
    if with_card_flag:
        # The bundled card registers a non-entry flag in hass.data[DOMAIN].
        hass.data[DOMAIN]["card_registered"] = True
    hass.services.has_service.return_value = False

    device_entry = MagicMock()
    device_entry.name = "Charger Two"
    # The device also belongs to an entry of another domain, which must be skipped.
    device_entry.config_entries = ["other_entry", "entry_2"]
    registry = MagicMock()
    registry.async_get.return_value = device_entry

    entries = {
        "other_entry": MagicMock(domain="other_domain", unique_id="other_uid"),
        "entry_2": MagicMock(domain=DOMAIN, unique_id="uid_2"),
    }
    hass.config_entries.async_get_entry = MagicMock(side_effect=lambda eid: entries[eid])
    return hass, coord1, coord2, registry


@pytest.mark.asyncio
async def test_multi_device_lookup_resolves_coordinator_by_device():
    """With several entries, the device's config entry picks the right coordinator."""
    hass, coord1, coord2, registry = _multi_device_hass()
    coord1.async_toggle_charging = AsyncMock()
    coord2.async_toggle_charging = AsyncMock()

    with patch("custom_components.beny_wifi.services.dr.async_get", return_value=registry):
        await async_setup_services(hass)
        registered = {
            call.args[1]: call.args[2]
            for call in hass.services.async_register.call_args_list
        }
        await registered["start_charging"](_make_call({}))

    coord2.async_toggle_charging.assert_awaited_once_with("Charger Two", "start")
    coord1.async_toggle_charging.assert_not_awaited()


@pytest.mark.asyncio
async def test_single_device_lookup_ignores_card_registration_flag():
    """The card registration flag must not push the lookup into device mode.

    Regression: hass.data[DOMAIN] holds a card_registered flag next to the
    entry records, which made len(keys) > 1 and routed the lookup through the
    device path — crashing with KeyError '<serial>' on single-charger setups.
    """
    hass = MagicMock()
    coordinator = MagicMock()
    coordinator.async_set_max_current = AsyncMock()
    hass.data = {
        DOMAIN: {
            "card_registered": True,
            "entry_1": {"coordinator": coordinator},
        }
    }
    hass.services.has_service.return_value = False

    device_entry, registry, async_get_entry = _device_registry_mocks()
    hass.config_entries.async_get_entry = MagicMock(side_effect=async_get_entry)

    with patch("custom_components.beny_wifi.services.dr.async_get", return_value=registry):
        await async_setup_services(hass)
        registered = {
            call.args[1]: call.args[2]
            for call in hass.services.async_register.call_args_list
        }
        await registered["set_max_current"](_make_call({"max_current": 16}))

    coordinator.async_set_max_current.assert_awaited_once_with("Beny", 16)


@pytest.mark.asyncio
async def test_multi_device_lookup_returns_none_for_unknown_device():
    """An unknown device id resolves to no coordinator instead of raising."""
    hass, coord1, coord2, registry = _multi_device_hass()
    registry.async_get.return_value = None
    coord1.async_toggle_charging = AsyncMock()

    with patch("custom_components.beny_wifi.services.dr.async_get", return_value=registry):
        await async_setup_services(hass)
        registered = {
            call.args[1]: call.args[2]
            for call in hass.services.async_register.call_args_list
        }
        await registered["start_charging"](_make_call({}))

    coord1.async_toggle_charging.assert_not_awaited()
