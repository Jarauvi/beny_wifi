"""Tests for the UDP inter-exchange gap (charger ignores rapid follow-up requests)."""
import time
from unittest.mock import MagicMock, patch

import custom_components.beny_wifi.coordinator as coord_mod
from custom_components.beny_wifi.coordinator import (
    BenyWifiLiveCoordinator,
    BenyWifiUpdateCoordinator,
    UDP_INTER_EXCHANGE_GAP,
)


def _bare_main_coordinator() -> BenyWifiUpdateCoordinator:
    """Create a coordinator instance without the Home Assistant harness."""
    coordinator = object.__new__(BenyWifiUpdateCoordinator)
    coordinator.ip_address = "127.0.0.1"
    coordinator.port = 3333
    coordinator._last_udp_reply = 0.0
    return coordinator


def _fake_socket(monkeypatch) -> MagicMock:
    """Patch socket.socket so sends are recorded without any networking."""
    sock = MagicMock()
    sends: list[float] = []
    sock.sendto.side_effect = lambda data, addr: sends.append(time.monotonic())
    sock.recvfrom.return_value = (b"55cc" + b"0" * 68, ("127.0.0.1", 3333))
    monkeypatch.setattr(coord_mod.socket, "socket", lambda *args, **kwargs: sock)
    monkeypatch.setattr(sock, "_sends", sends, raising=False)
    return sock


def test_gap_not_enforced_on_first_send(monkeypatch):
    """The very first request must not be delayed."""
    coordinator = _bare_main_coordinator()
    sock = _fake_socket(monkeypatch)
    start = time.monotonic()
    coordinator._send_udp_request(b"req")
    assert time.monotonic() - start < 0.05
    assert len(sock._sends) == 1


def test_gap_enforced_between_sequential_sends(monkeypatch):
    """A request right after a reply waits out the quiet period."""
    coordinator = _bare_main_coordinator()
    sock = _fake_socket(monkeypatch)
    coordinator._send_udp_request(b"req1")
    start = time.monotonic()
    coordinator._send_udp_request(b"req2")
    elapsed = time.monotonic() - start
    assert elapsed >= UDP_INTER_EXCHANGE_GAP - 0.01
    assert sock._sends[1] - sock._sends[0] >= UDP_INTER_EXCHANGE_GAP - 0.01


def test_live_coordinator_shares_gap_state(monkeypatch):
    """The live coordinator paces against the main coordinator's last reply."""
    coordinator = _bare_main_coordinator()
    live = object.__new__(BenyWifiLiveCoordinator)
    live.ip_address = "127.0.0.1"
    live.port = 3333
    live._main = coordinator
    sock = _fake_socket(monkeypatch)
    coordinator._send_udp_request(b"req1")
    start = time.monotonic()
    live._send_live_udp(b"req2")
    elapsed = time.monotonic() - start
    assert elapsed >= UDP_INTER_EXCHANGE_GAP - 0.01
    assert sock._sends[1] - sock._sends[0] >= UDP_INTER_EXCHANGE_GAP - 0.01


def test_no_delay_when_gap_already_elapsed(monkeypatch):
    """A send long after the last reply is not delayed."""
    coordinator = _bare_main_coordinator()
    sock = _fake_socket(monkeypatch)
    coordinator._send_udp_request(b"req1")
    time.sleep(UDP_INTER_EXCHANGE_GAP + 0.05)
    start = time.monotonic()
    coordinator._send_udp_request(b"req2")
    assert time.monotonic() - start < 0.05
