"""Tests for the Beny Wifi update coordinators."""
import asyncio
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

from custom_components.beny_wifi.const import (
    CONF_ANTI_OVERLOAD,
    CONF_ANTI_OVERLOAD_VALUE,
    CONF_PIN,
    CLIENT_MESSAGE,
    DLB,
    DLB_MODE,
    IP_ADDRESS,
    MODEL,
    PORT,
    SCAN_INTERVAL,
    SECTION_CONNECTION,
    SECTION_DEVICE,
    SECTION_DLB,
    SERIAL,
)
from custom_components.beny_wifi.communication import build_message
from custom_components.beny_wifi.coordinator import (
    BenyWifiLiveCoordinator,
    BenyWifiUpdateCoordinator,
    normalize_timer_fields,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed

TEST_SERIAL = "1234567890"
TEST_PIN = "0cb34"
TEST_MODEL = "BCP-AT1N-L"
TEST_IP = "127.0.0.1"

# Charger replies verified against the real parser (see test_communication.py).
VALUES_1P = "55cc10001f7000a000e60e6004d296060308001e0a1e0010fa0081"
VALUES_3P = "55cc100023700a0b0c00e600e600e60e6004d296060308001e0a1e0010fa00d2"
STATUS_OVERLOAD = "55cc1000156e000001000000000000000000000000b5"
DLB_1P = "55cc7b00117b0000011200000173ff9d4b"

# Charge-control refresh reply: chars 12-13 = rfid byte, 14-15 = app_control byte.
CHARGE_CONTROL_RFID_ON = "55aa100012340100"


def _frame(body: str) -> str:
    """Append a valid checksum to a message body."""
    from custom_components.beny_wifi.const import calculate_checksum

    return body + f"{calculate_checksum(body + '00'):02x}"


def _make_config_entry(dlb: bool = False) -> MagicMock:
    """Create a config entry mock with the sectioned data layout."""
    entry = MagicMock()
    entry.data = {
        SECTION_CONNECTION: {IP_ADDRESS: TEST_IP, PORT: 3333, SCAN_INTERVAL: 10},
        SECTION_DEVICE: {SERIAL: TEST_SERIAL, CONF_PIN: TEST_PIN, MODEL: TEST_MODEL},
        SECTION_DLB: {
            DLB: dlb,
            CONF_ANTI_OVERLOAD: False,
            CONF_ANTI_OVERLOAD_VALUE: 63,
        },
    }
    entry.options = {}
    return entry


def _make_main_coordinator(dlb: bool = False) -> BenyWifiUpdateCoordinator:
    """Create a coordinator instance without the Home Assistant harness."""
    coordinator = object.__new__(BenyWifiUpdateCoordinator)
    coordinator.hass = MagicMock()
    coordinator.config_entry = _make_config_entry(dlb=dlb)
    coordinator.ip_address = TEST_IP
    coordinator.port = 3333
    coordinator._dlb_config_loaded = False
    coordinator._udp_lock = asyncio.Lock()
    coordinator._last_udp_reply = 0.0
    coordinator.STALE_THRESHOLD = 36
    coordinator._dlb_config = {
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
    coordinator._charge_control = {"rfid_control": False, "app_control": False}
    coordinator._stale_counts = {}
    return coordinator


def _make_live_coordinator(
    main: BenyWifiUpdateCoordinator, dlb: bool = False
) -> BenyWifiLiveCoordinator:
    """Create a live coordinator instance sharing the main coordinator's state."""
    live = object.__new__(BenyWifiLiveCoordinator)
    live.hass = MagicMock()
    live.config_entry = _make_config_entry(dlb=dlb)
    live.ip_address = TEST_IP
    live.port = 3333
    live._main = main
    live._cached_data = {}
    live._miss_counts = {}
    return live


# --- Main coordinator: _fetch_data ---


@pytest.mark.asyncio
async def test_fetch_data_success():
    """A full poll populates state, faults, timer, and access-control data."""
    coordinator = _make_main_coordinator()
    with patch.object(
        coordinator,
        "_send_udp_request",
        side_effect=[
            VALUES_1P.encode("ascii"),
            STATUS_OVERLOAD.encode("ascii"),
            CHARGE_CONTROL_RFID_ON.encode("ascii"),
        ],
    ) as send:
        data = await coordinator._fetch_data()

    assert send.call_count == 3
    assert data["charger_state"] == "charging"
    assert data["temperature"] == 50
    assert data["total_kwh"] == 123.4
    assert data["fault_code"] == "overload"
    assert data["overload_fault"] is True
    assert data["leakage_fault"] is False
    assert data["max_current"] == 16
    assert data["udp_latency"] >= 0
    assert data["dlb_config"] == coordinator._dlb_config
    assert data["rfid_control"] is True
    assert data["app_control"] is False
    assert data["plug_and_play"] is False
    assert isinstance(data["timer_start"], datetime)
    assert isinstance(data["timer_end"], datetime)


@pytest.mark.asyncio
async def test_fetch_data_unrecognized_packet():
    """A parseable packet without a values structure raises UpdateFailed."""
    coordinator = _make_main_coordinator()
    unknown = _frame("55aa" + "10" + "0063" + "00" * 6).encode("ascii")
    with patch.object(coordinator, "_send_udp_request", side_effect=[unknown]):
        with pytest.raises(UpdateFailed, match="unrecognized data packet"):
            await coordinator._fetch_data()


@pytest.mark.asyncio
async def test_fetch_data_authentication_failure():
    """An access-denied packet raises UpdateFailed mentioning authentication."""
    coordinator = _make_main_coordinator()
    denied = _frame("55aa100008deadbeef").encode("ascii")
    with patch.object(coordinator, "_send_udp_request", side_effect=[denied]):
        with pytest.raises(UpdateFailed, match="Authentication failed"):
            await coordinator._fetch_data()


@pytest.mark.asyncio
async def test_fetch_data_invalid_checksum():
    """A reply with a broken checksum raises UpdateFailed."""
    coordinator = _make_main_coordinator()
    broken = (VALUES_1P[:-2] + "00").encode("ascii")
    with patch.object(coordinator, "_send_udp_request", side_effect=[broken]):
        with pytest.raises(UpdateFailed, match="checksum not valid"):
            await coordinator._fetch_data()


@pytest.mark.asyncio
async def test_fetch_data_udp_failure():
    """A UDP-level failure is surfaced as UpdateFailed."""
    coordinator = _make_main_coordinator()
    with patch.object(
        coordinator,
        "_send_udp_request",
        side_effect=UpdateFailed("Error sending UDP request: timed out"),
    ):
        with pytest.raises(UpdateFailed, match="Error fetching data"):
            await coordinator._fetch_data()


@pytest.mark.asyncio
async def test_fetch_data_invalid_timer_values_are_zeroed():
    """Firmware quirk timer bytes outside the valid range are treated as 0."""
    coordinator = _make_main_coordinator()
    # Same 1P values frame but with timer start/end hours and minutes at 0xff.
    broken_timer = _frame(
        "55cc10001f7000a000e60e6004d2960603"  # header .. state, timer_state
        "ffff00"  # start h/m/s
        "ffff00"  # end h/m/s
        "10fa00"  # max_current, session, trailing byte
    ).encode("ascii")
    with patch.object(
        coordinator,
        "_send_udp_request",
        side_effect=[
            broken_timer,
            STATUS_OVERLOAD.encode("ascii"),
            CHARGE_CONTROL_RFID_ON.encode("ascii"),
        ],
    ):
        data = await coordinator._fetch_data()

    assert data["timer_start_h"] == 0
    assert data["timer_start_min"] == 0
    assert data["timer_end_h"] == 0
    assert data["timer_end_min"] == 0


# --- Main coordinator: charging commands ---


@pytest.mark.parametrize(
    ("command", "charger_command"),
    [("start", "01"), ("stop", "00")],
    ids=["start", "stop"],
)
@pytest.mark.asyncio
async def test_toggle_charging_sends_command(command, charger_command):
    """Toggle sends the start/stop charger command while the charger is in standby."""
    coordinator = _make_main_coordinator()
    with (
        patch(
            "custom_components.beny_wifi.coordinator.get_entity_state_by_key",
            return_value=MagicMock(state="standby"),
        ),
        patch.object(coordinator, "_send_udp_request") as send,
    ):
        await coordinator.async_toggle_charging("Beny", command)

    assert send.call_count == 1
    request = send.call_args[0][0].decode("ascii")
    expected = build_message(
        CLIENT_MESSAGE.SEND_CHARGER_COMMAND,
        {"pin": TEST_PIN, "charger_command": charger_command},
    )
    assert request == expected


@pytest.mark.asyncio
async def test_toggle_charging_sends_when_state_entity_missing():
    """A missing charger_state sensor must not silently block the command (issue #39)."""
    coordinator = _make_main_coordinator()
    with (
        patch(
            "custom_components.beny_wifi.coordinator.get_entity_state_by_key",
            return_value=None,
        ),
        patch.object(coordinator, "_send_udp_request") as send,
    ):
        await coordinator.async_toggle_charging("Beny", "start")

    assert send.call_count == 1
    request = send.call_args[0][0].decode("ascii")
    expected = build_message(
        CLIENT_MESSAGE.SEND_CHARGER_COMMAND,
        {"pin": TEST_PIN, "charger_command": "01"},
    )
    assert request == expected


@pytest.mark.asyncio
async def test_toggle_charging_skips_when_unplugged():
    """No command is sent when the state sensor reports the charger unplugged."""
    coordinator = _make_main_coordinator()
    with (
        patch(
            "custom_components.beny_wifi.coordinator.get_entity_state_by_key",
            return_value=MagicMock(state="unplugged"),
        ),
        patch.object(coordinator, "_send_udp_request") as send,
    ):
        await coordinator.async_toggle_charging("Beny", "start")

    send.assert_not_called()


@pytest.mark.asyncio
async def test_toggle_charging_unknown_command():
    """An unknown command sends nothing and does not raise."""
    coordinator = _make_main_coordinator()
    with (
        patch(
            "custom_components.beny_wifi.coordinator.get_entity_state_by_key",
            return_value=MagicMock(state="standby"),
        ),
        patch.object(coordinator, "_send_udp_request") as send,
    ):
        await coordinator.async_toggle_charging("Beny", "restart")

    send.assert_not_called()


@pytest.mark.asyncio
async def test_set_timer_sends_timer_message():
    """Setting a timer sends the SET_TIMER message with start and end times."""
    coordinator = _make_main_coordinator()
    with (
        patch(
            "custom_components.beny_wifi.coordinator.get_entity_state_by_key",
            return_value=MagicMock(state="standby"),
        ),
        patch.object(coordinator, "_send_udp_request") as send,
    ):
        await coordinator.async_set_timer("Beny", "08:00", "10:30")

    assert send.call_count == 1
    request = send.call_args[0][0].decode("ascii")
    expected = build_message(
        CLIENT_MESSAGE.SET_TIMER,
        {
            "pin": TEST_PIN,
            "start_h": "08",
            "start_min": "00",
            "end_timer_set": "11111",
            "end_h": "0a",
            "end_min": "1e",
        },
    )
    assert request == expected


@pytest.mark.asyncio
async def test_set_timer_skips_when_unplugged():
    """No timer message is sent when the charger is unplugged."""
    coordinator = _make_main_coordinator()
    with (
        patch(
            "custom_components.beny_wifi.coordinator.get_entity_state_by_key",
            return_value=MagicMock(state="unplugged"),
        ),
        patch.object(coordinator, "_send_udp_request") as send,
    ):
        await coordinator.async_set_timer("Beny", "08:00", "10:30")

    send.assert_not_called()


@pytest.mark.asyncio
async def test_reset_timer_sends_reset_message():
    """Resetting the timer sends the RESET_TIMER message."""
    coordinator = _make_main_coordinator()
    with (
        patch(
            "custom_components.beny_wifi.coordinator.get_entity_state_by_key",
            return_value=MagicMock(state="standby"),
        ),
        patch.object(coordinator, "_send_udp_request") as send,
    ):
        await coordinator.async_reset_timer("Beny")

    assert send.call_count == 1
    request = send.call_args[0][0].decode("ascii")
    assert request == build_message(CLIENT_MESSAGE.RESET_TIMER, {"pin": TEST_PIN})


@pytest.mark.parametrize("max_current", [5, 33], ids=["too_low", "too_high"])
@pytest.mark.asyncio
async def test_set_max_current_out_of_range(max_current):
    """Current limits outside 6-32 A are rejected before anything is sent."""
    coordinator = _make_main_coordinator()
    with patch.object(coordinator, "_send_udp_request") as send:
        with pytest.raises(ValueError, match="between 6 and 32"):
            await coordinator.async_set_max_current("Beny", max_current)

    send.assert_not_called()


@pytest.mark.parametrize(
    "max_current",
    [6, 16, 32],
    ids=["lower_bound", "middle", "upper_bound"],
)
@pytest.mark.asyncio
async def test_set_max_current_in_range(max_current):
    """In-range current limits are sent to the charger."""
    coordinator = _make_main_coordinator()
    with patch.object(coordinator, "_send_udp_request") as send:
        await coordinator.async_set_max_current("Beny", max_current)

    assert send.call_count == 1
    request = send.call_args[0][0].decode("ascii")
    expected = build_message(
        CLIENT_MESSAGE.SET_MAX_CURRENT,
        {"pin": TEST_PIN, "max_current": f"{max_current:02x}"},
    )
    assert request == expected


# --- Main coordinator: DLB config ---


@pytest.mark.asyncio
async def test_set_dlb_config_updates_cache_and_persists():
    """Supplied DLB overrides update the cache and persist it to the entry options."""
    coordinator = _make_main_coordinator()
    ack = CHARGE_CONTROL_RFID_ON.encode("ascii")
    with patch.object(coordinator, "_send_udp_request", return_value=ack):
        await coordinator.async_set_dlb_config(
            "Beny", dlb_enabled=True, dlb_mode=DLB_MODE.HYBRID, hybrid_current=20
        )

    assert coordinator._dlb_config["dlb_enabled"] == 0x01
    assert coordinator._dlb_config["dlb_mode"] == 20
    assert coordinator._dlb_config["hybrid_current"] == 20
    assert coordinator.hass.config_entries.async_update_entry.call_count == 1
    persisted = coordinator.hass.config_entries.async_update_entry.call_args
    assert persisted.kwargs["options"]["dlb_config"] == coordinator._dlb_config


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"night_start": 24}, "night_start must be 0-23"),
        ({"night_end": -1}, "night_end must be 0-23"),
        ({"anti_overload_value": 0}, "anti_overload_value must be between 1 and 99"),
        ({"anti_overload_value": 100}, "anti_overload_value must be between 1 and 99"),
        (
            {"dlb_mode": DLB_MODE.HYBRID, "hybrid_current": 99},
            "hybrid_current must be between",
        ),
    ],
    ids=[
        "night_start_too_high",
        "night_end_negative",
        "anti_overload_zero",
        "anti_overload_too_high",
        "hybrid_current_is_sentinel",
    ],
)
@pytest.mark.asyncio
async def test_set_dlb_config_validation_errors(kwargs, message):
    """Invalid DLB parameters raise ValueError before anything is sent."""
    coordinator = _make_main_coordinator()
    with patch.object(coordinator, "_send_udp_request") as send:
        with pytest.raises(ValueError, match=message):
            await coordinator.async_set_dlb_config("Beny", **kwargs)

    send.assert_not_called()


