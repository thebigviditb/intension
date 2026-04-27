"""
User memory system.

DynamoDB schema (intension-memory table):
    user_id: str (hash key)
    current_session: list[dict] (messages in the active session)
    user_context: list[str] (persistent facts about the user)
    onboarding: dict (onboarding answers)
    session_extra_material: str (image descriptions from current session)
    last_updated: int (epoch seconds)
"""

import os
import time

MEMORY_TABLE = os.environ.get("MEMORY_TABLE")

_ddb_memory = None


def _get_memory_table():
    global _ddb_memory
    if _ddb_memory is None and MEMORY_TABLE:
        import boto3
        _ddb_memory = boto3.resource("dynamodb").Table(MEMORY_TABLE)
    return _ddb_memory


def load_memory(user_id: str) -> dict:
    """
    Load user memory. Returns:
        {"current_session": list[dict], "last_updated": int, "onboarding": dict, "user_context": list[str]}
    """
    table = _get_memory_table()
    if not table:
        return {"current_session": [], "last_updated": 0, "onboarding": {}, "user_context": [], "joined_at": 0, "session_extra_material": ""}
    try:
        resp = table.get_item(Key={"user_id": user_id})
        item = resp.get("Item", {})
        return {
            "current_session": item.get("current_session", []),
            "last_updated": int(item.get("last_updated", 0)),
            "onboarding": item.get("onboarding", {}),
            "user_context": item.get("user_context", []),
            "joined_at": int(item.get("joined_at", 0)),
            "session_extra_material": item.get("session_extra_material", ""),
        }
    except Exception as e:
        print(f"Failed to load memory: {e}")
        return {"current_session": [], "last_updated": 0, "onboarding": {}, "user_context": [], "joined_at": 0, "session_extra_material": ""}


def save_memory(user_id: str, current_session: list[dict], user_context: list[str] | None = None, session_extra_material: str | None = None):
    """Save user memory. Uses update_item to preserve onboarding and other fields."""
    table = _get_memory_table()
    if not table:
        return
    try:
        update_expr = "SET current_session = :cs, last_updated = :lu"
        values = {
            ":cs": current_session,
            ":lu": int(time.time()),
        }
        if user_context is not None:
            update_expr += ", user_context = :uc"
            values[":uc"] = user_context
        if session_extra_material is not None:
            update_expr += ", session_extra_material = :sem"
            values[":sem"] = session_extra_material
        table.update_item(
            Key={"user_id": user_id},
            UpdateExpression=update_expr,
            ExpressionAttributeValues=values,
        )
    except Exception as e:
        print(f"Failed to save memory: {e}")


def detect_new_session(last_updated: int, threshold_hours: int = 1) -> bool:
    """
    Determine if this is a new session based on time elapsed.
    If the user hasn't talked in 2+ hours, it's a new session.
    """
    if last_updated == 0:
        return False  # first ever message, no session to compress
    elapsed = time.time() - last_updated
    return elapsed > threshold_hours * 3600
