"""
AWS Lambda handler for the Intension chat API.

Endpoints:
    POST /api/chat          — send a message (auth optional)
    GET  /api/conversations  — list conversations (auth required)
    GET  /api/conversations/{id} — get a conversation (auth required)

Auth:
    Pass Authorization: Bearer <id_token> header for authenticated requests.
    Omit it for anonymous usage (lower rate limits, no history saved).

Environment variables:
    USE_BEDROCK              set to "true" for AWS Bedrock (default in Lambda)
    ANTHROPIC_API_KEY        only needed if USE_BEDROCK is not set (local dev)
    COACH_DATA_DIR           defaults to "data"
    ALLOWED_ORIGIN           defaults to "*"
    RATE_LIMIT_PER_HOUR_ANON defaults to 50
    RATE_LIMIT_PER_DAY_ANON  defaults to 50
    RATE_LIMIT_PER_HOUR_AUTH defaults to 200
    RATE_LIMIT_PER_DAY_AUTH  defaults to 500
    MAX_MESSAGE_LEN          defaults to 2000
    MAX_HISTORY_LEN          defaults to 40
    RATE_LIMIT_TABLE         DynamoDB table for rate limiting
    CONVERSATION_TABLE       DynamoDB table for conversation history
    COGNITO_USER_POOL_ID     Cognito User Pool ID
    COGNITO_CLIENT_ID        Cognito app client ID
"""

import json
import os
import time
from typing import Any

from backend.coach import Coach, _call_llm
from backend import memory
from backend import analytics

# ---------- Config ----------

ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "*")
RATE_LIMIT_PER_HOUR_ANON = int(os.environ.get("RATE_LIMIT_PER_HOUR_ANON", "50"))
RATE_LIMIT_PER_DAY_ANON = int(os.environ.get("RATE_LIMIT_PER_DAY_ANON", "50"))
RATE_LIMIT_PER_HOUR_AUTH = int(os.environ.get("RATE_LIMIT_PER_HOUR_AUTH", "200"))
RATE_LIMIT_PER_DAY_AUTH = int(os.environ.get("RATE_LIMIT_PER_DAY_AUTH", "500"))
MAX_MESSAGE_LEN = int(os.environ.get("MAX_MESSAGE_LEN", "2000"))
MAX_HISTORY_LEN = int(os.environ.get("MAX_HISTORY_LEN", "40"))
RATE_LIMIT_TABLE = os.environ.get("RATE_LIMIT_TABLE")
CONVERSATION_TABLE = os.environ.get("CONVERSATION_TABLE")
MEMORY_TABLE = os.environ.get("MEMORY_TABLE")
COGNITO_USER_POOL_ID = os.environ.get("COGNITO_USER_POOL_ID")
COGNITO_CLIENT_ID = os.environ.get("COGNITO_CLIENT_ID")
ACTIONS_TABLE = os.environ.get("ACTIONS_TABLE")
USAGE_TABLE = os.environ.get("USAGE_TABLE")
FIELD_REPORTS_TABLE = os.environ.get("FIELD_REPORTS_TABLE")
REPORTS_TABLE = os.environ.get("REPORTS_TABLE")
AWS_REGION = os.environ.get("AWS_REGION", "us-west-2")

# Bedrock pricing per 1M tokens (Sonnet 4)
PRICE_PER_M_INPUT = 3.0
PRICE_PER_M_OUTPUT = 15.0

# ---------- Lazy singletons ----------

_coach: Coach | None = None
_ddb_rate = None
_ddb_conv = None
_ddb_actions = None


def get_coach() -> Coach:
    global _coach
    if _coach is None:
        _coach = Coach()
    return _coach


def _get_ddb_resource():
    import boto3
    return boto3.resource("dynamodb")


def get_rate_table():
    global _ddb_rate
    if _ddb_rate is None and RATE_LIMIT_TABLE:
        _ddb_rate = _get_ddb_resource().Table(RATE_LIMIT_TABLE)
    return _ddb_rate


def get_conv_table():
    global _ddb_conv
    if _ddb_conv is None and CONVERSATION_TABLE:
        _ddb_conv = _get_ddb_resource().Table(CONVERSATION_TABLE)
    return _ddb_conv


def get_actions_table():
    global _ddb_actions
    if _ddb_actions is None and ACTIONS_TABLE:
        _ddb_actions = _get_ddb_resource().Table(ACTIONS_TABLE)
    return _ddb_actions


_ddb_usage = None


_ddb_field_reports = None


def get_field_reports_table():
    global _ddb_field_reports
    if _ddb_field_reports is None and FIELD_REPORTS_TABLE:
        _ddb_field_reports = _get_ddb_resource().Table(FIELD_REPORTS_TABLE)
    return _ddb_field_reports


def get_usage_table():
    global _ddb_usage
    if _ddb_usage is None and USAGE_TABLE:
        _ddb_usage = _get_ddb_resource().Table(USAGE_TABLE)
    return _ddb_usage


