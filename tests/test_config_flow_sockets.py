"""Socket-level tests for the Beny Wifi config flow discovery."""
from unittest.mock import MagicMock, patch

import pytest

from custom_components.beny_wifi.const import calculate_checksum
from custom_components.beny_wifi.config_flow import BenyWifiConfigFlow

VALID_PIN = "123456"
VALID_SERIAL = "123456789"
SERIAL_HEX = f"{int(VALID_SERIAL):08x}"
PIN_HEX = f"{int(VALID_PIN):05x}"


def _frame(body: str) -> str:
    """Append a valid checksum to a message body."""
    return body + f"{calculate_checksum(body + '00'):02x}"


def _handshake_reply() -> str:
    """Build a HANDSHAKE reply announcing serial, IP and port."""
    body = (
        "55cc"          # header
        "71"            # message type
        "0011"          # message id 17 → HANDSHAKE
        "00"            # filler
        f"{SERIAL_HEX}"  # serial at 12-20
        "c0a80122"      # ip 192.168.1.34 at 20-28
        "0d05"          # port 3333 at 28-32
    )
    return _frame(body)


def _model_reply(model: str = "BCP-AT1N-L") -> str:
    """Build a SEND_MODEL reply carrying an ASCII model name.

    get_model treats the first 8 bytes as a fixed header and reads the model
    from the first printable byte afterwards, so the name starts at byte 8.
    """
    model_hex = model.encode().hex()
    body = (
        "55cc"
        "71"
        "0020"          # message id 32 → SEND_MODEL
        "04"            # request_type MODEL (chars 10-12)
        "0000"          # header padding up to byte 8
        f"{model_hex}"
        "00"            # terminator
    )
    return _frame(body)


def _socketReturning(*replies):
    """Create a socket mock whose recvfrom yields the given replies in order."""
    sock = MagicMock()
    scripted = list(replies)
    sock.recvfrom.side_effect = lambda size: (scripted.pop(0).encode("ascii"), ("192.168.1.34", 3333))
    return sock


@pytest.mark.asyncio
async def test_poll_devices_broadcast_and_model_request_succeed():
    """A broadcast handshake plus model reply resolve the charger completely."""
    flow = BenyWifiConfigFlow()

    broadcast_sock = _socketReturning(_handshake_reply())
    model_sock = _socketReturning(_model_reply())

    with (
        patch(
            "custom_components.beny_wifi.config_flow.socket.socket",
            side_effect=[broadcast_sock, model_sock],
        ),
        patch("time.sleep"),
    ):
        result = await flow._poll_devices(VALID_SERIAL, PIN_HEX, None, 3333)

    assert result is not None
    assert result["serial_number"] == VALID_SERIAL
    assert result["ip_address"] == "192.168.1.34"
    assert result["port"] == 3333
    assert result["model"] == "BCP-AT1N-L"
    assert flow._errors == {}


@pytest.mark.asyncio
async def test_poll_devices_falls_back_to_second_model_header():
    """When the 55aa10 model request fails, the 55aa04 variant is attempted."""
    flow = BenyWifiConfigFlow()

    broadcast_sock = _socketReturning(_handshake_reply())
    failing_sock = MagicMock()
    failing_sock.recvfrom.side_effect = TimeoutError
    model_sock = _socketReturning(_model_reply())

    with (
        patch(
            "custom_components.beny_wifi.config_flow.socket.socket",
            side_effect=[broadcast_sock, failing_sock, failing_sock, failing_sock, model_sock],
        ),
        patch("time.sleep"),
    ):
        result = await flow._poll_devices(VALID_SERIAL, PIN_HEX, None, 3333)

    assert result is not None
    assert result["model"] == "BCP-AT1N-L"


@pytest.mark.asyncio
async def test_poll_devices_access_denied_during_broadcast():
    """An access-denied broadcast reply aborts discovery with access_denied."""
    flow = BenyWifiConfigFlow()

    denied = _frame("55cc100008deadbeef")
    broadcast_sock = _socketReturning(denied)

    with patch(
        "custom_components.beny_wifi.config_flow.socket.socket",
        side_effect=[broadcast_sock],
    ):
        result = await flow._poll_devices(VALID_SERIAL, PIN_HEX, None, 3333)

    assert result is None
    assert flow._errors == {"base": "access_denied"}


