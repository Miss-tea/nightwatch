import pytest

from validation import validate, Bad
from engine import handle, SESSIONS


def test_unknown_event_type_is_rejected():
    event = {
        "session_id": "S-1",
        "seq": 1,
        "type": "UNKNOWN_EVENT",
        "ts": "2026-12-10T23:20:00+06:00",
        "received_at": "2026-12-10T23:20:00+06:00",
    }

    with pytest.raises(Bad) as exc:
        validate(event)

    assert exc.value.status == 400
    assert exc.value.code == "UNKNOWN_TYPE"


def test_missing_envelope_field_is_rejected():
    event = {
        "session_id": "S-1",
        "seq": 1,
        "type": "SESSION_END",
        "ts": "2026-12-10T23:20:00+06:00",
    }

    with pytest.raises(Bad) as exc:
        validate(event)

    assert exc.value.status == 400
    assert exc.value.code == "MISSING_FIELD"


def test_invalid_timestamp_is_rejected():
    event = {
        "session_id": "S-1",
        "seq": 1,
        "type": "SESSION_END",
        "ts": "2026-12-10T23:20:00Z",
        "received_at": "2026-12-10T23:20:00+06:00",
    }

    with pytest.raises(Bad) as exc:
        validate(event)

    assert exc.value.code == "INVALID_FIELD"


def test_boolean_is_not_accepted_as_integer_sequence():
    event = {
        "session_id": "S-1",
        "seq": True,
        "type": "SESSION_END",
        "ts": "2026-12-10T23:20:00+06:00",
        "received_at": "2026-12-10T23:20:00+06:00",
    }

    with pytest.raises(Bad) as exc:
        validate(event)

    assert exc.value.code == "INVALID_FIELD"


@pytest.mark.asyncio
async def test_unknown_session_is_rejected():
    SESSIONS.clear()

    result = await handle({
        "session_id": "DOES-NOT-EXIST",
        "seq": 2,
        "type": "SESSION_END",
        "ts": "2026-12-10T23:20:00+06:00",
        "received_at": "2026-12-10T23:20:00+06:00",
    })

    assert result == (400, {"error": "UNKNOWN_SESSION"})