@pytest.mark.parametrize(
    ("anti_overload", "expected_byte"),
    [(True, 63), (False, 0x00)],
    ids=["enabled_uses_threshold", "disabled_sends_zero"],
)
@pytest.mark.asyncio
async def test_set_dlb_config_anti_overload_toggle(anti_overload, expected_byte):
    """Toggling anti overload uses the stored threshold when enabled and 0x00 when disabled."""
    coordinator = _make_main_coordinator()
    ack = CHARGE_CONTROL_RFID_ON.encode("ascii")
    with patch.object(coordinator, "_send_udp_request", return_value=ack):
        await coordinator.async_set_dlb_config("Beny", anti_overload=anti_overload)

    assert coordinator._dlb_config["anti_overload"] == expected_byte


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"anti_overload": True}, "Anti Overload"),
        ({"anti_overload": False}, "Anti Overload"),
    ],
    ids=["enable", "disable"],
)
@pytest.mark.asyncio
async def test_set_dlb_config_sends_message(kwargs, message):
    """The SET_DLB_CONFIG message carries the full config byte layout."""
    coordinator = _make_main_coordinator()
    ack = CHARGE_CONTROL_RFID_ON.encode("ascii")
    with patch.object(coordinator, "_send_udp_request", return_value=ack) as send:
        await coordinator.async_set_dlb_config("Beny", **kwargs)

    request = send.call_args[0][0].decode("ascii")
    assert request.startswith("55aa6b00120000cb346b")


