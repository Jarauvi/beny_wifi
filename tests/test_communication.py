"""Tests for message building and parsing."""
import pytest

from custom_components.beny_wifi.communication import build_message, read_message
from custom_components.beny_wifi.const import (
    calculate_checksum,
    CHARGER_COMMAND,
    CHARGER_STATE,
    CLIENT_MESSAGE,
    REQUEST_TYPE,
    SERVER_MESSAGE,
    TIMER_STATE,
)


def _frame(body: str) -> str:
    """Append the checksum to a message body."""
    return body + f"{calculate_checksum(body + '00'):02x}"


# 1-phase values frame including its trailing checksum byte
VALUES_1P = "55cc10001f7000a000e60e6004d296060308001e0a1e0010fa0081"


def test_build_message_set_timer():
    params = {
        "pin": "0cb34",
        "start_h": "08",
        "start_min": "00",
        "end_h": "0a",
        "end_min": "1e",
        "end_timer_set": "11111",
    }
    assert build_message(CLIENT_MESSAGE.SET_TIMER, params) == "55aa10001c0000cb346900016008000111110800000a1e0017153bb6"


def test_build_message_no_end_time():
    # end_timer_set flag "00000" marks the end time as unset even though
    # the SET_TIMER template always carries start/end fields
    params = {
        "pin": "0cb34",
        "start_h": "08",
        "start_min": "00",
        "end_h": "0a",
        "end_min": "1e",
        "end_timer_set": "00000",
    }
    assert build_message(CLIENT_MESSAGE.SET_TIMER, params) == _frame(
        "55aa10001c0000cb346900016008000000000800000a1e0017153b"
    )


def test_build_message_request_data():
    assert build_message(CLIENT_MESSAGE.REQUEST_DATA, {"pin": "0cb34", "request_type": "70"}) == "55aa10000b0000cb347089"


def test_build_message_charger_command():
    assert build_message(CLIENT_MESSAGE.SEND_CHARGER_COMMAND, {"pin": "0cb34", "charger_command": "01"}) == "55aa10000c0000cb34060121"


def test_read_message_handshake():
    frame = _frame("55aa" + "10" + "0011" + "03" + "075BCD15" + "c0a80122" + "0d05" + "00")
    result = read_message(frame)
    assert result["serial"] == 123456789
    assert result["ip"] == "192.168.1.34"
    assert result["port"] == 3333


def test_read_message_invalid_checksum():
    frame = _frame("55aa" + "10" + "0011" + "03" + "075BCD15" + "c0a80122" + "0d05" + "00")
    tampered = frame[:-2] + ("00" if frame[-2:] != "00" else "11")
    assert read_message(tampered) is None


@pytest.mark.parametrize(
    "data",
    [
        "",  # empty
        "55aa",  # too short
        "55aa10000b0000cb34708",  # odd length
        "abcd10000b0000cb347089",  # wrong header
    ],
)
def test_read_message_rejects_malformed_frames(data):
    assert read_message(data) is None


def test_read_message_values_1p():
    # msg id 31, request_type 70 (VALUES), current1=160, voltage1=230, power=3680,
    # total_kwh raw 1234, temperature raw 150, state CHARGING, timer 08:00:30-10:30:00
    frame = "55cc10001f7000a000e60e6004d296060308001e0a1e0010fa0081"
    result = read_message(frame)
    assert result["request_type"] == REQUEST_TYPE.VALUES.name
    assert result["current1"] == 160
    assert result["voltage1"] == 230
    assert result["power"] == 3680
    assert result["total_kwh"] == 123.4
    assert result["temperature"] == 150
    assert result["state"] == CHARGER_STATE.CHARGING.name
    assert result["timer_state"] == TIMER_STATE.START_END_TIME.name
    assert result["timer_start_h"] == 8
    assert result["timer_end_min"] == 30
    assert result["max_current"] == 16
    assert result["maximum_session_consumption"] == 250


