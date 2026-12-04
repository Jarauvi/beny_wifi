"""Tests for the Beny Wifi config flow."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.beny_wifi.const import (
    CHARGER_TYPE,
    CONF_PIN,
    CONF_SERIAL,
    DLB,
    IP_ADDRESS,
    MODEL,
    PORT,
    SECTION_CONNECTION,
    SECTION_CURRENT_LIMITS,
    SECTION_DEVICE,
    SECTION_DLB,
)
from custom_components.beny_wifi.config_flow import (
    BenyWifiConfigFlow,
    is_unsupported_ocpp_model,
)

VALID_PIN = "123456"
VALID_SERIAL = "123456789"


def _user_input() -> dict:
    """Build a complete user input for the user step."""
    return {
        SECTION_CONNECTION: {IP_ADDRESS: "192.168.1.34", PORT: 3333},
        SECTION_DEVICE: {CONF_SERIAL: VALID_SERIAL, CONF_PIN: VALID_PIN},
        SECTION_CURRENT_LIMITS: {},
        SECTION_DLB: {DLB: False},
    }


def _dev_data(model: str) -> dict:
    """Build a successful broadcast-discovery result."""
    return {
        "serial_number": VALID_SERIAL,
        "ip_address": "192.168.1.34",
        "port": 3333,
        "model": model,
    }


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("BCP-A1N-L", False),
        ("BCP-AT2N-L", False),
        ("BCP-A2N-P", True),
        ("BCPP-AT2N-32", True),
        ("bcpp-at2n-16", True),
        (None, False),
        ("", False),
    ],
    ids=["supported_1p", "supported_3p", "ocpp_suffix", "bcpp_prefix", "bcpp_prefix_lowercase", "none", "empty"],
)
def test_is_unsupported_ocpp_model(model, expected):
    """OCPP-style models end in -P or start with BCPP, case-insensitively."""
    assert is_unsupported_ocpp_model(model) is expected


@pytest.mark.asyncio
async def test_user_step_pin_length_invalid():
    """A 5-digit pin shows a form error and never polls the charger."""
    flow = BenyWifiConfigFlow()
    user_input = _user_input()
    user_input[SECTION_DEVICE][CONF_PIN] = "12345"

    with patch.object(flow, "_poll_devices", new_callable=AsyncMock) as poll:
        result = await flow.async_step_user(user_input)

    poll.assert_not_called()
    assert result["type"] == "form"
    assert result["errors"] == {"base": "pin_length_invalid"}


@pytest.mark.asyncio
async def test_user_step_serial_length_invalid():
    """A 5-digit serial shows a form error and never polls the charger."""
    flow = BenyWifiConfigFlow()
    user_input = _user_input()
    user_input[SECTION_DEVICE][CONF_SERIAL] = "12345"

    with patch.object(flow, "_poll_devices", new_callable=AsyncMock) as poll:
        result = await flow.async_step_user(user_input)

    poll.assert_not_called()
    assert result["type"] == "form"
    assert result["errors"] == {"base": "serial_length_invalid"}


@pytest.mark.asyncio
async def test_user_step_unsupported_ocpp_model():
    """Discovery of an OCPP-only model aborts the form with unsupported_ocpp_model."""
    flow = BenyWifiConfigFlow()
    flow.context = {"source": "user"}
    flow.hass = MagicMock()
    flow.hass.config_entries.async_entry_for_domain_unique_id.return_value = None

    async def poll_ocpp(serial, pin, ip, port):
        # The real _poll_devices sets this error and returns None for OCPP models.
        flow._errors["base"] = "unsupported_ocpp_model"
        return None

    with patch.object(flow, "_poll_devices", side_effect=poll_ocpp):
        result = await flow.async_step_user(_user_input())

    assert result["type"] == "form"
    assert result["errors"] == {"base": "unsupported_ocpp_model"}


@pytest.mark.asyncio
async def test_user_step_success():
    """A successful discovery creates an entry with the discovered model and 3P type."""
    flow = BenyWifiConfigFlow()
    flow.context = {"source": "user"}
    flow.hass = MagicMock()
    flow.hass.config_entries.async_entry_for_domain_unique_id.return_value = None
    flow.hass.async_add_executor_job = AsyncMock(return_value=True)

    with patch.object(
        flow, "_poll_devices", new_callable=AsyncMock, return_value=_dev_data("BCP-AT1N-L")
    ):
        result = await flow.async_step_user(_user_input())

    assert result["type"] == "create_entry"
    assert result["title"] == "BCP-AT1N-L"
    data = result["data"]
    assert data[SECTION_DEVICE][MODEL] == "BCP-AT1N-L"
    assert data[SECTION_DEVICE][CONF_SERIAL] == VALID_SERIAL
    assert data[SECTION_CONNECTION][IP_ADDRESS] == "192.168.1.34"
    assert data[SECTION_CONNECTION][PORT] == 3333


@pytest.mark.asyncio
async def test_user_step_dlb_disabled_for_non_dlb_model():
    """DLB is forced off when the discovered model has no DLB module."""
    flow = BenyWifiConfigFlow()
    flow.context = {"source": "user"}
    flow.hass = MagicMock()
    flow.hass.config_entries.async_entry_for_domain_unique_id.return_value = None
    flow.hass.async_add_executor_job = AsyncMock(return_value=True)

    user_input = _user_input()
    user_input[SECTION_DLB][DLB] = True
    with patch.object(
        flow, "_poll_devices", new_callable=AsyncMock, return_value=_dev_data("BCP-A1-L")
    ):
        result = await flow.async_step_user(user_input)

    assert result["type"] == "create_entry"
    assert result["data"][SECTION_DLB][DLB] is False


@pytest.mark.asyncio
async def test_user_step_wrong_pin():
    """A charger that denies the pin shows wrong_pin instead of creating the entry."""
    flow = BenyWifiConfigFlow()
    flow.context = {"source": "user"}
    flow.hass = MagicMock()
    flow.hass.config_entries.async_entry_for_domain_unique_id.return_value = None
    flow.hass.async_add_executor_job = AsyncMock(return_value=False)

    with patch.object(
        flow, "_poll_devices", new_callable=AsyncMock, return_value=_dev_data("BCP-AT1N-L")
    ):
        result = await flow.async_step_user(_user_input())

    assert result["type"] == "form"
    assert result["errors"] == {"base": "wrong_pin"}


@pytest.mark.asyncio
async def test_poll_devices_broadcast_timeout():
    """A broadcast that times out with no manual IP cannot resolve the charger IP."""
    flow = BenyWifiConfigFlow()

    sock = MagicMock()
    sock.recvfrom.side_effect = TimeoutError
    with patch("custom_components.beny_wifi.config_flow.socket.socket", return_value=sock):
        result = await flow._poll_devices(VALID_SERIAL, "0cb34d", None, 3333)

    assert result is None
    assert flow._errors == {"base": "cannot_resolve_ip"}


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        ("55aa100008deadbeef", False),
        ("55cc10001f7000a000e60e6004d296060308001e0a1e0010fa0081", True),
    ],
    ids=["access_denied", "valid_reply"],
)
def test_pin_is_valid(response, expected):
    """The pin probe returns False only on the access-denied packet."""
    flow = BenyWifiConfigFlow()

    sock = MagicMock()
    sock.recvfrom.return_value = (response.encode("ascii"), ("192.168.1.34", 3333))
    with patch("custom_components.beny_wifi.config_flow.socket.socket", return_value=sock):
        assert flow._pin_is_valid("192.168.1.34", 3333, "0cb34d") is expected


def test_pin_is_valid_communication_error():
    """A socket error during the pin probe returns None with cannot_communicate."""
    flow = BenyWifiConfigFlow()

    sock = MagicMock()
    sock.recvfrom.side_effect = OSError("network down")
    with patch("custom_components.beny_wifi.config_flow.socket.socket", return_value=sock):
        assert flow._pin_is_valid("192.168.1.34", 3333, "0cb34d") is None

    assert flow._errors == {"base": "cannot_communicate"}


def _existing_entry(model: str, dlb: bool) -> MagicMock:
    """Create an existing config entry mock as stored by the initial setup."""
    entry = MagicMock()
    entry.data = {
        SECTION_CONNECTION: {IP_ADDRESS: "192.168.1.34", PORT: 3333, "update_interval": 10},
        SECTION_DEVICE: {
            CONF_SERIAL: VALID_SERIAL,
            CONF_PIN: "0cb34d",
            MODEL: model,
            CHARGER_TYPE: "3P",
        },
        SECTION_CURRENT_LIMITS: {},
        SECTION_DLB: {DLB: dlb},
    }
    return entry


def _reconfigure_flow(existing: MagicMock) -> BenyWifiConfigFlow:
    """Create a flow wired for the reconfigure step."""
    flow = BenyWifiConfigFlow()
    flow.context = {"source": "reconfigure", "entry_id": "entry_1"}
    flow.hass = MagicMock()
    flow.hass.config_entries.async_get_entry.return_value = existing
    flow.hass.async_add_executor_job = AsyncMock(return_value=True)
    return flow


def _reconfigure_input(dlb: bool) -> dict:
    """Build the form payload the reconfigure step submits (no serial/model fields)."""
    return {
        SECTION_CONNECTION: {IP_ADDRESS: "192.168.1.34", PORT: 3333, "update_interval": 20},
        SECTION_DEVICE: {CONF_PIN: "654321"},
        SECTION_CURRENT_LIMITS: {},
        SECTION_DLB: {DLB: dlb},
    }


@pytest.mark.asyncio
async def test_reconfigure_preserves_fields_not_on_form():
    """Reconfigure merges form values into the sections, keeping serial/model/charger_type."""
    existing = _existing_entry("BCP-AT1N-L", dlb=True)
    flow = _reconfigure_flow(existing)

    with (
        patch.object(flow, "_get_reconfigure_entry", return_value=existing),
        patch.object(flow, "async_update_reload_and_abort", return_value="aborted") as update,
    ):
        await flow.async_step_reconfigure(_reconfigure_input(dlb=True))

    update.assert_called_once()
    merged = update.call_args.kwargs["data_updates"]

    device = merged[SECTION_DEVICE]
    assert device[CONF_SERIAL] == VALID_SERIAL
    assert device[MODEL] == "BCP-AT1N-L"
    assert device[CHARGER_TYPE] == "3P"
    assert device[CONF_PIN] != "654321"  # stored in hex form

    connection = merged[SECTION_CONNECTION]
    assert connection["update_interval"] == 20
    assert connection[PORT] == 3333

    assert merged[SECTION_DLB][DLB] is True


@pytest.mark.asyncio
async def test_reconfigure_forces_dlb_off_for_non_dlb_model():
    """Reconfigure disables DLB again when the stored model has no DLB module."""
    existing = _existing_entry("BCP-A1-L", dlb=False)
    flow = _reconfigure_flow(existing)

    with (
        patch.object(flow, "_get_reconfigure_entry", return_value=existing),
        patch.object(flow, "async_update_reload_and_abort", return_value="aborted") as update,
    ):
        await flow.async_step_reconfigure(_reconfigure_input(dlb=True))

    merged = update.call_args.kwargs["data_updates"]
    assert merged[SECTION_DEVICE][MODEL] == "BCP-A1-L"
    assert merged[SECTION_DLB][DLB] is False


@pytest.mark.asyncio
async def test_reconfigure_wrong_pin_shows_error():
    """A charger that denies the reconfigured pin shows wrong_pin without updating."""
    existing = _existing_entry("BCP-AT1N-L", dlb=True)
    flow = _reconfigure_flow(existing)
    flow.hass.async_add_executor_job = AsyncMock(return_value=False)

    with (
        patch.object(flow, "_get_reconfigure_entry", return_value=existing),
        patch.object(flow, "async_update_reload_and_abort", return_value="aborted") as update,
    ):
        result = await flow.async_step_reconfigure(_reconfigure_input(dlb=True))

    update.assert_not_called()
    assert result["type"] == "form"
    assert result["errors"] == {"base": "wrong_pin"}
