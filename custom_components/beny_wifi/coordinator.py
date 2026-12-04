"""Coordinator."""
import asyncio
from datetime import timedelta
import logging
import socket
import time
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util.dt import utcnow

from .communication import SERVER_MESSAGE, build_message, read_message
from .const import (
    CHARGER_COMMAND,
    CHARGER_STATE,
    CLIENT_MESSAGE,
    CONF_ANTI_OVERLOAD,
    CONF_ANTI_OVERLOAD_VALUE,
    CONF_PIN,
    DEFAULT_ANTI_OVERLOAD,
    DEFAULT_ANTI_OVERLOAD_VALUE,
    DLB,
    DLB_MODE,
    DOMAIN,
    REQUEST_TYPE,
    SECTION_DEVICE,
    SECTION_DLB,
    get_config_parameter,
    get_entity_state_by_key,
)
from .conversions import convert_schedule, convert_timer, get_hex

_LOGGER = logging.getLogger(__name__)


def normalize_timer_fields(data: dict[str, Any]) -> dict[str, Any]:
    """Normalize timer fields for charger firmware variants without a timer_state byte.

    Some 3-phase/variant firmware replies omit timer_state entirely while still sending
    a valid status payload. Home Assistant should treat that as an unset timer rather
    than crashing the entire setup with a KeyError.
    """
    data["timer_state"] = data.get("timer_state", "UNSET")
    data["timer_start_h"] = data.get("timer_start_h", 0)
    data["timer_start_min"] = data.get("timer_start_min", 0)
    data["timer_end_h"] = data.get("timer_end_h", 0)
    data["timer_end_min"] = data.get("timer_end_min", 0)
    return data

# Default night mode window used when enabling night mode without prior state
DEFAULT_NIGHT_START = 22  # 10pm
DEFAULT_NIGHT_END = 6     # 6am

# Target window (seconds) before a DLB field is considered stale.
# The actual poll-count threshold is computed from this and the configured
# scan interval so behaviour is consistent regardless of polling rate.
_STALE_WINDOW_SECONDS = 180  # ~3 minutes

# Fast-poll interval for live data (power, current, DLB power)
LIVE_POLL_INTERVAL = 5  # seconds

# Number of consecutive failed live polls before a field's cached value is
# evicted and the sensor falls back to unavailable.
# 3 polls = 15 seconds of tolerance for transient UDP failures.
_LIVE_CACHE_MISS_THRESHOLD = 3

# Valid hybrid current range.
# Byte12 of SET_DLB_CONFIG encodes the hybrid current directly.
# Values 0x00 (PURE_PV), 0x63/99 (FULL_SPEED), and 0xFF (DLB_BOX) are
# sentinel values used by the charger for non-hybrid modes.
# Therefore 99 (0x63) must be excluded from the hybrid range even though
# the Z-Box app labels its slider as 1–99: sending 99 would engage FULL_SPEED.
# The practical safe range is 1–98.
HYBRID_CURRENT_MIN = 1
HYBRID_CURRENT_MAX = 98

# The charger does not answer a request that arrives within a few milliseconds
# of its previous reply (observed on BCP-AT2N-L fw 1.31), which cost one full
# 8 s timeout on almost every poll cycle. A quiet period after each received
# reply before the next request is sent keeps first-attempt timeouts at zero.
UDP_INTER_EXCHANGE_GAP = 0.3  # seconds


class BenyWifiUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Beny Wifi update coordinator.

    Handles slow-changing data: charger state, energy totals, temperature,
    timer/schedule settings, fault status, and DLB config.
    Fast-changing live data (power, current, DLB power) is handled by
    BenyWifiLiveCoordinator which polls at LIVE_POLL_INTERVAL seconds.

    Owns a shared asyncio.Lock (_udp_lock) that both this coordinator and
    BenyWifiLiveCoordinator must hold before sending any UDP request.  This
    ensures the two coordinators never talk to the charger simultaneously,
    which previously caused one request to receive the other's response
    (wrong checksum → UpdateFailed → brief "unavailable" state).
    """

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry,
        ip_address,
        port,
        scan_interval,
    ) -> None:
        """Initialize Beny Wifi update coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=scan_interval),
        )

        self.config_entry = config_entry
        self.ip_address = ip_address
        self.port = port
        self.hass = hass
        self._dlb_config_loaded = False  # set True after first successful read from charger

        # Shared mutex: only one UDP conversation may be in flight at a time.
        # BenyWifiLiveCoordinator receives a reference to this lock in __init__.
        self._udp_lock: asyncio.Lock = asyncio.Lock()

        # Monotonic timestamp of the charger's last UDP reply (0 = none yet).
        # Used to enforce UDP_INTER_EXCHANGE_GAP before the next request.
        self._last_udp_reply = 0.0

        # Derive the stale threshold from the live poll interval so that
        # DLB fields always go unavailable after ~3 minutes of missing data.
        # Minimum of 3 polls is kept so a single transient failure never triggers it.
        self.STALE_THRESHOLD = max(3, round(_STALE_WINDOW_SECONDS / LIVE_POLL_INTERVAL))
        _LOGGER.debug(
            f"STALE_THRESHOLD set to {self.STALE_THRESHOLD} polls "  # noqa: G004
            f"({LIVE_POLL_INTERVAL}s live interval → ~{self.STALE_THRESHOLD * LIVE_POLL_INTERVAL}s stale window)"
        )

        # Resolve Anti Overload initial values from config entry data.
        # CONF_ANTI_OVERLOAD is a bool (enabled/disabled); translate to the
        # byte value the charger expects: 0x00 = off, 1-99 = on with that threshold.
        cfg_ao_enabled = get_config_parameter(
            config_entry, SECTION_DLB, CONF_ANTI_OVERLOAD, DEFAULT_ANTI_OVERLOAD
        )
        cfg_ao_value = get_config_parameter(
            config_entry, SECTION_DLB, CONF_ANTI_OVERLOAD_VALUE, DEFAULT_ANTI_OVERLOAD_VALUE
        )
        # Convert bool → byte: True uses the configured threshold, False sends 0x00
        _ao_byte = int(cfg_ao_value) if cfg_ao_enabled else 0x00

        # Local cache of DLB config state — populated on first SET and preserved
        # across updates so we never accidentally reset a field we didn't intend to change.
        # Priority: persisted options (survive HA restart) → config entry data → hardcoded defaults.
        persisted = config_entry.options.get("dlb_config", {})
        self._dlb_config: dict = {
            "dlb_enabled":    persisted.get("dlb_enabled",    0x01),   # default: enabled
            "extreme":        persisted.get("extreme",        0x00),
            "dlb_mode":       persisted.get("dlb_mode",       0xff),   # default: DLB Box
            "night":          persisted.get("night",          0x00),
            "night_start":    persisted.get("night_start",    DEFAULT_NIGHT_START),
            "night_end":      persisted.get("night_end",      DEFAULT_NIGHT_END),
            "hybrid_current": persisted.get("hybrid_current", 16),
            # Anti Overload: prefer persisted options, then fall back to config entry data.
            "anti_overload":  persisted.get("anti_overload",  _ao_byte),
            "anti_overload_value": persisted.get("anti_overload_value", int(cfg_ao_value)),
        }
        if persisted:
            _LOGGER.debug(f"DLB config restored from config_entry.options: {self._dlb_config}")  # noqa: G004

        # Charger access control mirrors the Z-Box app's RFID / app-control / plug-and-play logic.
        # The app treats plug-and-play as the negated state of both RFID and app control,
        # so we keep the underlying booleans and derive the plug-and-play state from them.
        persisted_charge_control = config_entry.options.get("charge_control", {})
        self._charge_control: dict[str, bool] = {
            "rfid_control": persisted_charge_control.get("rfid_control", False),
            "app_control": persisted_charge_control.get("app_control", False),
        }

        # Tracks consecutive polls where a DLB field returned None (sentinel/missing).
        # Incremented by BenyWifiLiveCoordinator; read by BenyWifiPowerSensor.available.
        # Once a field hits STALE_THRESHOLD, is_field_stale() returns True so
        # sensors can mark themselves unavailable instead of showing stale data.
        self._stale_counts: dict[str, int] = {}

    @staticmethod
    def _is_valid_hour(value: int) -> bool:
        """Return True if value is a valid hour (0-23)."""
        return isinstance(value, int) and 0 <= value <= 23

    @staticmethod
    def _is_valid_minute(value: int) -> bool:
        """Return True if value is a valid minute (0-59)."""
        return isinstance(value, int) and 0 <= value <= 59

    def is_field_stale(self, field: str) -> bool:
        """Return True if the field has been missing for STALE_THRESHOLD consecutive polls."""
        return self._stale_counts.get(field, 0) >= self.STALE_THRESHOLD

    def _update_stale_count(self, field: str, value) -> None:
        """Increment stale counter when value is None, reset it when a valid value arrives."""
        if value is None:
            self._stale_counts[field] = self._stale_counts.get(field, 0) + 1
            if self._stale_counts[field] == self.STALE_THRESHOLD:
                _LOGGER.warning(
                    f"Field '{field}' has been unavailable for {self.STALE_THRESHOLD} "
                    f"consecutive polls — marking as stale"
                )
        else:
            if self._stale_counts.get(field, 0) >= self.STALE_THRESHOLD:
                _LOGGER.info(f"Field '{field}' has recovered and is available again")  # noqa: G004
            self._stale_counts[field] = 0

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch data asynchronously."""
        # Acquire the shared lock so that live coordinator polls are held off
        # while the (slower) main poll occupies the UDP socket.
        async with self._udp_lock:
            return await self._fetch_data()

    async def async_read_dlb_config(self) -> bool:
        """Attempt to read current DLB config from charger to populate _dlb_config cache.

        The charger does not support a dedicated config-read command — it responds to
        GET_DLB_CONFIG with a denial packet (message_id=8). This method therefore always
        returns True (marking the attempt as done) so the coordinator stops retrying.

        Config is populated via two other mechanisms instead:
          - Persisted values from config_entry.options (restored in __init__)
          - ACK parsing after every async_set_dlb_config call

        Returns:
            bool: Always True — signals caller not to retry.
        """
        persisted = self.config_entry.options.get("dlb_config", {})
        if persisted:
            _LOGGER.info(
                f"DLB config loaded from persisted options: "
                f"extreme={self._dlb_config['extreme']:#04x} "
                f"dlb_mode={self._dlb_config['dlb_mode']:#04x} "
                f"night={self._dlb_config['night']:#04x} "
                f"night_start={self._dlb_config['night_start']} "
                f"night_end={self._dlb_config['night_end']}"
            )
        else:
            _LOGGER.info(
                "No persisted DLB config found — using defaults. "
                "Values will be saved automatically after the first DLB setting change."
            )
        return True

    async def _async_persist_dlb_config(self) -> None:
        """Persist _dlb_config to config_entry.options so it survives HA restarts."""
        options = dict(self.config_entry.options)
        options["dlb_config"] = dict(self._dlb_config)
        self.hass.config_entries.async_update_entry(self.config_entry, options=options)
        _LOGGER.debug(f"DLB config persisted to config_entry.options: {self._dlb_config}")  # noqa: G004

    async def _async_persist_charge_control(self) -> None:
        """Persist charger access-control state so it survives HA restarts."""
        options = dict(self.config_entry.options)
        options["charge_control"] = dict(self._charge_control)
        self.hass.config_entries.async_update_entry(self.config_entry, options=options)
        _LOGGER.debug(f"Charge control persisted to config_entry.options: {self._charge_control}")  # noqa: G004

    def _apply_charge_control_state(self, *, rfid: int | None = None, app_control: int | None = None) -> None:
        """Update the cached access-control state from charger bytes.

        The Z-Box app uses a mutually exclusive pattern: RFID and app-control are
        each 0/1 booleans, while plug-and-play is the derived state when both are 0.
        """
        if rfid is not None:
            self._charge_control["rfid_control"] = bool(rfid == 1)
        if app_control is not None:
            self._charge_control["app_control"] = bool(app_control == 1)

    async def _async_refresh_charge_control_state(self) -> None:
        """Read the charger's current access-control state and sync the cache."""
        request = build_message(
            CLIENT_MESSAGE.REQUEST_DATA,
            {
                "pin": get_config_parameter(self.config_entry, SECTION_DEVICE, CONF_PIN),
                "request_type": get_hex(REQUEST_TYPE.SETTINGS.value),
            },
        ).encode("ascii")

        loop = asyncio.get_running_loop()
        try:
            response_raw = await loop.run_in_executor(None, self._send_udp_request, request)
            response = response_raw.decode("ascii", errors="replace")
            if len(response) < 16 or not response.startswith("55aa"):
                return

            rfid = int(response[12:14], 16)
            app_control = int(response[14:16], 16)
            self._apply_charge_control_state(rfid=rfid, app_control=app_control)
            await self._async_persist_charge_control()
            _LOGGER.debug(
                "Charging access refreshed from charger: rfid=%s app_control=%s plug_and_play=%s",
                self._charge_control["rfid_control"],
                self._charge_control["app_control"],
                not (self._charge_control["rfid_control"] or self._charge_control["app_control"]),
            )
        except (ValueError, TypeError, OSError, UpdateFailed) as err:
            _LOGGER.debug(f"Could not refresh charging access mode from charger: {err}")  # noqa: G004

    async def _fetch_data(self):
        """Send UDP request and fetch data asynchronously.

        Fetches: charger state, energy, temperature, timer, faults, DLB config.
        Does NOT fetch power, current, or DLB power — those are handled by
        BenyWifiLiveCoordinator at LIVE_POLL_INTERVAL seconds.

        Caller is expected to hold _udp_lock before calling this method.
        """

        # On the first successful fetch, attempt to read DLB config directly from
        # the charger so entities reflect actual state rather than defaults/persisted cache.
        if get_config_parameter(self.config_entry, SECTION_DLB, DLB, False) and not self._dlb_config_loaded:
            self._dlb_config_loaded = await self.async_read_dlb_config()

        try:
            # Build the request message
            request = build_message(
                CLIENT_MESSAGE.REQUEST_DATA,
                {"pin": get_config_parameter(self.config_entry, SECTION_DEVICE, CONF_PIN), "request_type": get_hex(REQUEST_TYPE.VALUES.value)}
            ).encode('ascii')

            # Send UDP request asynchronously
            loop = asyncio.get_running_loop()
            start_time = time.monotonic()
            response_raw = await loop.run_in_executor(None, self._send_udp_request, request)
            latency = time.monotonic() - start_time

            # Decode and parse the response
            response_str = response_raw.decode('ascii')

            # Authentication failed
            if "55aa100008" in response_str:
                raise Exception("Authentication failed, check PIN")

            data = read_message(response_str)

            if data is None:
                raise UpdateFailed("Error fetching data: checksum not valid")

            data["udp_latency"] = round(latency * 1000, 2)

            if data['message_type'] == "SERVER_MESSAGE.ACCESS_DENIED":
                raise UpdateFailed("Device denied request. Please reconfigure integration if your pin has changed")

            if "state" not in data:
                # The charger answered with a packet this integration cannot map to
                # a values structure (unknown message type). Log the raw packet so
                # it can be reported and reverse-engineered.
                _LOGGER.warning(
                    "Charger sent an unrecognized data packet (message_type=%s): %s",
                    data.get("message_type"),
                    response_str,
                )
                raise UpdateFailed("Error fetching data: charger sent an unrecognized data packet")

            data = normalize_timer_fields(data)

            # Validate timer values to prevent ValueError from firmware quirks
            # (e.g. Z-Box app setting unusual byte values on certain firmware versions)
            if not self._is_valid_hour(data.get('timer_start_h', 0)):
                _LOGGER.warning(
                    f"Invalid timer_start_h value: {data.get('timer_start_h')} — treating as 0"
                )
                data['timer_start_h'] = 0
            if not self._is_valid_minute(data.get('timer_start_min', 0)):
                _LOGGER.warning(
                    f"Invalid timer_start_min value: {data.get('timer_start_min')} — treating as 0"
                )
                data['timer_start_min'] = 0
            if not self._is_valid_hour(data.get('timer_end_h', 0)):
                _LOGGER.warning(
                    f"Invalid timer_end_h value: {data.get('timer_end_h')} — treating as 0"
                )
                data['timer_end_h'] = 0
            if not self._is_valid_minute(data.get('timer_end_min', 0)):
                _LOGGER.warning(
                    f"Invalid timer_end_min value: {data.get('timer_end_min')} — treating as 0"
                )
                data['timer_end_min'] = 0

            # Set unset state to both start and end time if timer is not set at all
            if data['timer_state'] == 'UNSET':
                start = "not_set"
                end = "not_set"
            # if timer has START_TIME or START_END_TIME value
            elif data['timer_state'] != 'END_TIME':
                # Convert timer values to timestamps
                now = utcnow()
                start = now.replace(
                    hour=data['timer_start_h'], minute=data['timer_start_min'], second=0, microsecond=0
                )

                # If start is before current time, move it to the next day
                if start < now:
                    start += timedelta(days=1)

                if data['timer_state'] == 'START_END_TIME':
                    end = now.replace(
                        hour=data['timer_end_h'], minute=data['timer_end_min'], second=0, microsecond=0
                    )

                    # If end is before current time, move it to the next day
                    if end < now:
                        end += timedelta(days=1)

                    # If end is also before start, move end to the next day of start
                    if end <= start:
                        end += timedelta(days=1)
                else:
                    # timer end is not set
                    end = "not_set"
            else:
                start = "not_set"

                # Convert timer value to timestamp
                now = utcnow()
                end = now.replace(
                    hour=data['timer_end_h'], minute=data['timer_end_min'], second=0, microsecond=0
                )

            data['timer_start'] = start
            data['timer_end'] = end

            data['charger_state'] = data['state'].lower()

            data['total_kwh'] = float(data['total_kwh'])
            data['temperature'] = int(data['temperature'] - 100)

            # NOTE: power and current values are intentionally NOT processed here.
            # They are fetched at LIVE_POLL_INTERVAL by BenyWifiLiveCoordinator.

            # Fetch detailed fault status
            try:
                request_status = build_message(
                    CLIENT_MESSAGE.REQUEST_DATA,
                    {"pin": get_config_parameter(self.config_entry, SECTION_DEVICE, CONF_PIN), "request_type": get_hex(REQUEST_TYPE.STATUS.value)}
                ).encode('ascii')
                response_status_raw = await loop.run_in_executor(None, self._send_udp_request, request_status)
                data_status = read_message(response_status_raw.decode('ascii'))

                fault_mapping = {
                    "over_voltage": "over_voltage",
                    "under_voltage": "under_voltage",
                    "overload": "overload",
                    "high_temperature": "high_temperature",
                    "poor_grounding": "poor_grounding",
                    "leakage": "leakage",
                    "cp_signal": "cp_signal",
                    "emergency_stop": "emergency_stop",
                    "cc_signal": "cc_signal",
                    "dlb_wiring": "dlb_wiring",
                    "dlb_offline": "dlb_offline",
                    "motor_lock": "motor_lock",
                    "sticking": "sticking",
                    "contactor": "contactor",
                }

                # Initialize all faults to False
                for slug in fault_mapping.values():
                    data[f"{slug}_fault"] = False

                if data_status:
                    active_faults = []
                    for fault_key, label in fault_mapping.items():
                        is_active = data_status.get(fault_key) == 1
                        data[f"{label}_fault"] = is_active
                        if is_active:
                            active_faults.append(label)

                    data["fault_code"] = active_faults[0] if active_faults else "none"
                else:
                    # Fallback: use the summary fault code from the main values packet
                    summary_code = data.get("fault_code_numeric", 0)
                    labels = list(fault_mapping.keys())
                    if 0 < summary_code <= len(labels):
                        slug = labels[summary_code - 1]
                        data["fault_code"] = slug
                        data[f"{slug}_fault"] = True
                    else:
                        data["fault_code"] = "none"
            except Exception as status_err:
                _LOGGER.debug(f"Failed to fetch detailed fault status: {status_err}")
                data["fault_code"] = "Unknown"

            # Expose current DLB config state so entities can read it
            data['dlb_config'] = dict(self._dlb_config)

            # Keep the charging-access cache synced to the firmware state instead of
            # defaulting to plug-and-play on startup or after a restart.
            await self._async_refresh_charge_control_state()
            data["rfid_control"] = self._charge_control["rfid_control"]
            data["app_control"] = self._charge_control["app_control"]
            data["plug_and_play"] = not (self._charge_control["rfid_control"] or self._charge_control["app_control"])

            return data

        except Exception as err:
            _LOGGER.error(f"Failed to fetch data: {err}")
            raise UpdateFailed(f"Error fetching data: {err}")

    def _respect_inter_exchange_gap(self) -> None:
        """Block until the quiet period since the charger's last reply has passed.

        Called from the executor thread while _udp_lock is held, so a plain
        time.sleep cannot overlap with another exchange.
        """
        elapsed = time.monotonic() - self._last_udp_reply
        if self._last_udp_reply and elapsed < UDP_INTER_EXCHANGE_GAP:
            time.sleep(UDP_INTER_EXCHANGE_GAP - elapsed)

    def _note_udp_reply(self) -> None:
        """Record the time of a received reply so the next send can be paced."""
        self._last_udp_reply = time.monotonic()

    def _send_udp_request(self, request, retries=2, timeout=8):
        """Send UDP request synchronously in a separate thread, with retries."""
        self._respect_inter_exchange_gap()
        for attempt in range(retries):
            sock = None
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.settimeout(timeout)
                sock.sendto(request, (self.ip_address, self.port))

                response, addr = sock.recvfrom(1024)
                self._note_udp_reply()
                return response
            except TimeoutError:
                _LOGGER.warning(
                    f"UDP request timed out (attempt {attempt + 1}/{retries}). Retrying..."
                )
                if attempt == retries - 1:
                    _LOGGER.error(f"UDP request failed after {retries} attempts due to timeout.")
                    raise UpdateFailed(f"Error sending UDP request: timed out after {retries} attempts")
            except Exception as err:
                _LOGGER.error(f"UDP request failed: {err}")
                raise UpdateFailed(f"Error sending UDP request: {err}")
            finally:
                if sock:
                    sock.close()
        raise UpdateFailed("Unknown error after retries in _send_udp_request")

    async def async_toggle_charging(self, device_name: str, command: str):
        """Start or stop charging service."""

        # Do not block command sends when the state entity is missing or temporarily
        # unavailable. Older config entries and brief coordinator outages can leave
        # the state sensor absent even though the charger is still reachable.
        state_sensor_value = get_entity_state_by_key(self.hass, self.config_entry, "charger_state", "sensor")
        current_state = state_sensor_value.state.lower() if state_sensor_value else None

        if current_state == CHARGER_STATE.UNPLUGGED.name.lower():
            _LOGGER.info("%s: skipping %s charging command because charger is unplugged", device_name, command)
            return

        if command == "start":
            request = build_message(
                CLIENT_MESSAGE.SEND_CHARGER_COMMAND,
                {"pin": get_config_parameter(self.config_entry, SECTION_DEVICE, CONF_PIN), "charger_command": get_hex(CHARGER_COMMAND.START.value)}
            ).encode('ascii')
        elif command == "stop":
            request = build_message(
                CLIENT_MESSAGE.SEND_CHARGER_COMMAND,
                {"pin": get_config_parameter(self.config_entry, SECTION_DEVICE, CONF_PIN), "charger_command": get_hex(CHARGER_COMMAND.STOP.value)}
            ).encode('ascii')
        else:
            _LOGGER.error(f"Unknown command: {command}")
            return

        loop = asyncio.get_running_loop()
        async with self._udp_lock:
            await loop.run_in_executor(None, self._send_udp_request, request)
        _LOGGER.info(f"{device_name}: {command} charging command sent")

    async def async_set_charging_mode(
        self,
        device_name: str,
        *,
        rfid_control: bool | None = None,
        app_control: bool | None = None,
        plug_and_play: bool | None = None,
    ) -> None:
        """Set the Z-Box app's RFID/app-control/plug-and-play access flags.

        The app treats plug-and-play as the inverse of both toggles: it is enabled only when
        both RFID and app control are disabled. Hence we store the underlying booleans and
        derive plug-and-play from them instead of sending an independent flag.
        """
        cfg = self._charge_control

        if rfid_control is not None:
            cfg["rfid_control"] = bool(rfid_control)
            if cfg["rfid_control"]:
                cfg["app_control"] = False
        if app_control is not None:
            cfg["app_control"] = bool(app_control)
            if cfg["app_control"]:
                cfg["rfid_control"] = False
        if plug_and_play is not None:
            enabled = bool(plug_and_play)
            cfg["rfid_control"] = False if enabled else cfg["rfid_control"]
            cfg["app_control"] = False if enabled else cfg["app_control"]
            if not enabled and rfid_control is None and app_control is None:
                cfg["rfid_control"] = False
                cfg["app_control"] = False

        request = build_message(
            CLIENT_MESSAGE.SET_CHARGING_CONTROL,
            {
                "pin": get_config_parameter(self.config_entry, SECTION_DEVICE, CONF_PIN),
                "rfid": format(int(cfg["rfid_control"]), "02x"),
                "app_control": format(int(cfg["app_control"]), "02x"),
            },
        ).encode("ascii")

        loop = asyncio.get_running_loop()
        async with self._udp_lock:
            await loop.run_in_executor(None, self._send_udp_request, request)

        await self._async_persist_charge_control()
        _LOGGER.info(
            "%s: charging access set — rfid=%s app_control=%s plug_and_play=%s",
            device_name,
            cfg["rfid_control"],
            cfg["app_control"],
            not (cfg["rfid_control"] or cfg["app_control"]),
        )

    async def async_set_max_monthly_consumption(self, device_name: str, maximum_consumption: int):
        """Set maximum consumption."""

        request = build_message(CLIENT_MESSAGE.SET_MAX_MONTHLY_CONSUMPTION, {"pin": get_config_parameter(self.config_entry, SECTION_DEVICE, CONF_PIN), "maximum_consumption": get_hex(maximum_consumption, 4)}).encode('ascii')
        loop = asyncio.get_running_loop()
        async with self._udp_lock:
            await loop.run_in_executor(None, self._send_udp_request, request)

        _LOGGER.info(f"{device_name}: maximum consumption set")

    async def async_set_max_session_consumption(self, device_name: str, maximum_consumption: int):
        """Set maximum consumption."""

        request = build_message(CLIENT_MESSAGE.SET_MAX_SESSION_CONSUMPTION, {"pin": get_config_parameter(self.config_entry, SECTION_DEVICE, CONF_PIN), "maximum_consumption": get_hex(maximum_consumption)}).encode('ascii')
        loop = asyncio.get_running_loop()
        async with self._udp_lock:
            await loop.run_in_executor(None, self._send_udp_request, request)

        _LOGGER.info(f"{device_name}: maximum consumption set")

    async def async_set_timer(self, device_name: str, start_time: str, end_time: str):
        """Set charging timer."""

        # check if charger is not unplugged
        state_sensor_value = get_entity_state_by_key(self.hass, self.config_entry, "charger_state", "sensor")

        if state_sensor_value and state_sensor_value.state != CHARGER_STATE.UNPLUGGED.name.lower():
            timer_data = convert_timer(start_time, end_time)
            timer_data['pin'] = get_config_parameter(self.config_entry, SECTION_DEVICE, CONF_PIN)
            request = build_message(CLIENT_MESSAGE.SET_TIMER, timer_data).encode('ascii')
            loop = asyncio.get_running_loop()
            async with self._udp_lock:
                await loop.run_in_executor(None, self._send_udp_request, request)

            _LOGGER.info(f"{device_name}: charging timer set")

    async def async_set_schedule(self, device_name: str, weekdays: list[bool], start_time: str, end_time: str):
        """Set charging timer."""
        schedule_data = convert_schedule(reversed(weekdays), start_time, end_time)
        schedule_data['pin'] = get_config_parameter(self.config_entry, SECTION_DEVICE, CONF_PIN)
        request = build_message(CLIENT_MESSAGE.SET_SCHEDULE, schedule_data).encode('ascii')
        loop = asyncio.get_running_loop()
        async with self._udp_lock:
            await loop.run_in_executor(None, self._send_udp_request, request)

        _LOGGER.info(f"{device_name}: charging schedule set")

    async def async_reset_timer(self, device_name: str):
        """Reset charging timer."""

        # check if charger is not unplugged
        state_sensor_value = get_entity_state_by_key(self.hass, self.config_entry, "charger_state", "sensor")

        if state_sensor_value and state_sensor_value.state != CHARGER_STATE.UNPLUGGED.name.lower():
            request = build_message(CLIENT_MESSAGE.RESET_TIMER, {"pin": get_config_parameter(self.config_entry, SECTION_DEVICE, CONF_PIN)}).encode('ascii')
            loop = asyncio.get_running_loop()
            async with self._udp_lock:
                await loop.run_in_executor(None, self._send_udp_request, request)

            _LOGGER.info(f"{device_name}: charging timer reset")

    async def async_request_weekly_schedule(self, device_name: str):
        """Get set weekly schedule from charger."""

        request = build_message(CLIENT_MESSAGE.REQUEST_SETTINGS, {"pin": get_config_parameter(self.config_entry, SECTION_DEVICE, CONF_PIN)}).encode('ascii')
        loop = asyncio.get_running_loop()
        async with self._udp_lock:
            response = await loop.run_in_executor(None, self._send_udp_request, request)

        # Decode and parse the response
        response = response.decode('ascii')
        data = read_message(response, SERVER_MESSAGE.SEND_SETTINGS)
        data['start_time'] = f"{data['timer_start_h']}:{data['timer_start_min']}"
        data['end_time'] = f"{data['timer_end_h']}:{data['timer_end_min']}"
        _LOGGER.info(f"{device_name}: requested weekly schedule")
        return {
            "result": {
                "schedule": data["schedule"],
                "weekdays": data["weekdays"],
                "start_time": data["start_time"],
                "end_time": data["end_time"]
            }
        }

    async def async_set_max_current(self, device_name: str, max_current: int):
        """Set maximum charging current (6A-32A) on the charger."""
        if not (6 <= max_current <= 32):
            raise ValueError("Maximum current must be between 6 and 32 amps")

        request = build_message(
            CLIENT_MESSAGE.SET_MAX_CURRENT,
            {
                "pin": get_config_parameter(self.config_entry, SECTION_DEVICE, CONF_PIN),
                "max_current": format(max_current, "02x"),
            },
        ).encode("ascii")

        loop = asyncio.get_running_loop()
        async with self._udp_lock:
            await loop.run_in_executor(None, self._send_udp_request, request)

        _LOGGER.info(f"{device_name}: max current set to {max_current}A")

    async def async_set_dlb_config(
        self,
        device_name: str,
        *,
        dlb_enabled: bool | None = None,
        dlb_mode: DLB_MODE | None = None,
        hybrid_current: int | None = None,
        extreme_mode: bool | None = None,
        night_mode: bool | None = None,
        night_start: int | None = None,
        night_end: int | None = None,
        anti_overload: bool | None = None,
        anti_overload_value: int | None = None,
    ) -> None:
        """Send full DLB config to charger.

        Only the supplied keyword arguments are changed — all others are preserved
        from the local cache so we never accidentally reset a field.

        Args:
            device_name:         Human-readable device label for logging.
            dlb_enabled:         True to enable PV Dynamic Load Balance, False to disable.
            dlb_mode:            DLB_MODE enum value. For HYBRID, also supply hybrid_current.
            hybrid_current:      Current limit in amps (1-98) when dlb_mode=HYBRID.
                                 Range is 1-98 (not 1-99) because byte value 99 (0x63) is
                                 the FULL_SPEED sentinel and would be misinterpreted by the charger.
            extreme_mode:        True to enable Extreme Mode, False to disable.
            night_mode:          True to enable Night Mode, False to disable.
            night_start:         Night mode start hour (0-23, 24h).
            night_end:           Night mode end hour (0-23, 24h).
            anti_overload:       True to enable Anti Overload, False to disable (sets byte to 0x00).
            anti_overload_value: Threshold value (1-99) used when Anti Overload is enabled.
        """
        cfg = self._dlb_config

        # Apply any supplied overrides
        if dlb_enabled is not None:
            cfg["dlb_enabled"] = 0x01 if dlb_enabled else 0x00

        if extreme_mode is not None:
            cfg["extreme"] = 0x01 if extreme_mode else 0x00

        if night_mode is not None:
            cfg["night"] = 0x01 if night_mode else 0x00

        if night_start is not None:
            if not (0 <= night_start <= 23):
                raise ValueError("night_start must be 0-23")
            cfg["night_start"] = night_start

        if night_end is not None:
            if not (0 <= night_end <= 23):
                raise ValueError("night_end must be 0-23")
            cfg["night_end"] = night_end

        if dlb_mode is not None:
            if dlb_mode == DLB_MODE.HYBRID:
                # For hybrid, byte12 carries the actual current limit.
                # Valid range is HYBRID_CURRENT_MIN–HYBRID_CURRENT_MAX (1–98).
                # 99 (0x63) is excluded because it is the FULL_SPEED sentinel value.
                current = hybrid_current if hybrid_current is not None else cfg["hybrid_current"]
                if not (HYBRID_CURRENT_MIN <= current <= HYBRID_CURRENT_MAX):
                    raise ValueError(
                        f"hybrid_current must be between {HYBRID_CURRENT_MIN} and {HYBRID_CURRENT_MAX} amps "
                        f"(99 is reserved as the FULL_SPEED sentinel)"
                    )
                cfg["hybrid_current"] = current
                cfg["dlb_mode"] = current  # byte12 = amps value directly
            else:
                cfg["dlb_mode"] = dlb_mode.value

        # Anti Overload: 0x00 = off, 1-99 = on with that threshold value.
        # Updating the value alone (without toggling) stores it ready for next enable.
        # Toggling on uses the stored value; toggling off sends 0x00.
        if anti_overload_value is not None:
            if not (1 <= anti_overload_value <= 99):
                raise ValueError("anti_overload_value must be between 1 and 99")
            cfg["anti_overload_value"] = anti_overload_value
            # If currently enabled, also update the live byte immediately
            if cfg["anti_overload"] != 0x00:
                cfg["anti_overload"] = anti_overload_value

        if anti_overload is not None:
            if anti_overload:
                # Enable: use the stored threshold value (default 63)
                cfg["anti_overload"] = cfg.get("anti_overload_value", 0x3f)
            else:
                cfg["anti_overload"] = 0x00

        # Determine byte12 to send
        dlb_mode_byte = cfg["dlb_mode"]
        # If dlb_mode is stored as an int (hybrid current), use it directly
        # If it's a DLB_MODE enum value use its .value (shouldn't happen but guard anyway)
        if isinstance(dlb_mode_byte, DLB_MODE):
            dlb_mode_byte = dlb_mode_byte.value

        request = build_message(
            CLIENT_MESSAGE.SET_DLB_CONFIG,
            {
                "pin":          get_config_parameter(self.config_entry, SECTION_DEVICE, CONF_PIN),
                "dlb_enabled":  format(cfg["dlb_enabled"],    "02x"),
                "extreme":      format(cfg["extreme"],        "02x"),
                "dlb_mode":     format(dlb_mode_byte,         "02x"),
                "night":        format(cfg["night"],           "02x"),
                "night_start":  format(cfg["night_start"],     "02x"),
                "night_end":    format(cfg["night_end"],       "02x"),
                "anti_overload": format(cfg["anti_overload"],  "02x"),
            },
        ).encode("ascii")

        loop = asyncio.get_running_loop()
        async with self._udp_lock:
            response = await loop.run_in_executor(None, self._send_udp_request, request)

        # Parse the ACK — the charger echoes back the full config it applied.
        # This confirms what was stored and keeps _dlb_config in sync,
        # including the anti_overload byte which the user may have set via the Z-Box app.
        try:
            ack = read_message(response.decode("ascii"))
            # read_message overwrites message_type with the int type byte from
            # the fixed header (0x6b = 107), so compare against that value.
            if ack and ack.get("message_type") in (
                str(SERVER_MESSAGE.SEND_DLB_CONFIG),
                0x6B,
            ):
                if "dlb_enabled" in ack:
                    cfg["dlb_enabled"] = ack["dlb_enabled"]
                if "anti_overload" in ack:
                    cfg["anti_overload"] = ack["anti_overload"]
                    # If non-zero, also update the stored threshold so re-enable restores it
                    if ack["anti_overload"] != 0x00:
                        cfg["anti_overload_value"] = ack["anti_overload"]
                _LOGGER.debug(f"SET_DLB_CONFIG ACK confirmed by charger: {ack}")  # noqa: G004
        except Exception as ack_err:
            _LOGGER.debug(f"Could not parse SET_DLB_CONFIG ACK (non-fatal): {ack_err}")  # noqa: G004

        await self._async_persist_dlb_config()

        _LOGGER.info(
            f"{device_name}: DLB config set — "
            f"dlb_enabled={cfg['dlb_enabled']:#04x} "
            f"extreme={cfg['extreme']:#04x} dlb_mode={dlb_mode_byte:#04x} "
            f"night={cfg['night']:#04x} "
            f"night_start={cfg['night_start']} night_end={cfg['night_end']}"
        )


class BenyWifiLiveCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Fast-polling coordinator for live sensor data.

    Polls at LIVE_POLL_INTERVAL (5 seconds) and fetches:
      - Power and current readings (1P: power, current1, voltage1; 3P: all phases)
      - DLB power readings (grid, solar, EV, house) when DLB is enabled

    Shares the main coordinator's stale-count tracking for DLB fields so that
    BenyWifiPowerSensor.available works correctly regardless of which coordinator
    owns the DLB sensors.

    Uses a short UDP timeout (3s, no retries) to ensure each poll finishes well
    within the 5-second interval.  Failures are handled by value caching: the last
    known valid value for each field is retained for up to _LIVE_CACHE_MISS_THRESHOLD
    consecutive failed polls before being evicted.  This prevents brief UDP hiccups
    from causing "unavailable" flashes in the UI.

    Collision avoidance: acquires the main coordinator's _udp_lock before sending
    any UDP request.  If the main coordinator is mid-poll the live poll simply waits
    rather than sending a concurrent request that would confuse the charger.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry,
        ip_address: str,
        port: int,
        main_coordinator: BenyWifiUpdateCoordinator,
    ) -> None:
        """Initialize the live coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_live",
            update_interval=timedelta(seconds=LIVE_POLL_INTERVAL),
        )
        self.config_entry = config_entry
        self.ip_address = ip_address
        self.port = port
        # Reference to the main coordinator — used to share stale-count state,
        # _dlb_config, and the UDP lock.
        self._main = main_coordinator

        # Per-field value cache: stores the last successfully received value.
        # Returned on failed polls so sensors stay populated instead of going unavailable.
        self._cached_data: dict[str, Any] = {}

        # Per-field miss counter: tracks consecutive polls where a field was absent
        # or None in the device response.  Once this hits _LIVE_CACHE_MISS_THRESHOLD
        # the cached value is evicted so the sensor can honestly go unavailable.
        self._miss_counts: dict[str, int] = {}

    def is_field_stale(self, field: str) -> bool:
        """Delegate stale check to main coordinator."""
        return self._main.is_field_stale(field)

    # ------------------------------------------------------------------
    # Internal cache helpers
    # ------------------------------------------------------------------

    def _record_hit(self, field: str, value: Any) -> None:
        """Store a freshly received value and reset its miss counter."""
        self._cached_data[field] = value
        self._miss_counts[field] = 0

    def _record_miss(self, field: str) -> None:
        """Increment miss counter; evict cache entry once threshold is reached."""
        count = self._miss_counts.get(field, 0) + 1
        self._miss_counts[field] = count
        if count >= _LIVE_CACHE_MISS_THRESHOLD:
            if field in self._cached_data:
                _LOGGER.debug(
                    f"Live cache: evicting '{field}' after {count} consecutive misses"  # noqa: G004
                )
                del self._cached_data[field]
        else:
            _LOGGER.debug(
                f"Live cache: '{field}' miss {count}/{_LIVE_CACHE_MISS_THRESHOLD} — "  # noqa: G004
                f"serving cached value"
            )

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch live power, current, and DLB data.

        Always returns a data dict (never raises UpdateFailed directly) so that
        CoordinatorEntity.available stays True as long as cached values exist.
        The live coordinator's last_update_success is set to True whenever we
        have something meaningful to return, even if it came from the cache.
        """
        # Start with an empty result; we'll populate from fresh data + cache below.
        fresh: dict[str, Any] = {}

        pin = get_config_parameter(self.config_entry, SECTION_DEVICE, CONF_PIN)
        loop = asyncio.get_running_loop()

        # Acquire the shared UDP lock.  If the main coordinator is currently mid-poll
        # this will block here (typically < 500 ms) until it finishes — preventing
        # simultaneous UDP traffic that previously triggered "unavailable" flashes.
        async with self._main._udp_lock:

            # --- Main values packet (power + current + voltage) ---
            try:
                request = build_message(
                    CLIENT_MESSAGE.REQUEST_DATA,
                    {"pin": pin, "request_type": get_hex(REQUEST_TYPE.VALUES.value)}
                ).encode('ascii')

                response_raw = await loop.run_in_executor(None, self._send_live_udp, request)
                response_str = response_raw.decode('ascii')
                parsed = read_message(response_str)

                if parsed is not None:
                    # Power (stored in 100W units in the packet → divide by 10 for kW)
                    if "power" in parsed:
                        fresh["power"] = float(parsed["power"]) / 10

                    # Currents — include all phase keys present in the packet
                    for key in ("current1", "current2", "current3", "max_current"):
                        if key in parsed:
                            fresh[key] = parsed[key]

                    # Voltages — also fast-changing on 3P units
                    for key in ("voltage1", "voltage2", "voltage3"):
                        if key in parsed:
                            fresh[key] = parsed[key]
                else:
                    _LOGGER.debug("Live values packet had invalid checksum — skipping this cycle")

            except Exception as err:
                _LOGGER.debug(f"Live values fetch failed (non-fatal): {err}")

            # --- DLB power packet ---
            if get_config_parameter(self.config_entry, SECTION_DLB, DLB, False):
                try:
                    request_dlb = build_message(
                        CLIENT_MESSAGE.REQUEST_DLB,
                        {"pin": pin, "request_type": get_hex(REQUEST_TYPE.DLB.value)}
                    ).encode('ascii')

                    response_dlb = await loop.run_in_executor(None, self._send_live_udp, request_dlb)
                    data_dlb = read_message(response_dlb.decode('ascii'))

                    if data_dlb is None:
                        _LOGGER.debug("Live DLB packet had invalid checksum — skipping DLB data this cycle")
                        for key in ("grid_power", "house_power", "ev_power", "solar_power"):
                            self._main._update_stale_count(key, None)
                    else:
                        for key in ("grid_power", "house_power", "ev_power", "solar_power"):
                            val = data_dlb.get(key)
                            self._main._update_stale_count(key, val)
                            if val is not None:
                                fresh[key] = val

                except Exception as dlb_err:
                    _LOGGER.debug(
                        f"Live DLB fetch failed (non-fatal): {dlb_err} — DLB sensors will retain cached value"
                    )
                    for key in ("grid_power", "house_power", "ev_power", "solar_power"):
                        self._main._update_stale_count(key, None)

        # ------------------------------------------------------------------
        # Merge fresh data into the per-field cache and build the return dict.
        #
        # All fields tracked by the live coordinator (both values and DLB) go
        # through the same hit/miss accounting so the logic is uniform.
        # ------------------------------------------------------------------
        _all_live_fields = (
            "power",
            "current1", "current2", "current3", "max_current",
            "voltage1", "voltage2", "voltage3",
            "grid_power", "solar_power", "ev_power", "house_power",
        )

        result: dict[str, Any] = {}

        for field in _all_live_fields:
            if field in fresh:
                # Fresh value received — update cache and include in result.
                self._record_hit(field, fresh[field])
                result[field] = fresh[field]
            elif field in self._cached_data:
                # No fresh value this cycle — serve cached value and record miss.
                self._record_miss(field)
                # After eviction _cached_data no longer has the field; check again.
                if field in self._cached_data:
                    result[field] = self._cached_data[field]
            # else: field has no fresh value and no cached value — omit from result.

        return result

    def _send_live_udp(self, request: bytes) -> bytes:
        """Send a UDP request with a tight timeout suited to the 5-second poll cycle.

        No retries — if the charger doesn't respond within 3 seconds the next poll
        is only 2 seconds away anyway, so retrying would cause polls to stack.
        """
        sock = None
        try:
            self._main._respect_inter_exchange_gap()
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(3)
            sock.sendto(request, (self.ip_address, self.port))
            response, _ = sock.recvfrom(1024)
            self._main._note_udp_reply()
            return response
        except TimeoutError:
            raise UpdateFailed("Live UDP request timed out")
        except Exception as err:
            raise UpdateFailed(f"Live UDP request failed: {err}")
        finally:
            if sock:
                sock.close()