# --- Main coordinator: stale tracking ---


def test_stale_count_threshold():
    """A field becomes stale after STALE_THRESHOLD consecutive misses and recovers on data."""
    coordinator = _make_main_coordinator()
    coordinator.STALE_THRESHOLD = 3

    coordinator._update_stale_count("grid_power", None)
    coordinator._update_stale_count("grid_power", None)
    assert not coordinator.is_field_stale("grid_power")

    coordinator._update_stale_count("grid_power", None)
    assert coordinator.is_field_stale("grid_power")

    coordinator._update_stale_count("grid_power", -0.99)
    assert not coordinator.is_field_stale("grid_power")


def test_normalize_timer_fields_fills_missing():
    """Missing timer fields from variant firmware default to an unset timer."""
    data = normalize_timer_fields({"power": 368})

    assert data["timer_state"] == "UNSET"
    assert data["timer_start_h"] == 0
    assert data["timer_start_min"] == 0
    assert data["timer_end_h"] == 0
    assert data["timer_end_min"] == 0
    assert data["power"] == 368


def test_normalize_timer_fields_keeps_existing():
    """Present timer fields are not overwritten."""
    data = normalize_timer_fields(
        {
            "timer_state": "START_END_TIME",
            "timer_start_h": 8,
            "timer_start_min": 0,
            "timer_end_h": 10,
            "timer_end_min": 30,
        }
    )

    assert data["timer_state"] == "START_END_TIME"
    assert data["timer_start_h"] == 8
    assert data["timer_end_min"] == 30


