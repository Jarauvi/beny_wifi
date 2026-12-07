"""Tests for conversions."""
import pytest

from custom_components.beny_wifi.const import calculate_checksum, CLIENT_MESSAGE, SERVER_MESSAGE
from custom_components.beny_wifi.conversions import (
    convert_pin_to_hex,
    convert_schedule,
    convert_serial_to_hex,
    convert_timer,
    convert_weekdays_to_dict,
    convert_weekdays_to_hex,
    get_hex,
    get_ip,
    get_message_type,
    get_model,
)

TEST_PIN = "0cb34"
TEST_SERIAL = "1234567890"


def _frame(body: str) -> str:
    """Append the checksum to a message body."""
    return body + f"{calculate_checksum(body):02x}"


def test_convert_timer():
    assert convert_timer("08:00", "10:30") == {
        "start_h": "08",
        "start_min": "00",
        "end_timer_set": "11111",
        "end_h": "0a",
        "end_min": "1e",
    }


def test_convert_timer_without_end_time():
    result = convert_timer("9:30", None)
    assert result["end_timer_set"] == "00000"
    assert result["end_h"] == get_hex(0)
    assert result["end_min"] == get_hex(0)


def test_convert_schedule():
    weekdays = [True, False, True, False, True, False, True]
    assert convert_schedule(weekdays, "09:00", "11:00") == {
        "weekdays": "55",
        "start_h": "09",
        "start_min": "00",
        "end_h": "0b",
        "end_min": "00",
    }


def test_convert_weekdays_to_dict():
    weekdays_hex = 0b1010101
    expected = {
        "sunday": True,
        "monday": False,
        "tuesday": True,
        "wednesday": False,
        "thursday": True,
        "friday": False,
        "saturday": True,
    }
    assert convert_weekdays_to_dict(weekdays_hex) == expected


def test_convert_weekdays_to_hex():
    weekdays = [True, False, True, False, True, False, True]
    assert convert_weekdays_to_hex(weekdays) == "55"


def test_convert_serial_to_hex():
    assert convert_serial_to_hex(123456789) == "075bcd15"


def test_convert_pin_to_hex():
    assert convert_pin_to_hex(834612) == "cbc34"


def test_get_hex():
    assert get_hex(0x70) == "70"
    assert get_hex(10, 4) == "000a"


def test_get_ip():
    frame = _frame("55aa" + "10" + "0011" + "03" + "075BCD15" + "c0a80122" + "0d05" + "00")
    assert get_ip(frame) == "192.168.1.34"


def test_get_model():
    frame = _frame("55aa" + "10" + "0020" + "04" + "0001" + "4243502d4154314e2d4c" + "00000000000000000000011a" + "00")
    assert get_model(frame) == "BCP-AT1N-L"


def test_get_model_no_printable_data():
    data = "00" * 30
    assert get_model(data) == "Model name not found"


def test_get_model_non_ascii_tail():
    data = "0000000000000000000000000000000000000000000000004e6f6e2d4153434949204348504552"
    assert get_model(data) == "Non-ASCII CHPER"


def test_get_message_type_client_messages():
    assert get_message_type("55aa10000b0000cb347089") == CLIENT_MESSAGE.REQUEST_DATA
    assert get_message_type(_frame("55aa" + "10" + "001c" + "69" + "00" * 20)) == CLIENT_MESSAGE.SET_TIMER
    assert get_message_type("55aa10000c0000cb34060121") == CLIENT_MESSAGE.SEND_CHARGER_COMMAND


def test_get_message_type_server_messages():
    assert get_message_type(_frame("55aa" + "10" + "0008" + "6901" + "00")) == SERVER_MESSAGE.ACCESS_DENIED
    assert get_message_type(_frame("55aa" + "10" + "0011" + "03" + "075BCD15" + "c0a80122" + "0d05" + "00")) == SERVER_MESSAGE.HANDSHAKE
    assert get_message_type(_frame("55aa" + "10" + "0020" + "04" + "0001" + "4243502d4154314e2d4c" + "00" * 11 + "011a" + "00")) == SERVER_MESSAGE.SEND_MODEL
    assert get_message_type(_frame("55cc" + "10" + "001f" + "70" + "00" * 19)) == SERVER_MESSAGE.SEND_VALUES_1P
    # 0x22: 3-phase values frame on older firmware (e.g. 1.24)
    assert get_message_type(_frame("55cc" + "10" + "0022" + "70" + "00" * 20)) == SERVER_MESSAGE.SEND_VALUES_3P
    assert get_message_type(_frame("55cc" + "10" + "0023" + "70" + "00" * 21)) == SERVER_MESSAGE.SEND_VALUES_3P
    assert get_message_type(_frame("55cc" + "10" + "0015" + "6e" + "00" * 14)) == SERVER_MESSAGE.SEND_STATUS
    assert get_message_type(_frame("55cc" + "7b" + "0011" + "7b" + "00" * 9)) == SERVER_MESSAGE.SEND_DLB
    assert get_message_type(_frame("55cc" + "7b" + "0021" + "7b" + "00" * 25)) == SERVER_MESSAGE.SEND_DLB_3P
    assert get_message_type(_frame("55cc" + "6b" + "0012" + "6b" + "00" * 12)) == SERVER_MESSAGE.SEND_DLB_CONFIG


def test_get_message_type_unknown():
    assert get_message_type(_frame("55aa" + "10" + "ffff" + "00" * 14)) is None