def _save_field_report(user_id: str, report_data: dict, current_session: list[dict]):
    """Save a field report to DynamoDB."""
    table = get_field_reports_table()
    if not table:
        return
    try:
        import uuid
        now = int(time.time())
        # Extract the raw conversation — LLM specifies how many messages are relevant
        msg_count = report_data.get("relevant_message_count", 20)
        msg_count = max(2, min(int(msg_count), len(current_session)))
        raw_conversation = "\n".join(
            f"{'User' if m['role'] == 'user' else 'Coach'}: {m.get('content', '')}"
            for m in current_session[-msg_count:]
        )
        table.put_item(Item={
            "user_id": user_id,
            "field_report_id": str(uuid.uuid4()),
            "created_at": now,
            "interaction_type": report_data.get("interaction_type", ""),
            "what_worked": report_data.get("what_worked", ""),
            "what_didnt": report_data.get("what_didnt", ""),
            "user_energy": report_data.get("user_energy", ""),
            "failure_node": {
                "categories": report_data.get("failure_categories", []),
                "root_cause": report_data.get("failure_root_cause", ""),
                "manifestation": report_data.get("failure_manifestation", ""),
            },
            "raw_conversation": raw_conversation,
        })
    except Exception as e:
        print(f"Failed to save field report: {e}")


def _record_usage(user_id: str, input_tokens: int, output_tokens: int):
    """Record token usage for a user. Atomic increment on today's row."""
    table = get_usage_table()
    if not table:
        return
    try:
        from datetime import datetime, timezone
        from decimal import Decimal
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        cost_input = (input_tokens / 1_000_000) * PRICE_PER_M_INPUT
        cost_output = (output_tokens / 1_000_000) * PRICE_PER_M_OUTPUT
        cost = Decimal(str(round(cost_input + cost_output, 6)))
        ttl = int(time.time()) + 365 * 86400  # keep for 1 year

        table.update_item(
            Key={"user_id": user_id, "date": today},
            UpdateExpression=(
                "ADD input_tokens :it, output_tokens :ot, "
                "estimated_cost_usd :cost, num_calls :one "
                "SET expires_at = if_not_exists(expires_at, :ttl)"
            ),
            ExpressionAttributeValues={
                ":it": input_tokens,
                ":ot": output_tokens,
                ":cost": cost,
                ":one": 1,
                ":ttl": ttl,
            },
        )
    except Exception as e:
        print(f"Failed to record usage: {e}")


# ---------- JWT verification ----------

_jwk_client = None


def _get_jwk_client():
    """Get a cached PyJWT JWK client for Cognito's JWKS endpoint."""
    global _jwk_client
    if _jwk_client is not None:
        return _jwk_client
    if not COGNITO_USER_POOL_ID:
        return None
    import jwt
    url = f"https://cognito-idp.{AWS_REGION}.amazonaws.com/{COGNITO_USER_POOL_ID}/.well-known/jwks.json"
    _jwk_client = jwt.PyJWKClient(url, cache_keys=True)
    return _jwk_client


def _verify_token(token: str) -> dict | None:
    """
    Verify a Cognito ID token with full RSA signature verification.
    Returns the decoded claims or None if invalid.
    """
    try:
        import jwt

        jwk_client = _get_jwk_client()
        if not jwk_client:
            print("JWT verification skipped: no Cognito config")
            return None

        # Get the signing key from the JWT header's kid
        signing_key = jwk_client.get_signing_key_from_jwt(token)

        # Decode and verify signature, expiration, issuer, audience
        payload = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=f"https://cognito-idp.{AWS_REGION}.amazonaws.com/{COGNITO_USER_POOL_ID}",
            audience=COGNITO_CLIENT_ID if COGNITO_CLIENT_ID else None,
            options={
                "require": ["exp", "iss", "sub", "token_use"],
            },
        )

        # Verify this is an ID token (not access token)
        if payload.get("token_use") != "id":
            print("Token rejected: not an id token")
            return None

        return payload

    except jwt.ExpiredSignatureError:
        print("Token rejected: expired")
        return None
    except jwt.InvalidTokenError as e:
        print(f"Token rejected: {e}")
        return None
    except Exception as e:
        print(f"Token verification failed: {e}")
        return None


def _extract_user(event: dict) -> dict | None:
    """
    Extract authenticated user from Authorization header.
    Returns {"user_id": str, "email": str} or None for anonymous.
    """
    headers = event.get("headers", {})
    auth = headers.get("authorization") or headers.get("Authorization") or ""
    if not auth.startswith("Bearer "):
        return None
    token = auth[7:]
    claims = _verify_token(token)
    if not claims:
        return None
    return {
        "user_id": claims.get("sub"),
        "email": claims.get("email", ""),
    }


# ---------- Response helpers ----------

def _cors_headers() -> dict[str, str]:
    return {
        "Access-Control-Allow-Origin": ALLOWED_ORIGIN,
        "Access-Control-Allow-Methods": "GET, POST, PATCH, DELETE, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, Authorization",
        "Content-Type": "application/json",
        "X-Frame-Options": "DENY",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "strict-origin-when-cross-origin",
    }


class _DecimalEncoder(json.JSONEncoder):
    def default(self, o):
        from decimal import Decimal
        if isinstance(o, Decimal):
            return int(o) if o == int(o) else float(o)
        return super().default(o)


def _response(status: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": _cors_headers(),
        "body": json.dumps(body, cls=_DecimalEncoder),
    }


# ---------- Rate limiting ----------

