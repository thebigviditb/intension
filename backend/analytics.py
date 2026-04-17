"""
Analytics via CloudWatch custom metrics and DynamoDB visitor tracking.

Emits three CloudWatch metrics under the "Intension" namespace:
    session_started   — new or returning visitor starts a session
    message_sent      — each chat message
    session_returned  — returning visitor after 1hr+ gap

Uses DynamoDB (intension-visitors) for tracking first-seen and last-seen
timestamps per visitor UUID.
"""

import os
import time
import uuid as uuid_mod

VISITOR_TABLE = os.environ.get("VISITOR_TABLE", "")
SESSION_GAP_HOURS = 1

_cw_client = None
_visitor_table = None

METRIC_NAMESPACE = "Intension"


def _get_cloudwatch():
    global _cw_client
    if _cw_client is None:
        import boto3
        _cw_client = boto3.client("cloudwatch")
    return _cw_client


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
                "source": source or "direct",
            })
            _emit_metric("session_started", source=source or "direct")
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

            _emit_metric("session_started", source=source or "direct")
            _emit_metric("session_returned", days_since_last=days_since_last)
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
    _emit_metric("message_sent", message_count=session_message_count)


def _emit_metric(event_type: str, source: str = "", days_since_last: int = 0, message_count: int = 0):
    """Emit a CloudWatch custom metric."""
    try:
        cw = _get_cloudwatch()
        if not cw:
            return

        metric_data = [{
            "MetricName": event_type,
            "Value": 1,
            "Unit": "Count",
            "Dimensions": [
                {"Name": "App", "Value": "intension"},
            ],
        }]

        # Add contextual metrics
        if event_type == "session_returned" and days_since_last > 0:
            metric_data.append({
                "MetricName": "days_since_last_session",
                "Value": days_since_last,
                "Unit": "Count",
                "Dimensions": [
                    {"Name": "App", "Value": "intension"},
                ],
            })

        if event_type == "message_sent" and message_count > 0:
            metric_data.append({
                "MetricName": "session_message_count",
                "Value": message_count,
                "Unit": "Count",
                "Dimensions": [
                    {"Name": "App", "Value": "intension"},
                ],
            })

        if source and source != "direct":
            metric_data[0]["Dimensions"].append(
                {"Name": "Source", "Value": source}
            )

        cw.put_metric_data(
            Namespace=METRIC_NAMESPACE,
            MetricData=metric_data,
        )
    except Exception as e:
        print(f"CloudWatch metric error ({event_type}): {e}")
