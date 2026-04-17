"""
Pinpoint analytics and visitor tracking.

Emits three event types:
    session_started   — first request from a visitor UUID in a session
    message_sent      — each chat message (authenticated users)
    session_returned  — returning visitor starts a new session

Uses DynamoDB (intension-visitors) for tracking first-seen and last-seen
timestamps per visitor UUID.
"""

import os
import time
import uuid as uuid_mod

PINPOINT_APP_ID = os.environ.get("PINPOINT_APP_ID", "")
VISITOR_TABLE = os.environ.get("VISITOR_TABLE", "")
SESSION_GAP_HOURS = 1  # same as memory.py session threshold

_pinpoint_client = None
_visitor_table = None


def _get_pinpoint():
    global _pinpoint_client
    if _pinpoint_client is None and PINPOINT_APP_ID:
        import boto3
        _pinpoint_client = boto3.client("pinpoint")
    return _pinpoint_client


def _get_visitor_table():
    global _visitor_table
    if _visitor_table is None and VISITOR_TABLE:
        import boto3
        _visitor_table = boto3.resource("dynamodb").Table(VISITOR_TABLE)
    return _visitor_table


def get_or_create_visitor_id(provided_id: str | None) -> str:
    """Return the provided visitor ID or generate a new one."""
    if provided_id and len(provided_id) >= 8 and len(provided_id) <= 128:
        return provided_id
    return str(uuid_mod.uuid4())


def track_session(visitor_id: str, source: str = "", referrer: str = "") -> dict:
    """
    Track a visitor session. Returns:
        {"visitor_id": str, "is_new": bool, "is_returning_session": bool, "days_since_last": int|None}
    """
    table = _get_visitor_table()
    if not table:
        return {"visitor_id": visitor_id, "is_new": True, "is_returning_session": False, "days_since_last": None}

    now = int(time.time())

    try:
        resp = table.get_item(Key={"visitor_id": visitor_id})
        existing = resp.get("Item")

        if not existing:
            # New visitor
            table.put_item(Item={
                "visitor_id": visitor_id,
                "first_seen": now,
                "last_seen": now,
                "session_count": 1,
            })
            _emit_event(visitor_id, "session_started", {
                "source": source or "direct",
                "referrer": referrer or "none",
                "timestamp": str(now),
            })
            return {"visitor_id": visitor_id, "is_new": True, "is_returning_session": False, "days_since_last": None}

        # Existing visitor
        last_seen = int(existing.get("last_seen", 0))
        elapsed_seconds = now - last_seen
        elapsed_hours = elapsed_seconds / 3600
        session_count = int(existing.get("session_count", 1))

        is_returning_session = elapsed_hours >= SESSION_GAP_HOURS

        if is_returning_session:
            days_since_last = max(1, int(elapsed_seconds / 86400))
            session_count += 1

            table.update_item(
                Key={"visitor_id": visitor_id},
                UpdateExpression="SET last_seen = :now, session_count = :sc",
                ExpressionAttributeValues={":now": now, ":sc": session_count},
            )

            _emit_event(visitor_id, "session_started", {
                "source": source or "direct",
                "referrer": referrer or "none",
                "timestamp": str(now),
            })
            _emit_event(visitor_id, "session_returned", {
                "days_since_last_session": str(days_since_last),
                "total_sessions": str(session_count),
                "timestamp": str(now),
            })
            return {"visitor_id": visitor_id, "is_new": False, "is_returning_session": True, "days_since_last": days_since_last}
        else:
            # Same session, just update last_seen
            table.update_item(
                Key={"visitor_id": visitor_id},
                UpdateExpression="SET last_seen = :now",
                ExpressionAttributeValues={":now": now},
            )
            return {"visitor_id": visitor_id, "is_new": False, "is_returning_session": False, "days_since_last": None}

    except Exception as e:
        print(f"Analytics tracking error: {e}")
        return {"visitor_id": visitor_id, "is_new": True, "is_returning_session": False, "days_since_last": None}


def track_message_sent(visitor_id: str, session_message_count: int):
    """Track a message_sent event."""
    _emit_event(visitor_id, "message_sent", {
        "session_message_count": str(session_message_count),
        "timestamp": str(int(time.time())),
    })


def _emit_event(visitor_id: str, event_type: str, attributes: dict):
    """Emit a Pinpoint event."""
    client = _get_pinpoint()
    if not client or not PINPOINT_APP_ID:
        return

    try:
        client.put_events(
            ApplicationId=PINPOINT_APP_ID,
            EventsRequest={
                "BatchItem": {
                    visitor_id: {
                        "Endpoint": {
                            "ChannelType": "CUSTOM",
                            "Address": visitor_id,
                        },
                        "Events": {
                            f"{event_type}-{int(time.time())}": {
                                "EventType": event_type,
                                "Timestamp": _iso_timestamp(),
                                "Attributes": attributes,
                            }
                        },
                    }
                }
            },
        )
    except Exception as e:
        print(f"Pinpoint event error ({event_type}): {e}")


def _iso_timestamp() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