def _check_rate_limit(key: str, is_auth: bool) -> tuple[bool, str]:
    """
    Rate limit by key (IP for anon, user_id for auth).
    Auth users get higher limits.
    """
    table = get_rate_table()
    if table is None:
        return True, ""

    per_hour = RATE_LIMIT_PER_HOUR_AUTH if is_auth else RATE_LIMIT_PER_HOUR_ANON
    per_day = RATE_LIMIT_PER_DAY_AUTH if is_auth else RATE_LIMIT_PER_DAY_ANON

    now = int(time.time())
    hour_window = now // 3600
    day_window = now // 86400
    ttl = now + 48 * 3600

    try:
        resp = table.update_item(
            Key={"pk": key},
            UpdateExpression=(
                "SET hour_window = if_not_exists(hour_window, :hw), "
                "hour_count = if_not_exists(hour_count, :zero), "
                "day_window = if_not_exists(day_window, :dw), "
                "day_count = if_not_exists(day_count, :zero), "
                "expires_at = :ttl"
            ),
            ExpressionAttributeValues={
                ":hw": hour_window,
                ":dw": day_window,
                ":zero": 0,
                ":ttl": ttl,
            },
            ReturnValues="ALL_NEW",
        )
        item = resp.get("Attributes", {})

        if int(item["hour_window"]) != hour_window:
            item["hour_window"] = hour_window
            item["hour_count"] = 0
        if int(item["day_window"]) != day_window:
            item["day_window"] = day_window
            item["day_count"] = 0

        if int(item["hour_count"]) >= per_hour:
            return False, f"Hourly limit of {per_hour} messages reached. Try again later."
        if int(item["day_count"]) >= per_day:
            return False, f"Daily limit of {per_day} messages reached. Try again tomorrow."

        table.update_item(
            Key={"pk": key},
            UpdateExpression=(
                "SET hour_window = :hw, day_window = :dw "
                "ADD hour_count :one, day_count :one"
            ),
            ExpressionAttributeValues={
                ":hw": hour_window,
                ":dw": day_window,
                ":one": 1,
            },
        )
        return True, ""
    except Exception as e:
        print(f"Rate limit check failed: {e}")
        return True, ""


# ---------- Conversation history ----------

def _save_conversation(user_id: str, conversation_id: str, messages: list[dict]):
    """Save or update a conversation for an authenticated user."""
    table = get_conv_table()
    if not table:
        return
    try:
        now = int(time.time())
        # Keep conversations for 90 days
        ttl = now + 90 * 86400
        # Build a title from the first user message
        title = ""
        for m in messages:
            if m["role"] == "user":
                title = m["content"][:80]
                break
        table.put_item(Item={
            "user_id": user_id,
            "conversation_id": conversation_id,
            "title": title,
            "messages": messages,
            "updated_at": now,
            "expires_at": ttl,
        })
    except Exception as e:
        print(f"Failed to save conversation: {e}")


def _list_conversations(user_id: str) -> list[dict]:
    """List conversations for a user (titles only, sorted by recent)."""
    table = get_conv_table()
    if not table:
        return []
    try:
        resp = table.query(
            KeyConditionExpression="user_id = :uid",
            ExpressionAttributeValues={":uid": user_id},
            ProjectionExpression="conversation_id, title, updated_at",
            ScanIndexForward=False,
        )
        items = resp.get("Items", [])
        items.sort(key=lambda x: int(x.get("updated_at", 0)), reverse=True)
        return [
            {
                "id": i["conversation_id"],
                "title": i.get("title", "Untitled"),
                "updated_at": int(i.get("updated_at", 0)),
            }
            for i in items[:50]
        ]
    except Exception as e:
        print(f"Failed to list conversations: {e}")
        return []


def _get_conversation(user_id: str, conversation_id: str) -> dict | None:
    """Get a full conversation."""
    table = get_conv_table()
    if not table:
        return None
    try:
        resp = table.get_item(Key={
            "user_id": user_id,
            "conversation_id": conversation_id,
        })
        return resp.get("Item")
    except Exception as e:
        print(f"Failed to get conversation: {e}")
        return None


# ---------- Input validation ----------

def _parse_chat_body(event: dict) -> tuple[dict | None, str | None]:
    """Returns (parsed_body, error_message)."""
    try:
        raw = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            import base64
            raw = base64.b64decode(raw).decode("utf-8")
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None, "Invalid JSON body."

    if not isinstance(data, dict):
        return None, "Request body must be a JSON object."

    message = data.get("message", "").strip()
    images = data.get("images", [])

    if not message and not images:
        return None, "Message or image is required."
    if message and len(message) > MAX_MESSAGE_LEN:
        return None, f"Message too long (max {MAX_MESSAGE_LEN} characters)."

    # Validate images
    ALLOWED_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
    MAX_IMAGES = 5
    MAX_IMAGE_SIZE = 5 * 1024 * 1024  # 5MB base64

    if len(images) > MAX_IMAGES:
        return None, f"Too many images (max {MAX_IMAGES})."

    clean_images = []
    for img in images:
        if not isinstance(img, dict):
            return None, "Invalid image format."
        media_type = img.get("media_type", "")
        img_data = img.get("data", "")
        if media_type not in ALLOWED_TYPES:
            return None, f"Unsupported image type: {media_type}"
        if len(img_data) > MAX_IMAGE_SIZE:
            return None, "Image too large (max 5MB)."
        clean_images.append({"media_type": media_type, "data": img_data})

    return {"message": message, "images": clean_images}, None


def _client_ip(event: dict) -> str:
    req_ctx = event.get("requestContext", {})
    http = req_ctx.get("http", {})
    return http.get("sourceIp", "unknown")


def _route_path(event: dict) -> str:
    return event.get("requestContext", {}).get("http", {}).get("path", "")


def _route_method(event: dict) -> str:
    return event.get("requestContext", {}).get("http", {}).get("method", "")


# ---------- Route handlers ----------

