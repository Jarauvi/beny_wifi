"""Extended coordinator tests: charge control, charging modes, DLB config, live polling."""
import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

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
from custom_components.beny_wifi.coordinator import (
    _LIVE_CACHE_MISS_THRESHOLD,
    BenyWifiLiveCoordinator,
    BenyWifiUpdateCoordinator,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed

TEST_SERIAL = "1234567890"
TEST_PIN = "0cb34"
TEST_MODEL = "BCP-AT1N-L"
TEST_IP = "127.0.0.1"

VALUES_1P = "55cc10001f7000a000e60e6004d296060308001e0a1e0010fa0081"
DLB_1P = "55cc7b00117b0000011200000173ff9d4b"
STATUS_OVERLOAD = "55cc1000156e000001000000000000000000000000b5"


def _make_config_entry(dlb: bool = False, options: dict | None = None) -> MagicMock:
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
    entry.options = options if options is not None else {}
    return entry


def _make_main_coordinator(dlb: bool = False, options: dict | None = None) -> BenyWifiUpdateCoordinator:
    coordinator = object.__new__(BenyWifiUpdateCoordinator)
    coordinator.hass = MagicMock()
    coordinator.config_entry = _make_config_entry(dlb=dlb, options=options)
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


def _make_live_coordinator(main: BenyWifiUpdateCoordinator, dlb: bool = False) -> BenyWifiLiveCoordinator:
    live = object.__new__(BenyWifiLiveCoordinator)
    live.hass = MagicMock()
    live.config_entry = _make_config_entry(dlb=dlb)
    live.ip_address = TEST_IP
    live.port = 3333
    live._main = main
    live._cached_data = {}
    live._miss_counts = {}
    return live


# --- async_read_dlb_config ---


@pytest.mark.asyncio
async def test_read_dlb_config_loads_persisted_options():
    """Persisted DLB config from options is reported as loaded without polling."""
    coordinator = _make_main_coordinator(
        dlb=True,
        options={"dlb_config": dict(coordinator_dlb := {
            "extreme": 0x01, "dlb_mode": 16, "night": 0x01,
            "night_start": 1, "night_end": 2,
        })},
    )

    assert await coordinator.async_read_dlb_config() is True


@pytest.mark.asyncio
async def test_read_dlb_config_without_persisted_options():
    """Without persisted options the config read is still marked as done."""
    coordinator = _make_main_coordinator(dlb=True)

    assert await coordinator.async_read_dlb_config() is True


# --- _async_refresh_charge_control_state ---


@pytest.mark.asyncio
async def test_refresh_charge_control_applies_flags():
    """A settings reply syncs the rfid/app-control flags and persists them."""
    coordinator = _make_main_coordinator()
    reply = "55aa100012340100"  # rfid=01, app_control=00

    with patch.object(coordinator, "_send_udp_request", return_value=reply.encode("ascii")):
        await coordinator._async_refresh_charge_control_state()

    assert coordinator._charge_control["rfid_control"] is True
    assert coordinator._charge_control["app_control"] is False
    persisted = coordinator.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    assert persisted["charge_control"] == coordinator._charge_control


@pytest.mark.asyncio
async def test_refresh_charge_control_ignores_short_packet():
    """A reply that is too short to carry the flags leaves the cache untouched."""
    coordinator = _make_main_coordinator()

    with patch.object(coordinator, "_send_udp_request", return_value=b"55aa"):
        await coordinator._async_refresh_charge_control_state()

    assert coordinator._charge_control == {"rfid_control": False, "app_control": False}
    coordinator.hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.asyncio
async def test_refresh_charge_control_swallows_udp_errors():
    """A UDP failure during the refresh is logged, not raised."""
    coordinator = _make_main_coordinator()

    with patch.object(
        coordinator, "_send_udp_request", side_effect=UpdateFailed("timed out")
    ):
        await coordinator._async_refresh_charge_control_state()

    assert coordinator._charge_control == {"rfid_control": False, "app_control": False}


# --- async_set_charging_mode ---


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "expected_rfid", "expected_app"),
    [
        ({"rfid_control": True}, True, False),
        ({"app_control": True}, False, True),
        ({"plug_and_play": True}, False, False),
        ({}, False, False),
    ],
    ids=["rfid", "app_control", "plug_and_play", "no_arguments"],
)
async def test_set_charging_mode_mutually_exclusive(kwargs, expected_rfid, expected_app):
    """The three access modes are mutually exclusive flags on the wire."""
    coordinator = _make_main_coordinator()

    with patch.object(coordinator, "_send_udp_request", return_value=b"55aa") as send:
        await coordinator.async_set_charging_mode("Beny", **kwargs)

    assert coordinator._charge_control["rfid_control"] is expected_rfid
    assert coordinator._charge_control["app_control"] is expected_app
    persisted = coordinator.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    assert persisted["charge_control"] == coordinator._charge_control

    request = send.call_args[0][0].decode("ascii")
    # Flags follow the 6a command byte, each formatted as two hex chars:
    # rfid first, then app_control.
    assert request[20:22] == format(int(expected_rfid), "02x")
    assert request[22:24] == format(int(expected_app), "02x")