# --- Live coordinator ---


@pytest.mark.asyncio
async def test_live_update_values_1p():
    """A live poll converts power to kW and passes through currents and voltages."""
    main = _make_main_coordinator()
    live = _make_live_coordinator(main)
    with patch.object(live, "_send_live_udp", side_effect=[VALUES_1P.encode("ascii")]):
        data = await live._async_update_data()

    assert data["power"] == 368.0
    assert data["current1"] == 160
    assert data["voltage1"] == 230
    assert data["max_current"] == 16


@pytest.mark.asyncio
async def test_live_update_values_3p():
    """A live poll on a 3-phase charger returns all phase currents and voltages."""
    main = _make_main_coordinator()
    live = _make_live_coordinator(main)
    with patch.object(live, "_send_live_udp", side_effect=[VALUES_3P.encode("ascii")]):
        data = await live._async_update_data()

    assert data["power"] == 368.0
    assert data["current1"] == 10
    assert data["current2"] == 11
    assert data["current3"] == 12
    assert data["voltage1"] == 230
    assert data["voltage2"] == 230
    assert data["voltage3"] == 230


@pytest.mark.asyncio
async def test_live_update_dlb_powers():
    """With DLB enabled the live poll also fetches the DLB power packet."""
    main = _make_main_coordinator(dlb=True)
    live = _make_live_coordinator(main, dlb=True)
    with patch.object(
        live,
        "_send_live_udp",
        side_effect=[VALUES_1P.encode("ascii"), DLB_1P.encode("ascii")],
    ) as send:
        data = await live._async_update_data()

    assert send.call_count == 2
    assert data["power"] == 368.0
    assert data["solar_power"] == 2.74
    assert data["house_power"] == 3.71
    assert data["grid_power"] == -0.99
    assert data["ev_power"] == 0.0
    assert main.is_field_stale("grid_power") is False