def _handle_chat(event: dict) -> dict:
    user = _extract_user(event)
    if not user:
        return _response(401, {"error": "Sign in to chat."})

    body, err = _parse_chat_body(event)
    if err:
        return _response(400, {"error": err})
    assert body is not None

    # Rate limit by user_id
    allowed, reason = _check_rate_limit(user["user_id"], True)
    if not allowed:
        return _response(429, {"error": reason})

    try:
        coach = get_coach()
        user_id = user["user_id"]

        # Load memory
        mem = memory.load_memory(user_id)

        # Clear session if frontend signals a fresh page load, or if enough time has passed
        if (body.get("new_session") or memory.detect_new_session(mem["last_updated"])) and mem["current_session"]:
            mem["current_session"] = []
            mem["session_extra_material"] = ""

        # Build context: current session messages
        history_for_coach = mem["current_session"]

        # Run coach
        images = body.get("images") or None
        result = coach.handle_turn(history_for_coach, body["message"], images=images, onboarding=mem.get("onboarding"), user_context=mem.get("user_context", []), session_extra_material=mem.get("session_extra_material", ""))

        # Handle context update from LLM
        if result.context_update:
            user_context = mem.get("user_context", [])
            user_context.append(result.context_update)
            mem["user_context"] = user_context

        # Handle field report from LLM
        if result.field_report:
            _save_field_report(user_id, result.field_report, mem["current_session"])

        # Append to current session (text only for memory, images are too large to store)
        mem["current_session"].append({"role": "user", "content": body["message"] or "[sent an image]"})
        mem["current_session"].append({"role": "assistant", "content": result.reply})

        # Save memory
        memory.save_memory(user_id, mem["current_session"], user_context=mem.get("user_context"), session_extra_material=result.session_extra_material)

    except Exception as e:
        print(f"Coach error: {e}")
        return _response(500, {"error": "Something went wrong processing your message."})

    # Record token usage
    if result.usage:
        _record_usage(user_id, result.usage.input_tokens, result.usage.output_tokens)

    # Track message_sent event
    session_msg_count = len(mem["current_session"]) // 2  # pairs of user+assistant
    analytics.track_message_sent(user_id, session_msg_count)

    response_body = {
        "reply": result.reply,
    }
    if result.proposed_action:
        response_body["proposed_action"] = result.proposed_action
        if result.estimated_minutes:
            response_body["estimated_minutes"] = result.estimated_minutes
    if result.sources:
        response_body["sources"] = result.sources
    if result.context_update:
        response_body["context_update"] = result.context_update
    if result.field_report:
        response_body["field_report_logged"] = True
    if result.suggestions:
        response_body["suggestions"] = result.suggestions
    if result.suggestions_error:
        response_body["suggestions_error"] = True
    return _response(200, response_body)


def _handle_list_conversations(event: dict) -> dict:
    user = _extract_user(event)
    if not user:
        return _response(401, {"error": "Sign in to view conversations."})
    convos = _list_conversations(user["user_id"])
    return _response(200, {"conversations": convos})


def _handle_get_conversation(event: dict) -> dict:
    user = _extract_user(event)
    if not user:
        return _response(401, {"error": "Sign in to view conversations."})

    path = _route_path(event)
    conv_id = path.split("/")[-1]
    if not conv_id:
        return _response(400, {"error": "Conversation ID required."})

    conv = _get_conversation(user["user_id"], conv_id)
    if not conv:
        return _response(404, {"error": "Conversation not found."})

    return _response(200, {
        "conversation_id": conv["conversation_id"],
        "title": conv.get("title", "Untitled"),
        "messages": conv.get("messages", []),
        "updated_at": int(conv.get("updated_at", 0)),
    })


# ---------- Actions ----------

def _handle_create_action(event: dict) -> dict:
    user = _extract_user(event)
    if not user:
        return _response(401, {"error": "Sign in required."})
    try:
        raw = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            import base64
            raw = base64.b64decode(raw).decode("utf-8")
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return _response(400, {"error": "Invalid JSON body."})
    text = data.get("text", "").strip()
    estimated_minutes = data.get("estimated_minutes")
    if not text or len(text) > 500:
        return _response(400, {"error": "Action text required (max 500 characters)."})
    if estimated_minutes is not None:
        try:
            estimated_minutes = int(estimated_minutes)
            if estimated_minutes < 1 or estimated_minutes > 10000:
                estimated_minutes = None
        except (ValueError, TypeError):
            estimated_minutes = None
    import uuid
    table = get_actions_table()
    if not table:
        return _response(500, {"error": "Actions not configured."})
    action_id = str(uuid.uuid4())
    now = int(time.time())
    item = {
        "user_id": user["user_id"],
        "action_id": action_id,
        "text": text,
        "status": "pending",
        "created_at": now,
        "completed_at": 0,
    }
    if estimated_minutes is not None:
        item["estimated_minutes"] = int(estimated_minutes)
    table.put_item(Item=item)
    return _response(201, {"action_id": action_id, "text": text, "status": "pending", "estimated_minutes": estimated_minutes})


def _handle_list_actions(event: dict) -> dict:
    user = _extract_user(event)
    if not user:
        return _response(401, {"error": "Sign in required."})
    table = get_actions_table()
    if not table:
        return _response(200, {"actions": []})
    try:
        resp = table.query(
            KeyConditionExpression="user_id = :uid",
            ExpressionAttributeValues={":uid": user["user_id"]},
        )
        items = resp.get("Items", [])
        items.sort(key=lambda x: int(x.get("created_at", 0)), reverse=True)
        return _response(200, {"actions": [
            {
                "action_id": i["action_id"],
                "text": i["text"],
                "status": i["status"],
                "created_at": int(i["created_at"]),
                "completed_at": int(i.get("completed_at", 0)),
                "estimated_minutes": int(i["estimated_minutes"]) if i.get("estimated_minutes") else None,
            }
            for i in items
        ]})
    except Exception as e:
        print(f"Failed to list actions: {e}")
        return _response(500, {"error": "Failed to load actions."})