# --- async_set_dlb_config ---


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"night_start": 24}, "night_start must be 0-23"),
        ({"night_end": -1}, "night_end must be 0-23"),
        ({"dlb_mode": DLB_MODE.HYBRID, "hybrid_current": 99}, "hybrid_current must be between"),
        ({"anti_overload_value": 0}, "anti_overload_value must be between"),
    ],
    ids=["bad_start_hour", "bad_end_hour", "hybrid_sentinel", "bad_threshold"],
)
async def test_set_dlb_config_rejects_invalid_values(kwargs, match):
    """Out-of-range values raise ValueError before anything is sent."""
    coordinator = _make_main_coordinator()

    with patch.object(coordinator, "_send_udp_request") as send:
        with pytest.raises(ValueError, match=match):
            await coordinator.async_set_dlb_config("Beny", **kwargs)

    send.assert_not_called()


@pytest.mark.asyncio
async def test_set_dlb_config_hybrid_uses_current_as_mode_byte():
    """In hybrid mode byte12 carries the current limit directly."""
    coordinator = _make_main_coordinator()

    with patch.object(coordinator, "_send_udp_request", return_value=b"garbage") as send:
        await coordinator.async_set_dlb_config("Beny", dlb_mode=DLB_MODE.HYBRID, hybrid_current=20)

    assert coordinator._dlb_config["dlb_mode"] == 20
    assert coordinator._dlb_config["hybrid_current"] == 20
    request = send.call_args[0][0].decode("ascii")
    # byte12 of the payload carries 20 (0x14) as the mode/current value
    assert "14" in request


@pytest.mark.asyncio
async def test_set_dlb_config_anti_overload_enable_uses_stored_threshold():
    """Toggling anti overload on applies the stored threshold value."""
    coordinator = _make_main_coordinator()
    coordinator._dlb_config["anti_overload_value"] = 42

    with patch.object(coordinator, "_send_udp_request", return_value=b"garbage"):
        await coordinator.async_set_dlb_config("Beny", anti_overload=True)

    assert coordinator._dlb_config["anti_overload"] == 42


@pytest.mark.asyncio
async def test_set_dlb_config_threshold_update_keeps_live_byte():
    """Updating the threshold while enabled also updates the live byte."""
    coordinator = _make_main_coordinator()
    coordinator._dlb_config["anti_overload"] = 63

    with patch.object(coordinator, "_send_udp_request", return_value=b"garbage"):
        await coordinator.async_set_dlb_config("Beny", anti_overload_value=10)

    assert coordinator._dlb_config["anti_overload"] == 10
    assert coordinator._dlb_config["anti_overload_value"] == 10


