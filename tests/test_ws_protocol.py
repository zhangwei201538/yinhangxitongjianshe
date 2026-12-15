import json

from backend.services.ws_protocol import MAX_COLS, MAX_ROWS, parse_client_frame


def test_raw_keystrokes_are_literal_input():
    assert parse_client_frame("uptime\r") == ("input", {"data": "uptime\r"})
    assert parse_client_frame('{"type":"input"') == ("input", {"data": '{"type":"input"'})


def test_typed_input_frame():
    kind, payload = parse_client_frame(json.dumps({"type": "input", "data": "ls -la\r"}))
    assert kind == "input"
    assert payload["data"] == "ls -la\r"


def test_resize_frame_is_clamped():
    kind, payload = parse_client_frame(json.dumps({"type": "resize", "cols": 0, "rows": 99999}))
    assert kind == "resize"
    assert payload["cols"] == 1
    assert payload["rows"] == MAX_ROWS

    kind, payload = parse_client_frame(json.dumps({"type": "resize", "cols": "132", "rows": "43"}))
    assert kind == "resize"
    assert payload == {"cols": 132, "rows": 43}

    kind, payload = parse_client_frame(json.dumps({"type": "resize", "cols": 99999, "rows": -2}))
    assert payload["cols"] == MAX_COLS
    assert payload["rows"] == 1


def test_unknown_json_type_falls_back_to_literal_input():
    raw = json.dumps({"type": "unknown", "data": "x"})
    assert parse_client_frame(raw) == ("input", {"data": raw})