def _handle_update_action(event: dict) -> dict:
    user = _extract_user(event)
    if not user:
        return _response(401, {"error": "Sign in required."})
    path = _route_path(event)
    action_id = path.split("/")[-1]
    try:
        raw = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            import base64
            raw = base64.b64decode(raw).decode("utf-8")
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return _response(400, {"error": "Invalid JSON body."})
    new_status = data.get("status")
    if new_status not in ("pending", "completed"):
        return _response(400, {"error": "Status must be 'pending' or 'completed'."})
    table = get_actions_table()
    if not table:
        return _response(500, {"error": "Actions not configured."})
    now = int(time.time())
    table.update_item(
        Key={"user_id": user["user_id"], "action_id": action_id},
        UpdateExpression="SET #s = :s, completed_at = :ca",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={
            ":s": new_status,
            ":ca": now if new_status == "completed" else 0,
        },
    )
    # Inject completion into memory so the coach knows
    if new_status == "completed":
        try:
            resp = table.get_item(Key={"user_id": user["user_id"], "action_id": action_id})
            action_text = resp.get("Item", {}).get("text", "")
            if action_text:
                # Sanitize action text: strip control chars, limit length
                safe_text = action_text[:200].replace('\n', ' ').replace('\r', ' ')
                mem = memory.load_memory(user["user_id"])
                # Use assistant role so user text is never marked as system
                mem["current_session"].append({
                    "role": "assistant",
                    "content": f"(You previously gave the user this action to complete, and they just marked it done: {safe_text})"
                })
                memory.save_memory(user["user_id"], mem["current_session"])
        except Exception as e:
            print(f"Failed to inject action completion into memory: {e}")
    return _response(200, {"action_id": action_id, "status": new_status})


def _handle_delete_action(event: dict) -> dict:
    user = _extract_user(event)
    if not user:
        return _response(401, {"error": "Sign in required."})
    path = _route_path(event)
    action_id = path.split("/")[-1]
    table = get_actions_table()
    if not table:
        return _response(500, {"error": "Actions not configured."})
    try:
        table.delete_item(Key={"user_id": user["user_id"], "action_id": action_id})
    except Exception as e:
        print(f"Failed to delete action: {e}")
        return _response(500, {"error": "Failed to delete action."})
    return _response(200, {"deleted": True})


# ---------- Usage ----------

def _handle_usage(event: dict) -> dict:
    user = _extract_user(event)
    if not user:
        return _response(401, {"error": "Sign in required."})
    table = get_usage_table()
    if not table:
        return _response(200, {"usage": [], "totals": {}})
    try:
        resp = table.query(
            KeyConditionExpression="user_id = :uid",
            ExpressionAttributeValues={":uid": user["user_id"]},
            ScanIndexForward=False,
        )
        items = resp.get("Items", [])

        total_input = 0
        total_output = 0
        total_cost = 0.0
        total_calls = 0
        days = []
        for item in items[:90]:  # last 90 days max
            it = int(item.get("input_tokens", 0))
            ot = int(item.get("output_tokens", 0))
            cost = float(item.get("estimated_cost_usd", 0))
            calls = int(item.get("num_calls", 0))
            total_input += it
            total_output += ot
            total_cost += cost
            total_calls += calls
            days.append({
                "date": item["date"],
                "input_tokens": it,
                "output_tokens": ot,
                "estimated_cost_usd": round(cost, 6),
                "num_calls": calls,
            })

        return _response(200, {
            "usage": days,
            "totals": {
                "input_tokens": total_input,
                "output_tokens": total_output,
                "estimated_cost_usd": round(total_cost, 4),
                "num_calls": total_calls,
            },
        })
    except Exception as e:
        print(f"Failed to get usage: {e}")
        return _response(500, {"error": "Failed to load usage."})


# ---------- Onboarding ----------

MAX_NAME_LEN = 50
MAX_FREE_TEXT_LEN = 1000


def _strip_controls(s: str) -> str:
    return "".join(ch for ch in s if ch in ("\n", "\t") or ord(ch) >= 0x20)