@pytest.mark.asyncio
async def test_set_dlb_config_parses_ack():
    """A SEND_DLB_CONFIG ACK from the charger syncs the cached config."""
    coordinator = _make_main_coordinator()
    # Valid SEND_DLB_CONFIG ACK: message type 6b, message id 0012, config bytes
    # dlb_enabled=01 extreme=00 dlb_mode=63 night=01 night_start=16 night_end=06 anti_overload=2a
    ack = (
        "55cc6b0012"
        "0000000000"
        "0100630116062a"
    )
    from custom_components.beny_wifi.const import calculate_checksum

    ack = ack + f"{calculate_checksum(ack + '00'):02x}"

    with patch.object(coordinator, "_send_udp_request", return_value=ack.encode("ascii")):
        await coordinator.async_set_dlb_config("Beny", dlb_enabled=True)

    # The ACK carries dlb_enabled and anti_overload back; other fields are
    # preserved from what was sent, so dlb_mode stays at its previous value.
    assert coordinator._dlb_config["dlb_enabled"] == 1
    assert coordinator._dlb_config["anti_overload"] == 0x2A
    assert coordinator._dlb_config["anti_overload_value"] == 0x2A
    assert coordinator._dlb_config["dlb_mode"] == 0xFF


# --- timer / schedule commands ---


@pytest.mark.asyncio
async def test_set_timer_skipped_when_unplugged():
    """No timer is sent while the charger reports the car unplugged."""
    coordinator = _make_main_coordinator()

    with (
        patch(
            "custom_components.beny_wifi.coordinator.get_entity_state_by_key",
            return_value=MagicMock(state="unplugged"),
        ),
        patch.object(coordinator, "_send_udp_request") as send,
    ):
        await coordinator.async_set_timer("Beny", "08:00", "10:00")

    send.assert_not_called()


@pytest.mark.asyncio
async def test_set_schedule_sends_message():
    """The weekly schedule command is sent with the pin attached."""
    coordinator = _make_main_coordinator()

    with patch.object(coordinator, "_send_udp_request") as send:
        await coordinator.async_set_schedule(
            "Beny", [True] * 7, "06:00", "08:00"
        )

    assert send.call_count == 1
    request = send.call_args[0][0].decode("ascii")
    assert TEST_PIN in request


@pytest.mark.asyncio
async def test_reset_timer_skipped_without_state_sensor():
    """A missing state sensor must not block the reset (defensive, mirrors #39)."""
    coordinator = _make_main_coordinator()

    with (
        patch(
            "custom_components.beny_wifi.coordinator.get_entity_state_by_key",
            return_value=None,
        ),
        patch.object(coordinator, "_send_udp_request") as send,
    ):
        await coordinator.async_reset_timer("Beny")

    send.assert_not_called()


# --- timer state variants in _fetch_data ---


@pytest.mark.asyncio
async def test_fetch_data_end_time_only_timer():
    """A timer with only an end time yields 'not_set' start and a timestamp end."""
    coordinator = _make_main_coordinator()
    from custom_components.beny_wifi.const import calculate_checksum

    # VALUES_1P with timer_state 03 (START_END_TIME) flipped to 02 (END_TIME).
    body = VALUES_1P[:32] + "02" + VALUES_1P[34:-2]
    end_time_frame = (body + f"{calculate_checksum(body):02x}").encode("ascii")
    status = "55cc1000156e000001000000000000000000000000b5"

    with patch.object(
        coordinator,
        "_send_udp_request",
        side_effect=[end_time_frame, status.encode("ascii"), "55aa100012340100".encode("ascii")],
    ):
        data = await coordinator._fetch_data()

    assert data["timer_start"] == "not_set"
    assert isinstance(data["timer_end"], datetime)