def test_read_message_values_3p():
    # msg id 35, request_type 70 (VALUES), currents 10/11/12 (nibbles),
    # voltages 230, power 3680, total_kwh raw 1234, state CHARGING
    frame = "55cc100023700a0b0c00e600e600e60e6004d296060308001e0a1e0010fa00d2"
    result = read_message(frame)
    assert result["current1"] == 10
    assert result["current2"] == 11
    assert result["current3"] == 12
    assert result["voltage1"] == 230
    assert result["voltage2"] == 230
    assert result["voltage3"] == 230
    assert result["state"] == CHARGER_STATE.CHARGING.name
    assert result["max_current"] == 16


def test_read_message_values_3p_firmware_124():
    # Real packet from a BCP-AT1N-L on firmware 1.24: 34-byte 3-phase values
    # frame (msg id 0x22), idle charger on 3 phases.
    frame = "55aa1000227000000000e500e400e5000001246a01000000000000001000000000ef"
    result = read_message(frame)
    assert result["message_id"] == 34
    assert result["request_type"] == REQUEST_TYPE.VALUES.name
    assert result["current1"] == 0
    assert result["current2"] == 0
    assert result["current3"] == 0
    assert result["voltage1"] == 229
    assert result["voltage2"] == 228
    assert result["voltage3"] == 229
    assert result["power"] == 0
    assert result["total_kwh"] == 29.2
    assert result["state"] == CHARGER_STATE.UNPLUGGED.name
    assert result["max_current"] == 16


def test_read_message_dlb_negative_grid():
    frame = _frame("55cc" + "7b" + "0011" + "7b" + "0000" + "0112" + "0000" + "0173" + "ff9d" + "00")
    result = read_message(frame)
    assert result["solar_power"] == 2.74
    assert result["ev_power"] == 0.0
    assert result["house_power"] == 3.71
    assert result["grid_power"] == -0.99


def test_read_message_dlb_3p_sums_phases():
    frame = _frame(
        "55cc" + "7b" + "0021" + "7b" + "0000"
        + "0064" + "00c8" + "012c"  # solar 100 + 200 + 300
        + "0000" + "0000" + "0000"  # ev = 0
        + "000a" + "0014" + "001e"  # house 10 + 20 + 30
        + "ff9c" + "ff9c" + "ff9c"  # grid -100 * 3 (exporting)
    )
    result = read_message(frame)
    assert result["solar_power"] == 6.0
    assert result["ev_power"] == 0.0
    assert result["house_power"] == 0.6
    assert result["grid_power"] == -3.0


def test_read_message_status():
    # msg id 21, request_type 6e (STATUS), overload flag set
    frame = "55cc1000156e000001000000000000000000000000b5"
    result = read_message(frame, SERVER_MESSAGE.SEND_STATUS)
    assert result["overload"] == 1
    assert result["over_voltage"] == 0
    assert result["contactor"] == 0


def test_read_message_settings_schedule_enabled():
    # chars 30-31 hold the weekday byte, 32-39 the timer fields
    body = "55aa" + "10" + "0020" + "71" + "00" * 9 + "0d" + "08" + "00" + "0a" + "1e" + "00" * 4
    result = read_message(_frame(body), SERVER_MESSAGE.SEND_SETTINGS)
    assert result["schedule"] == "enabled"
    # 0x0d = 0b0001101, bits reversed: sun, tue, wed enabled
    assert result["weekdays"] == {
        "sunday": True,
        "monday": False,
        "tuesday": True,
        "wednesday": True,
        "thursday": False,
        "friday": False,
        "saturday": False,
    }
    assert result["timer_start_h"] == 8
    assert result["timer_end_min"] == 30


def test_read_message_settings_schedule_disabled():
    body = "55aa" + "10" + "0020" + "71" + "00" * 9 + "00" + "00" * 8
    result = read_message(_frame(body), SERVER_MESSAGE.SEND_SETTINGS)
    assert result["schedule"] == "disabled"
    assert all(enabled is False for enabled in result["weekdays"].values())