def _handle_onboard(event: dict) -> dict:
    user = _extract_user(event)
    if not user:
        return _response(401, {"error": "Sign in required."})

    mem = memory.load_memory(user["user_id"])
    if mem.get("onboarding", {}).get("completed"):
        return _response(409, {"error": "Onboarding already completed."})

    try:
        raw = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            import base64
            raw = base64.b64decode(raw).decode("utf-8")
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return _response(400, {"error": "Invalid JSON body."})

    name = _strip_controls(str(data.get("name", "")).replace("\n", " ").replace("\t", " ")).strip()
    if not name:
        return _response(400, {"error": "Please tell us your name."})
    if len(name) > MAX_NAME_LEN:
        return _response(400, {"error": f"Name must be {MAX_NAME_LEN} characters or fewer."})

    situation = _strip_controls(str(data.get("situation", ""))).strip()
    if not situation:
        return _response(400, {"error": "Please describe your dating situation."})
    if len(situation) > MAX_FREE_TEXT_LEN:
        return _response(400, {"error": f"Situation must be {MAX_FREE_TEXT_LEN} characters or fewer."})

    frustration = _strip_controls(str(data.get("frustration", ""))).strip()
    if not frustration:
        return _response(400, {"error": "Please describe what's frustrating you."})
    if len(frustration) > MAX_FREE_TEXT_LEN:
        return _response(400, {"error": f"Frustration must be {MAX_FREE_TEXT_LEN} characters or fewer."})

    table = memory._get_memory_table()
    if not table:
        return _response(500, {"error": "Storage not configured."})

    now = int(time.time())
    onboarding = {
        "completed": True,
        "name": name,
        "situation": situation,
        "frustration": frustration,
        "completed_at": now,
    }

    try:
        table.update_item(
            Key={"user_id": user["user_id"]},
            UpdateExpression="SET onboarding = :ob, joined_at = if_not_exists(joined_at, :ja)",
            ExpressionAttributeValues={":ob": onboarding, ":ja": now},
        )
    except Exception as e:
        print(f"Failed to save onboarding: {e}")
        return _response(500, {"error": "Failed to save onboarding."})

    opening_payload = None
    try:
        coach = get_coach()
        opening = coach.generate_opening_message(onboarding)
        if opening and opening.get("content"):
            current_session = list(mem.get("current_session") or [])
            current_session.append({"role": "assistant", "content": opening["content"]})
            memory.save_memory(user["user_id"], current_session)
            opening_payload = {
                "content": opening["content"],
                "suggestions": opening.get("suggestions") or [],
            }
    except Exception as e:
        print(f"[onboard] opening_message_error: {e}")

    return _response(200, {"onboarding": onboarding, "opening": opening_payload})


def _handle_get_profile(event: dict) -> dict:
    user = _extract_user(event)
    if not user:
        return _response(401, {"error": "Sign in required."})

    mem = memory.load_memory(user["user_id"])
    onboarding = mem.get("onboarding", {"completed": False})
    messages = [
        {"role": m.get("role"), "content": m.get("content", "")}
        for m in (mem.get("current_session") or [])
        if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)
    ]

    return _response(200, {
        "email": user["email"],
        "onboarding": onboarding,
        "messages": messages,
    })


# ---------- Profile snapshot ----------

PROFILE_SNAPSHOT_PROMPT = """You are generating a coaching profile snapshot for a dating coach app.

Given all available data about this user, generate a JSON profile with these sections:

{{
  "header": {{
    "field_report_count": <int>,
    "weeks_since_joining": <int>
  }},
  "where_you_are": "<2-3 sentences in second person, direct tone, specific to their patterns>",
  "whats_working": ["<strength tag>", ...],
  "sticking_points": [
    {{"title": "<name>", "description": "<1-2 sentences>", "frequency": <count of field reports showing this>}}
  ],
  "progression": [
    {{"skill": "<name>", "level": "<one of: mostly_gone, in_progress, just_starting>", "label": "<short description>"}}
  ],
  "context": {{
    "dating_context": "<from onboarding>",
    "goal": "<from onboarding>",
    "most_active_environment": "<inferred from field reports>",
    "member_since": "<from first_seen or onboarding date>"
  }},
  "focus_next": "<1-2 sentence observation connecting to most pressing sticking point>"
}}

Rules:
- Only include sticking_points that actually appear in field reports. Max 3, ordered by frequency.
- Only include progression skills revealed by the data. Don't force entries.
- whats_working should be 3-5 tags inferred from positive patterns.
- Write like a coach, not a dashboard. Second person, direct.
- If data is sparse, keep sections short rather than inventing.

Return ONLY the JSON object."""