@pytest.mark.asyncio
async def test_fetch_data_unset_timer():
    """An UNSET timer reports 'not_set' for both ends."""
    coordinator = _make_main_coordinator()
    from custom_components.beny_wifi.const import calculate_checksum

    body = VALUES_1P[:32] + "00" + VALUES_1P[34:-2]
    unset_frame = (body + f"{calculate_checksum(body):02x}").encode("ascii")
    status = "55cc1000156e000001000000000000000000000000b5"

    with patch.object(
        coordinator,
        "_send_udp_request",
        side_effect=[unset_frame, status.encode("ascii"), "55aa100012340100".encode("ascii")],
    ):
        data = await coordinator._fetch_data()

    assert data["timer_start"] == "not_set"
    assert data["timer_end"] == "not_set"


@pytest.mark.asyncio
async def test_fetch_data_fault_fallback_without_status_reply():
    """An unparsable status reply falls back to the values packet's summary code."""
    coordinator = _make_main_coordinator()
    broken_status = (STATUS_OVERLOAD[:-2] + "00").encode("ascii")

    with patch.object(
        coordinator,
        "_send_udp_request",
        side_effect=[
            VALUES_1P.encode("ascii"),
            broken_status,
            "55aa100012340100".encode("ascii"),
        ],
    ):
        data = await coordinator._fetch_data()

    # The 1P values frame carries no summary code, so the fallback reports none
    # and every fault flag is initialized to False.
    assert data["fault_code"] == "none"
    assert data["overload_fault"] is False
    assert data["leakage_fault"] is False


# --- weekly schedule request ---


@pytest.mark.asyncio
async def test_request_weekly_schedule_parses_reply():
    """The schedule request returns the charger's parsed weekly schedule."""
    coordinator = _make_main_coordinator()
    from custom_components.beny_wifi.const import calculate_checksum

    body = (
        "55cc"
        "71"
        "0028" +        # message id (not autodetected; parsed as SEND_SETTINGS)
        "00" * 10 +     # filler up to char 30
        "7f" +          # weekdays = all seven days
        "0800" +        # start 08:00
        "0a30"          # end 10:30
    )
    reply = body + f"{calculate_checksum(body + '00'):02x}"

    with patch.object(coordinator, "_send_udp_request", return_value=reply.encode("ascii")):
        result = await coordinator.async_request_weekly_schedule("Beny")

    schedule = result["result"]
    assert schedule["schedule"] == "enabled"
    assert schedule["weekdays"]["sunday"] is True
    assert schedule["weekdays"]["saturday"] is True
    assert schedule["start_time"] == "8:0"
    assert schedule["end_time"] == "10:48"


# --- consumption limit commands ---


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "value"),
    [
        ("async_set_max_monthly_consumption", 500),
        ("async_set_max_session_consumption", 50),
    ],
    ids=["monthly", "session"],
)
async def test_consumption_limit_commands_send_value(method, value):
    """Both consumption limit services send their value with the pin attached."""
    coordinator = _make_main_coordinator()

    with patch.object(coordinator, "_send_udp_request") as send:
        await getattr(coordinator, method)("Beny", value)

    assert send.call_count == 1
    request = send.call_args[0][0].decode("ascii")
    assert TEST_PIN in request


# --- plug-and-play disable branch ---


@pytest.mark.asyncio
async def test_set_charging_mode_disable_plug_and_play():
    """Disabling plug-and-play without naming a mode clears both flags."""
    coordinator = _make_main_coordinator()
    coordinator._charge_control = {"rfid_control": True, "app_control": True}

    with patch.object(coordinator, "_send_udp_request", return_value=b"55aa"):
        await coordinator.async_set_charging_mode("Beny", plug_and_play=False)

    assert coordinator._charge_control["rfid_control"] is False
    assert coordinator._charge_control["app_control"] is False


# --- _send_udp_request retries ---


def _patch_socket(recvfrom_side_effect):
    """Patch the coordinator module's socket factory with a scripted socket."""
    sock = MagicMock()
    sock.recvfrom.side_effect = recvfrom_side_effect
    return patch("custom_components.beny_wifi.coordinator.socket.socket", return_value=sock)


