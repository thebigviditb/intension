"""
User memory system.

Stores a rolling summary of the user's coaching history plus the current session.
After each session ends (or every N turns), the current session gets compressed
into the running summary via an LLM call.

DynamoDB schema (intension-memory table):
    user_id: str (hash key)
    summary: str (compressed history of all past sessions)
    current_session: list[dict] (messages in the active session)
    last_updated: int (epoch seconds)
"""

import os
import time

MEMORY_TABLE = os.environ.get("MEMORY_TABLE")
SUMMARY_COMPRESS_THRESHOLD = 20  # compress session after this many messages

COMPRESS_PROMPT = """You are maintaining a coaching memory for a dating coach AI.

Below is the EXISTING SUMMARY of everything you know about this user from past sessions, \
followed by a NEW SESSION that just happened.

Your job: produce an UPDATED SUMMARY that incorporates the key information from the new session. \
Keep what matters for future coaching:

- User's recurring patterns and sticking points
- Key situations they've described and what the diagnosis was
- What advice they were given and whether they applied it
- Their mindset, confidence level, where they are in their journey
- Any breakthroughs, setbacks, or shifts in their approach
- Specific details they shared (names, places, ongoing situations)

Drop: pleasantries, repetitive details already captured, filler.

Keep the summary under 1500 words. Write in third person ("The user...").

--- EXISTING SUMMARY ---
{existing_summary}

--- NEW SESSION ---
{session_messages}

--- UPDATED SUMMARY ---"""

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
        {"summary": str, "current_session": list[dict], "last_updated": int, "onboarding": dict, "user_context": list[str]}
    """
    table = _get_memory_table()
    if not table:
        return {"summary": "", "current_session": [], "last_updated": 0, "onboarding": {}, "user_context": []}
    try:
        resp = table.get_item(Key={"user_id": user_id})
        item = resp.get("Item", {})
        return {
            "summary": item.get("summary", ""),
            "current_session": item.get("current_session", []),
            "last_updated": int(item.get("last_updated", 0)),
            "onboarding": item.get("onboarding", {}),
            "user_context": item.get("user_context", []),
            "joined_at": int(item.get("joined_at", 0)),
            "session_extra_material": item.get("session_extra_material", ""),
        }
    except Exception as e:
        print(f"Failed to load memory: {e}")
        return {"summary": "", "current_session": [], "last_updated": 0, "onboarding": {}, "user_context": [], "joined_at": 0, "session_extra_material": ""}


def save_memory(user_id: str, summary: str, current_session: list[dict], user_context: list[str] | None = None, session_extra_material: str | None = None):
    """Save user memory. Uses update_item to preserve onboarding and other fields."""
    table = _get_memory_table()
    if not table:
        return
    try:
        update_expr = "SET summary = :s, current_session = :cs, last_updated = :lu"
        values = {
            ":s": summary,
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


def should_compress(current_session: list[dict]) -> bool:
    """Check if the current session is long enough to warrant compression."""
    return len(current_session) >= SUMMARY_COMPRESS_THRESHOLD


def compress_session(existing_summary: str, session_messages: list[dict], llm_call) -> str:
    """
    Compress the current session into the existing summary.
    llm_call is a function(system, messages, max_tokens) -> str
    """
    formatted = "\n".join(
        f"{'User' if m['role'] == 'user' else 'Coach'}: {m['content']}"
        for m in session_messages
    )
    prompt = COMPRESS_PROMPT.format(
        existing_summary=existing_summary or "(No prior history. This is their first session.)",
        session_messages=formatted,
    )
    return llm_call(
        system="You are a memory compression system.",
        messages=[{"role": "user", "content": prompt}],
        max_tokens=2000,
    )


def detect_new_session(last_updated: int, threshold_hours: int = 1) -> bool:
    """
    Determine if this is a new session based on time elapsed.
    If the user hasn't talked in 2+ hours, it's a new session.
    """
    if last_updated == 0:
        return False  # first ever message, no session to compress
    elapsed = time.time() - last_updated
    return elapsed > threshold_hours * 3600