def _handle_profile_snapshot(event: dict) -> dict:
    user = _extract_user(event)
    if not user:
        return _response(401, {"error": "Sign in required."})

    user_id = user["user_id"]

    # Check cache
    mem = memory.load_memory(user_id)
    cached = mem.get("profile_cache", {})
    if cached.get("generated_at"):
        age = int(time.time()) - int(cached["generated_at"])
        if age < 86400:  # 24 hours
            return _response(200, {"profile": cached["data"], "cached": True})

    # Compute hard facts server-side
    now = int(time.time())
    onboarding = mem.get("onboarding", {})
    joined_at = mem.get("joined_at", 0) or int(onboarding.get("completed_at", 0)) or now
    weeks_since_joining = max(0, (now - joined_at) // (7 * 86400))

    reports = []
    try:
        fr_table = get_field_reports_table()
        if fr_table:
            resp = fr_table.query(
                KeyConditionExpression="user_id = :uid",
                ExpressionAttributeValues={":uid": user_id},
            )
            reports = resp.get("Items", [])
    except Exception as e:
        print(f"Failed to load field reports for profile: {e}")

    # Gather all user data
    user_data_parts = [
        f"PRE-COMPUTED FACTS (use these exactly, do not recalculate):\n"
        f"- field_report_count: {len(reports)}\n"
        f"- weeks_since_joining: {weeks_since_joining}"
    ]

    # Onboarding
    if onboarding.get("completed"):
        user_data_parts.append(f"ONBOARDING:\n{json.dumps(onboarding, default=str)}")

    # User context
    user_context = mem.get("user_context", [])
    if user_context:
        user_data_parts.append("USER CONTEXT FACTS:\n" + "\n".join(f"- {f}" for f in user_context))

    # Field reports (already loaded above)
    if reports:
        user_data_parts.append(f"FIELD REPORTS ({len(reports)} total):")
        for r in reports[:20]:
            user_data_parts.append(json.dumps({
                "interaction_type": r.get("interaction_type", ""),
                "what_worked": r.get("what_worked", ""),
                "what_didnt": r.get("what_didnt", ""),
                "user_energy": r.get("user_energy", ""),
                "failure_node": r.get("failure_node", {}),
                "created_at": int(r.get("created_at", 0)),
            }, default=str))

    # Actions
    try:
        actions_table = get_actions_table()
        if actions_table:
            resp = actions_table.query(
                KeyConditionExpression="user_id = :uid",
                ExpressionAttributeValues={":uid": user_id},
            )
            actions = resp.get("Items", [])
            if actions:
                user_data_parts.append(f"ACTIONS ({len(actions)} total):")
                for a in actions:
                    user_data_parts.append(f"- [{a.get('status', '')}] {a.get('text', '')}")
    except Exception as e:
        print(f"Failed to load actions for profile: {e}")

    if not user_data_parts:
        return _response(200, {"profile": None, "reason": "No data available yet."})

    # Generate with Claude
    try:
        from backend.coach import _call_llm, _create_client, _parse_json
        llm_client = _create_client()
        result = _call_llm(
            llm_client,
            system=PROFILE_SNAPSHOT_PROMPT,
            messages=[{"role": "user", "content": "\n\n".join(user_data_parts)}],
            max_tokens=2048,
        )

        profile_data = _parse_json(result["text"])

        # Cache it
        try:
            table = memory._get_memory_table()
            if table:
                table.update_item(
                    Key={"user_id": user_id},
                    UpdateExpression="SET profile_cache = :pc",
                    ExpressionAttributeValues={":pc": {
                        "data": profile_data,
                        "generated_at": int(time.time()),
                    }},
                )
        except Exception as e:
            print(f"Failed to cache profile: {e}")

        return _response(200, {"profile": profile_data, "cached": False})

    except Exception as e:
        print(f"Failed to generate profile snapshot: {e}")
        return _response(500, {"error": "Failed to generate profile."})


# ---------- Suggestions (blank-chat starter chips) ----------

def _handle_suggestions(event: dict) -> dict:
    """Generate 3 conversation-starter chips for the empty-chat screen.

    Returns 200 in all non-auth cases. Three response shapes:
      - {"suggestions": ["...", "...", "..."]}        — generated
      - {"suggestions": []}                            — legitimate empty (no user data)
      - {"suggestions": [], "error": True}             — generation failed (toast on FE)
    """
    user = _extract_user(event)
    if not user:
        return _response(401, {"error": "Sign in required."})

    user_id = user["user_id"]
    mem = memory.load_memory(user_id)
    onboarding = mem.get("onboarding", {})
    user_context = mem.get("user_context", [])

    reports = []
    try:
        fr_table = get_field_reports_table()
        if fr_table:
            resp = fr_table.query(
                KeyConditionExpression="user_id = :uid",
                ExpressionAttributeValues={":uid": user_id},
            )
            reports = resp.get("Items", [])
            reports.sort(key=lambda r: int(r.get("created_at", 0)), reverse=True)
            reports = reports[:10]
    except Exception as e:
        print(f"Failed to load field reports for suggestions: {e}")

    has_data = bool(onboarding.get("completed")) or bool(user_context) or bool(reports)
    if not has_data:
        return _response(200, {"suggestions": []})

    user_data_parts = []
    if onboarding.get("completed"):
        user_data_parts.append(f"ONBOARDING:\n{json.dumps(onboarding, default=str)}")
    if user_context:
        user_data_parts.append("KNOWN USER FACTS:\n" + "\n".join(f"- {f}" for f in user_context))
    if reports:
        themes = []
        for r in reports:
            themes.append(json.dumps({
                "interaction_type": r.get("interaction_type", ""),
                "what_worked": r.get("what_worked", ""),
                "user_energy": r.get("user_energy", ""),
                "issues": [i.get("label", "") for i in r.get("issues", [])][:5],
            }, default=str))
        user_data_parts.append(f"RECENT FIELD REPORTS ({len(reports)}):\n" + "\n".join(themes))

    try:
        from backend.coach import _create_client, _parse_json, BLANK_SUGGESTIONS_SYSTEM, _validate_suggestions
        llm_client = _create_client()
        result = _call_llm(
            llm_client,
            system=BLANK_SUGGESTIONS_SYSTEM,
            messages=[{"role": "user", "content": "\n\n".join(user_data_parts)}],
            max_tokens=256,
        )
        data = _parse_json(result["text"])
        raw = data.get("suggestions", [])
        if not isinstance(raw, list):
            return _response(200, {"suggestions": [], "error": True})
        cleaned = _validate_suggestions(raw)
        if raw and not cleaned:
            return _response(200, {"suggestions": [], "error": True})
        return _response(200, {"suggestions": cleaned})
    except Exception as e:
        print(f"Failed to generate blank suggestions: {e}")
        return _response(200, {"suggestions": [], "error": True})


# ---------- Ping (anonymous session tracking) ----------

def _handle_ping(event: dict) -> dict:
    """Lightweight endpoint for session tracking. No auth required."""
    try:
        raw = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            import base64
            raw = base64.b64decode(raw).decode("utf-8")
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        data = {}

    visitor_id = data.get("visitor_id")
    source = data.get("source", "")
    referrer = data.get("referrer", "")

    visitor_id = analytics.get_or_create_visitor_id(visitor_id)
    result = analytics.track_session(visitor_id, source=source, referrer=referrer)

    return _response(200, {"visitor_id": result["visitor_id"]})


# ---------- Report ----------

def _handle_report(event: dict) -> dict:
    user = _extract_user(event)
    if not user:
        return _response(401, {"error": "Sign in required."})
    try:
        raw = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            import base64 as b64
            raw = b64.b64decode(raw).decode("utf-8")
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return _response(400, {"error": "Invalid JSON body."})

    reason = data.get("reason", "").strip()[:1000]
    conversation = data.get("conversation", [])

    if not REPORTS_TABLE:
        return _response(500, {"error": "Reports not configured."})

    try:
        import uuid
        now = int(time.time())
        ttl = now + 7 * 86400  # 7 days

        table = _get_ddb_resource().Table(REPORTS_TABLE)
        table.put_item(Item={
            "report_id": str(uuid.uuid4()),
            "user_id": user["user_id"],
            "email": user.get("email", ""),
            "reason": reason,
            "conversation": conversation,
            "created_at": now,
            "expires_at": ttl,
        })
    except Exception as e:
        print(f"Failed to save report: {e}")
        return _response(500, {"error": "Failed to save report."})

    return _response(200, {"reported": True})


# ---------- Account reset ----------

def _handle_account_reset(event: dict) -> dict:
    user = _extract_user(event)
    if not user:
        return _response(401, {"error": "Sign in required."})
    user_id = user["user_id"]

    # Delete memory
    try:
        mem_table = _get_ddb_resource().Table(MEMORY_TABLE) if MEMORY_TABLE else None
        if mem_table:
            mem_table.delete_item(Key={"user_id": user_id})
    except Exception as e:
        print(f"Failed to delete memory: {e}")

    # Delete all conversations
    try:
        conv_table = get_conv_table()
        if conv_table:
            resp = conv_table.query(
                KeyConditionExpression="user_id = :uid",
                ExpressionAttributeValues={":uid": user_id},
                ProjectionExpression="user_id, conversation_id",
            )
            with conv_table.batch_writer() as batch:
                for item in resp.get("Items", []):
                    batch.delete_item(Key={"user_id": item["user_id"], "conversation_id": item["conversation_id"]})
    except Exception as e:
        print(f"Failed to delete conversations: {e}")

    # Delete all actions
    try:
        actions_table = get_actions_table()
        if actions_table:
            resp = actions_table.query(
                KeyConditionExpression="user_id = :uid",
                ExpressionAttributeValues={":uid": user_id},
                ProjectionExpression="user_id, action_id",
            )
            with actions_table.batch_writer() as batch:
                for item in resp.get("Items", []):
                    batch.delete_item(Key={"user_id": item["user_id"], "action_id": item["action_id"]})
    except Exception as e:
        print(f"Failed to delete actions: {e}")

    # Delete all field reports
    try:
        fr_table = get_field_reports_table()
        if fr_table:
            resp = fr_table.query(
                KeyConditionExpression="user_id = :uid",
                ExpressionAttributeValues={":uid": user_id},
                ProjectionExpression="user_id, field_report_id",
            )
            with fr_table.batch_writer() as batch:
                for item in resp.get("Items", []):
                    batch.delete_item(Key={"user_id": item["user_id"], "field_report_id": item["field_report_id"]})
    except Exception as e:
        print(f"Failed to delete field reports: {e}")

    # Delete rate limit entry
    try:
        rate_table = get_rate_table()
        if rate_table:
            rate_table.delete_item(Key={"pk": user_id})
    except Exception as e:
        print(f"Failed to delete rate limit: {e}")

    # Delete usage data
    try:
        usage_table = get_usage_table()
        if usage_table:
            resp = usage_table.query(
                KeyConditionExpression="user_id = :uid",
                ExpressionAttributeValues={":uid": user_id},
                ProjectionExpression="user_id, #d",
                ExpressionAttributeNames={"#d": "date"},
            )
            with usage_table.batch_writer() as batch:
                for item in resp.get("Items", []):
                    batch.delete_item(Key={"user_id": item["user_id"], "date": item["date"]})
    except Exception as e:
        print(f"Failed to delete usage: {e}")

    return _response(200, {"reset": True})


# ---------- Entry point ----------

def handler(event: dict, context: Any) -> dict:
    method = _route_method(event)
    path = _route_path(event)

    if method == "OPTIONS":
        return _response(204, {})

    if path.endswith("/api/chat") and method == "POST":
        return _handle_chat(event)
    elif path.endswith("/api/conversations") and method == "GET":
        return _handle_list_conversations(event)
    elif "/api/conversations/" in path and method == "GET":
        return _handle_get_conversation(event)
    elif path.endswith("/api/actions") and method == "GET":
        return _handle_list_actions(event)
    elif path.endswith("/api/actions") and method == "POST":
        return _handle_create_action(event)
    elif "/api/actions/" in path and method == "PATCH":
        return _handle_update_action(event)
    elif "/api/actions/" in path and method == "DELETE":
        return _handle_delete_action(event)
    elif path.endswith("/api/onboard") and method == "POST":
        return _handle_onboard(event)
    elif path.endswith("/api/profile/snapshot") and method == "GET":
        return _handle_profile_snapshot(event)
    elif path.endswith("/api/profile") and method == "GET":
        return _handle_get_profile(event)
    elif path.endswith("/api/suggestions") and method == "GET":
        return _handle_suggestions(event)
    elif path.endswith("/api/ping") and method == "POST":
        return _handle_ping(event)
    elif path.endswith("/api/usage") and method == "GET":
        return _handle_usage(event)
    elif path.endswith("/api/report") and method == "POST":
        return _handle_report(event)
    elif path.endswith("/api/account/reset") and method == "POST":
        return _handle_account_reset(event)
    else:
        return _response(404, {"error": "Not found."})