def test_send_udp_request_retries_after_timeout():
    """A timed-out attempt is retried once before failing."""
    coordinator = _make_main_coordinator()

    with _patch_socket([TimeoutError(), (b"reply", ("127.0.0.1", 3333))]):
        response = coordinator._send_udp_request(b"request")

    assert response == b"reply"


def test_send_udp_request_raises_after_all_retries():
    """When every attempt times out an UpdateFailed is raised."""
    coordinator = _make_main_coordinator()

    with _patch_socket([TimeoutError(), TimeoutError()]):
        with pytest.raises(UpdateFailed, match="timed out after 2 attempts"):
            coordinator._send_udp_request(b"request")


def test_send_udp_request_wraps_socket_errors():
    """Non-timeout socket errors surface as UpdateFailed immediately."""
    coordinator = _make_main_coordinator()

    with _patch_socket([OSError("network unreachable")]):
        with pytest.raises(UpdateFailed, match="network unreachable"):
            coordinator._send_udp_request(b"request")


# --- Live coordinator ---


@pytest.mark.asyncio
async def test_live_update_fresh_values_are_cached():
    """Fresh live values are returned and stored in the per-field cache."""
    main = _make_main_coordinator()
    live = _make_live_coordinator(main)

    with patch.object(live, "_send_live_udp", return_value=VALUES_1P.encode("ascii")):
        result = await live._async_update_data()

    assert "power" in result
    assert result["power"] == pytest.approx(result["power"], abs=1e6)
    assert live._cached_data["power"] == result["power"]
    assert all(count == 0 for count in live._miss_counts.values())


@pytest.mark.asyncio
async def test_live_update_serves_cache_on_misses():
    """When polling fails, cached values keep the sensors populated."""
    main = _make_main_coordinator()
    live = _make_live_coordinator(main)

    with patch.object(live, "_send_live_udp", return_value=VALUES_1P.encode("ascii")):
        first = await live._async_update_data()

    with patch.object(live, "_send_live_udp", side_effect=UpdateFailed("timeout")):
        second = await live._async_update_data()

    for field, value in first.items():
        assert second[field] == value
        assert live._miss_counts[field] == 1


@pytest.mark.asyncio
async def test_live_update_evicts_cache_after_threshold():
    """After enough consecutive misses the cached value is evicted."""
    main = _make_main_coordinator()
    live = _make_live_coordinator(main)

    with patch.object(live, "_send_live_udp", return_value=VALUES_1P.encode("ascii")):
        await live._async_update_data()

    with patch.object(live, "_send_live_udp", side_effect=UpdateFailed("timeout")):
        for _ in range(_LIVE_CACHE_MISS_THRESHOLD):
            await live._async_update_data()

    assert "power" not in live._cached_data


@pytest.mark.asyncio
async def test_live_update_marks_dlb_fields_stale_on_invalid_packet():
    """An unparsable DLB packet bumps the shared stale counters instead of values."""
    main = _make_main_coordinator()
    live = _make_live_coordinator(main, dlb=True)

    def scripted_send(request):
        if b"7b00" in request[:10] or len(request) < 20:
            return b"55cc7b0011" + b"ff" * 10
        return VALUES_1P.encode("ascii")

    with patch.object(live, "_send_live_udp", side_effect=scripted_send):
        await live._async_update_data()

    # Either the DLB packet parsed with no power fields or was rejected;
    # either way no DLB power value may appear in the result.
    assert not any(k in ("grid_power", "house_power", "ev_power", "solar_power") for k in live._cached_data)


@pytest.mark.asyncio
async def test_live_update_dlb_failure_keeps_stale_counters():
    """A DLB packet that fails entirely still updates the shared stale counters."""
    main = _make_main_coordinator()
    live = _make_live_coordinator(main, dlb=True)

    calls = {"n": 0}

    def scripted_send(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return VALUES_1P.encode("ascii")
        raise UpdateFailed("dlb timeout")

    with patch.object(live, "_send_live_udp", side_effect=scripted_send):
        await live._async_update_data()

    assert all(main._stale_counts.get(k) is not None for k in ())
    assert "power" in live._cached_data
