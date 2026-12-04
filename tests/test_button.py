"""Tests for the Beny Wifi button entities and platform setup."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.beny_wifi.const import DOMAIN, MODEL, SECTION_DEVICE, SERIAL
from custom_components.beny_wifi.button import (
    BenyWifiSendMaxCurrentButton,
    BenyWifiStartChargingButton,
    BenyWifiStopChargingButton,
    async_setup_entry,
)

TEST_SERIAL = "1234567890"
TEST_MODEL = "BCP-AT1N-L"
TEST_PIN = "0cb34d"


def _make_config_entry() -> MagicMock:
    entry = MagicMock()
    entry.data = {SECTION_DEVICE: {SERIAL: TEST_SERIAL, MODEL: TEST_MODEL, "pin": TEST_PIN}}
    return entry


def _make_button(button_cls, number_state=None):
    """Create a button wired to a mock coordinator and config entry."""
    coordinator = MagicMock()
    coordinator.async_toggle_charging = AsyncMock()
    coordinator.async_set_max_current = AsyncMock()
    coordinator.data = {"charger_state": "standby"}
    button = button_cls(
        coordinator,
        button_cls.__name__,
        serial=TEST_SERIAL,
        device_model=TEST_MODEL,
        config_entry=_make_config_entry(),
    )
    button.hass = MagicMock()
    return button, coordinator


def _make_start_stop_button(button_cls):
    coordinator = MagicMock()
    coordinator.async_toggle_charging = AsyncMock()
    button = button_cls(
        coordinator,
        "start_charging",
        serial=TEST_SERIAL,
        device_model=TEST_MODEL,
        config_entry=_make_config_entry(),
    )
    button.hass = MagicMock()
    return button, coordinator


@pytest.mark.asyncio
async def test_start_button_press_sends_start():
    """Start button presses forward a 'start' toggle to the coordinator."""
    button, coordinator = _make_start_stop_button(BenyWifiStartChargingButton)
    await button.async_press()

    coordinator.async_toggle_charging.assert_awaited_once()
    args = coordinator.async_toggle_charging.await_args.args
    assert args[1] == "start"


@pytest.mark.asyncio
async def test_stop_button_press_sends_stop():
    """Stop button presses forward a 'stop' toggle to the coordinator."""
    button, coordinator = _make_start_stop_button(BenyWifiStopChargingButton)
    await button.async_press()

    coordinator.async_toggle_charging.assert_awaited_once()
    args = coordinator.async_toggle_charging.await_args.args
    assert args[1] == "stop"


def _state(number_value="16", minimum="6", maximum="32"):
    state = MagicMock()
    state.state = number_value
    state.attributes = {"min": minimum, "max": maximum}
    return state


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("number_state", "expected_call"),
    [
        (_state("16"), 16),
        (_state("32", "6", "32"), 32),
        (_state("6", "6", "32"), 6),
    ],
    ids=["mid_range", "at_max", "at_min"],
)
async def test_send_max_current_press_sends_value(number_state, expected_call):
    """A valid slider value is converted to int and pushed to the charger."""
    button, coordinator = _make_button(BenyWifiSendMaxCurrentButton)

    with patch(
        "custom_components.beny_wifi.button.get_entity_state_by_key",
        return_value=number_state,
    ):
        await button.async_press()

    coordinator.async_set_max_current.assert_awaited_once()
    args = coordinator.async_set_max_current.await_args.args
    assert args[1] == expected_call


@pytest.mark.asyncio
async def test_send_max_current_missing_entity_does_nothing():
    """A missing number entity aborts the press without sending anything."""
    button, coordinator = _make_button(BenyWifiSendMaxCurrentButton)

    with patch(
        "custom_components.beny_wifi.button.get_entity_state_by_key",
        return_value=None,
    ):
        await button.async_press()

    coordinator.async_set_max_current.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("state_value", ["unknown", "unavailable"])
async def test_send_max_current_invalid_state_does_nothing(state_value):
    """Unknown or unavailable number states abort the press without sending."""
    button, coordinator = _make_button(BenyWifiSendMaxCurrentButton)

    with patch(
        "custom_components.beny_wifi.button.get_entity_state_by_key",
        return_value=_state(state_value),
    ):
        await button.async_press()

    coordinator.async_set_max_current.assert_not_awaited()


@pytest.mark.asyncio
async def test_send_max_current_out_of_range_does_nothing():
    """A value outside the entity's min/max attributes is rejected."""
    button, coordinator = _make_button(BenyWifiSendMaxCurrentButton)

    with patch(
        "custom_components.beny_wifi.button.get_entity_state_by_key",
        return_value=_state("40"),
    ):
        await button.async_press()

    coordinator.async_set_max_current.assert_not_awaited()


@pytest.mark.asyncio
async def test_send_max_current_unparseable_state_does_nothing():
    """A non-numeric number state is caught and nothing is sent."""
    button, coordinator = _make_button(BenyWifiSendMaxCurrentButton)

    with patch(
        "custom_components.beny_wifi.button.get_entity_state_by_key",
        return_value=_state("not-a-number"),
    ):
        await button.async_press()

    coordinator.async_set_max_current.assert_not_awaited()


def test_button_metadata():
    """Buttons expose translation key, unique id and device info."""
    button, _ = _make_start_stop_button(BenyWifiStartChargingButton)

    assert button.unique_id == f"{TEST_SERIAL}_start_charging"
    assert button.translation_key == "start_charging"
    assert button.device_info["identifiers"] == {("beny_wifi", TEST_SERIAL)}
    assert button.device_info["model"] == TEST_MODEL


@pytest.mark.asyncio
async def test_platform_setup_creates_three_buttons():
    """Platform setup wires the send/start/stop buttons to the coordinator."""
    hass = MagicMock()
    coordinator = MagicMock()
    hass.data = {DOMAIN: {"entry_1": {"coordinator": coordinator}}}
    config_entry = MagicMock()
    config_entry.entry_id = "entry_1"
    config_entry.data = {SECTION_DEVICE: {SERIAL: TEST_SERIAL, MODEL: TEST_MODEL}}

    added = []
    await async_setup_entry(hass, config_entry, added.extend)

    assert [type(b) for b in added] == [
        BenyWifiSendMaxCurrentButton,
        BenyWifiStartChargingButton,
        BenyWifiStopChargingButton,
    ]
    assert all(b.coordinator is coordinator for b in added)