@pytest.mark.asyncio
async def test_poll_devices_invalid_checksum_reply_is_ignored():
    """A corrupt broadcast reply is skipped and discovery continues to timeout."""
    flow = BenyWifiConfigFlow()

    corrupt = _handshake_reply()[:-2] + "00"
    broadcast_sock = MagicMock()
    broadcast_sock.recvfrom.side_effect = [
        (corrupt.encode("ascii"), ("192.168.1.34", 3333)),
        TimeoutError,
    ]

    with patch(
        "custom_components.beny_wifi.config_flow.socket.socket",
        side_effect=[broadcast_sock],
    ):
        result = await flow._poll_devices(VALID_SERIAL, PIN_HEX, None, 3333)

    assert result is None
    assert flow._errors == {"base": "cannot_resolve_ip"}


@pytest.mark.asyncio
async def test_poll_devices_unicast_fallback_when_broadcast_has_no_ip():
    """With a manual IP, a broadcast reply without an IP falls back to unicast."""
    flow = BenyWifiConfigFlow()

    # A recognized status frame carries no ip, so the broadcast result has none.
    status_reply = "55cc1000156e000001000000000000000000000000b5"
    broadcast_sock = _socketReturning(status_reply)
    unicast_sock = _socketReturning(_handshake_reply())
    model_sock = _socketReturning(_model_reply())

    with (
        patch(
            "custom_components.beny_wifi.config_flow.socket.socket",
            side_effect=[broadcast_sock, unicast_sock, model_sock],
        ),
        patch("time.sleep"),
    ):
        result = await flow._poll_devices(VALID_SERIAL, PIN_HEX, "192.168.1.34", 3333)

    assert result is not None
    assert result["ip_address"] == "192.168.1.34"
    assert result["model"] == "BCP-AT1N-L"


@pytest.mark.asyncio
async def test_poll_devices_unicast_fallback_failure_reports_cannot_communicate():
    """When both broadcast and unicast fail, cannot_communicate is reported."""
    flow = BenyWifiConfigFlow()

    silent_sock = MagicMock()
    silent_sock.recvfrom.side_effect = TimeoutError

    with patch(
        "custom_components.beny_wifi.config_flow.socket.socket",
        side_effect=[silent_sock, silent_sock],
    ):
        result = await flow._poll_devices(VALID_SERIAL, PIN_HEX, "192.168.1.34", 3333)

    assert result is None
    assert flow._errors == {"base": "cannot_communicate"}


@pytest.mark.asyncio
async def test_poll_devices_broadcast_socket_error():
    """A socket-level exception during broadcast becomes cannot_communicate."""
    flow = BenyWifiConfigFlow()

    with patch(
        "custom_components.beny_wifi.config_flow.socket.socket",
        side_effect=OSError("no route to host"),
    ):
        result = await flow._poll_devices(VALID_SERIAL, PIN_HEX, None, 3333)

    assert result is None
    assert flow._errors == {"base": "cannot_communicate"}


@pytest.mark.asyncio
async def test_poll_devices_ocpp_model_is_rejected():
    """An OCPP-only model discovered at the end of discovery aborts setup."""
    flow = BenyWifiConfigFlow()

    broadcast_sock = _socketReturning(_handshake_reply())
    model_sock = _socketReturning(_model_reply("BCPP-AT2N-32"))

    with (
        patch(
            "custom_components.beny_wifi.config_flow.socket.socket",
            side_effect=[broadcast_sock, model_sock],
        ),
        patch("time.sleep"),
    ):
        result = await flow._poll_devices(VALID_SERIAL, PIN_HEX, None, 3333)

    assert result is None
    assert flow._errors == {"base": "unsupported_ocpp_model"}


def test_send_model_request_all_retries_fail():
    """Exhausted model request retries set cannot_communicate and return None."""
    flow = BenyWifiConfigFlow()

    silent_sock = MagicMock()
    silent_sock.recvfrom.side_effect = TimeoutError

    with (
        patch(
            "custom_components.beny_wifi.config_flow.socket.socket",
            return_value=silent_sock,
        ),
        patch("time.sleep"),
    ):
        result = flow._send_model_request("192.168.1.34", 3333, PIN_HEX, "55aa10")

    assert result is None
    assert flow._errors == {"base": "cannot_communicate"}
    assert silent_sock.sendto.call_count == 3