def test_read_message_dlb_config():
    frame = _frame("55cc" + "6b" + "0012" + "6b" + "00000000" + "01" + "00" + "0a" + "00" + "16" + "06" + "3f" + "00")
    result = read_message(frame)
    assert result["dlb_enabled"] == 1
    assert result["extreme"] == 0
    assert result["dlb_mode"] == 10  # hybrid with 10A limit
    assert result["night"] == 0
    assert result["night_start"] == 22
    assert result["night_end"] == 6
    assert result["anti_overload"] == 63


def test_read_message_model():
    frame = _frame("55aa" + "10" + "0020" + "04" + "0001" + "4243502d4154314e2d4c" + "00000000000000000000011a" + "00")
    result = read_message(frame)
    assert result["request_type"] == REQUEST_TYPE.MODEL.name
    assert result["model"] == "BCP-AT1N-L"


def test_read_message_access_denied():
    frame = _frame("55aa" + "10" + "0008" + "6901" + "00")
    result = read_message(frame)
    assert result["header"] == 0x55AA
    assert result["message_id"] == 8


def test_read_message_values_invalid_state_becomes_none():
    """An unrecognized state enum value is reported as None, not raised."""
    body = VALUES_1P[:-2]
    body = body[:30] + "ff" + body[32:]
    result = read_message(_frame(body))
    assert result["state"] is None
    assert result["timer_state"] == TIMER_STATE.START_END_TIME.name


def test_read_message_dlb_negative_solar():
    """Solar/EV/house are also signed; negative values are valid net flow."""
    frame = _frame("55cc" + "7b" + "0011" + "7b" + "0000" + "ff9c" + "0000" + "0173" + "0000" + "00")
    result = read_message(frame)
    assert result["solar_power"] == -1.0
    assert result["ev_power"] == 0.0
    assert result["house_power"] == 3.71
    assert result["grid_power"] == 0.0


def test_read_message_dlb_3p_negative_house():
    """Negative house phases (battery charging from grid) sum correctly."""
    frame = _frame(
        "55cc" + "7b" + "0021" + "7b" + "0000"
        + "0064" + "00c8" + "012c"  # solar 100 + 200 + 300
        + "0000" + "0000" + "0000"  # ev = 0
        + "ff9c" + "ff9c" + "ff9c"  # house -100 * 3
        + "0000" + "0000" + "0000"  # grid = 0
    )
    result = read_message(frame)
    assert result["solar_power"] == 6.0
    assert result["house_power"] == -3.0
    assert result["grid_power"] == 0.0


def test_read_message_client_charger_command():
    """A client charger-command frame parses back to the command name."""
    frame = build_message(CLIENT_MESSAGE.SEND_CHARGER_COMMAND, {"pin": "0cb34", "charger_command": "01"})
    result = read_message(frame, CLIENT_MESSAGE.SEND_CHARGER_COMMAND)
    assert result["charger_command"] == CHARGER_COMMAND(0x01).name
    assert result["pin"] == int("0cb34", 16)


def test_read_message_client_request_data():
    """A client data-request frame parses back to the request type name."""
    frame = build_message(CLIENT_MESSAGE.REQUEST_DATA, {"pin": "0cb34", "request_type": "70"})
    result = read_message(frame, CLIENT_MESSAGE.REQUEST_DATA)
    assert result["request_type"] == REQUEST_TYPE.VALUES.name
    assert result["pin"] == int("0cb34", 16)


def test_read_message_client_set_timer():
    """A client set-timer frame parses back to its numeric timer fields."""
    params = {
        "pin": "0cb34",
        "start_h": "08",
        "start_min": "00",
        "end_h": "0a",
        "end_min": "1e",
        "end_timer_set": "11111",
    }
    frame = build_message(CLIENT_MESSAGE.SET_TIMER, params)
    result = read_message(frame, CLIENT_MESSAGE.SET_TIMER)
    assert result["pin"] == int("0cb34", 16)
    assert all(isinstance(result[key], int) for key in ("start_h", "start_min", "end_h", "end_min"))