@pytest.mark.asyncio
async def test_live_update_missing_dlb_marks_stale():
    """A failed DLB fetch increments the main coordinator's stale counters."""
    main = _make_main_coordinator(dlb=True)
    main.STALE_THRESHOLD = 3
    live = _make_live_coordinator(main, dlb=True)
    with patch.object(
        live,
        "_send_live_udp",
        side_effect=[VALUES_1P.encode("ascii"), UpdateFailed("Live UDP request timed out")],
    ):
        await live._async_update_data()

    assert main._stale_counts["grid_power"] == 1


@pytest.mark.asyncio
async def test_live_cache_serves_during_failures():
    """Failed polls keep serving cached values until the miss threshold is reached."""
    from custom_components.beny_wifi.coordinator import _LIVE_CACHE_MISS_THRESHOLD

    main = _make_main_coordinator()
    live = _make_live_coordinator(main)
    with patch.object(live, "_send_live_udp", side_effect=[VALUES_1P.encode("ascii")]):
        data = await live._async_update_data()
    assert data["power"] == 368.0

    for _ in range(_LIVE_CACHE_MISS_THRESHOLD):
        with patch.object(
            live, "_send_live_udp", side_effect=UpdateFailed("Live UDP request timed out")
        ):
            data = await live._async_update_data()

    assert "power" not in data


@pytest.mark.asyncio
async def test_live_cache_hit_resets_miss_counter():
    """A fresh value between failures resets the miss counter."""
    main = _make_main_coordinator()
    live = _make_live_coordinator(main)
    with patch.object(live, "_send_live_udp", side_effect=[VALUES_1P.encode("ascii")]):
        await live._async_update_data()

    with patch.object(
        live, "_send_live_udp", side_effect=UpdateFailed("Live UDP request timed out")
    ):
        data = await live._async_update_data()
    assert data["power"] == 368.0
    assert live._miss_counts["power"] == 1

    with patch.object(live, "_send_live_udp", side_effect=[VALUES_1P.encode("ascii")]):
        data = await live._async_update_data()
    assert data["power"] == 368.0
    assert live._miss_counts["power"] == 0
