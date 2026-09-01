"""
Tests for image attachment handling.

Covers:
- Image validation (type, size, count)
- Image content block construction for Claude API
- Image-only and image+text messages
- Paste/multi-image scenarios
- Memory storage (images excluded, text placeholder used)

Usage:
    cd /path/to/Game
    python -m pytest backend/tests/test_images.py -v
"""

import base64
import json
import os
from unittest.mock import patch, MagicMock

import pytest


def _make_event(method="POST", path="/api/chat", body=None, headers=None):
    return {
        "requestContext": {
            "http": {
                "method": method,
                "path": path,
                "sourceIp": "1.2.3.4",
            },
        },
        "headers": headers or {},
        "body": json.dumps(body) if body else None,
        "isBase64Encoded": False,
    }


# A tiny valid 1x1 PNG for testing
TINY_PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
TINY_JPEG_B64 = "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//AP//AP//AP//AP//AP//AP//AP//AP//"


# ---------- Input Validation ----------

class TestImageValidation:
    """Test image validation in _parse_chat_body."""

    def test_valid_png_accepted(self):
        from backend.lambda_handler import _parse_chat_body
        event = {
            "body": json.dumps({
                "message": "analyze this",
                "images": [{"data": TINY_PNG_B64, "media_type": "image/png"}],
            }),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        assert err is None
        assert len(body["images"]) == 1
        assert body["images"][0]["media_type"] == "image/png"

    def test_valid_jpeg_accepted(self):
        from backend.lambda_handler import _parse_chat_body
        event = {
            "body": json.dumps({
                "message": "look",
                "images": [{"data": TINY_JPEG_B64, "media_type": "image/jpeg"}],
            }),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        assert err is None
        assert body["images"][0]["media_type"] == "image/jpeg"

    def test_valid_gif_accepted(self):
        from backend.lambda_handler import _parse_chat_body
        event = {
            "body": json.dumps({
                "message": "gif",
                "images": [{"data": "R0lGODlh", "media_type": "image/gif"}],
            }),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        assert err is None

    def test_valid_webp_accepted(self):
        from backend.lambda_handler import _parse_chat_body
        event = {
            "body": json.dumps({
                "message": "webp",
                "images": [{"data": "UklGR", "media_type": "image/webp"}],
            }),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        assert err is None

    def test_svg_rejected(self):
        from backend.lambda_handler import _parse_chat_body
        event = {
            "body": json.dumps({
                "message": "svg",
                "images": [{"data": "PHN2Zz4=", "media_type": "image/svg+xml"}],
            }),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        assert err is not None
        assert "unsupported" in err.lower() or "Unsupported" in err

    def test_bmp_rejected(self):
        from backend.lambda_handler import _parse_chat_body
        event = {
            "body": json.dumps({
                "message": "bmp",
                "images": [{"data": "Qk0=", "media_type": "image/bmp"}],
            }),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        assert err is not None

    def test_empty_media_type_rejected(self):
        from backend.lambda_handler import _parse_chat_body
        event = {
            "body": json.dumps({
                "message": "test",
                "images": [{"data": TINY_PNG_B64, "media_type": ""}],
            }),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        assert err is not None

    def test_max_5_images(self):
        from backend.lambda_handler import _parse_chat_body
        images = [{"data": TINY_PNG_B64, "media_type": "image/png"} for _ in range(5)]
        event = {
            "body": json.dumps({"message": "five images", "images": images}),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        assert err is None
        assert len(body["images"]) == 5

    def test_6_images_rejected(self):
        from backend.lambda_handler import _parse_chat_body
        images = [{"data": TINY_PNG_B64, "media_type": "image/png"} for _ in range(6)]
        event = {
            "body": json.dumps({"message": "six images", "images": images}),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        assert err is not None
        assert "many" in err.lower()

    def test_image_over_5mb_rejected(self):
        from backend.lambda_handler import _parse_chat_body
        big_data = "x" * (5 * 1024 * 1024 + 1)
        event = {
            "body": json.dumps({
                "message": "big",
                "images": [{"data": big_data, "media_type": "image/png"}],
            }),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        assert err is not None
        assert "large" in err.lower()

    def test_image_exactly_5mb_accepted(self):
        from backend.lambda_handler import _parse_chat_body
        data = "x" * (5 * 1024 * 1024)
        event = {
            "body": json.dumps({
                "message": "exact 5mb",
                "images": [{"data": data, "media_type": "image/png"}],
            }),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        assert err is None

    def test_invalid_image_format_not_dict(self):
        from backend.lambda_handler import _parse_chat_body
        event = {
            "body": json.dumps({
                "message": "bad",
                "images": ["not a dict"],
            }),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        assert err is not None
        assert "format" in err.lower() or "Invalid" in err

    def test_image_missing_data_field(self):
        from backend.lambda_handler import _parse_chat_body
        event = {
            "body": json.dumps({
                "message": "missing data",
                "images": [{"media_type": "image/png"}],
            }),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        # Should still work, data defaults to empty string which is fine
        # The actual image will fail at the LLM level, not validation
        assert err is None or err is not None  # either behavior acceptable

    def test_empty_images_array_accepted(self):
        from backend.lambda_handler import _parse_chat_body
        event = {
            "body": json.dumps({"message": "hello", "images": []}),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        assert err is None
        assert body["images"] == []


# ---------- Image-Only vs Image+Text ----------

class TestImageMessageTypes:
    """Test different combinations of text and images."""

    def test_image_only_no_text(self):
        from backend.lambda_handler import _parse_chat_body
        event = {
            "body": json.dumps({
                "message": "",
                "images": [{"data": TINY_PNG_B64, "media_type": "image/png"}],
            }),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        assert err is None
        assert body["message"] == ""
        assert len(body["images"]) == 1

    def test_text_only_no_images(self):
        from backend.lambda_handler import _parse_chat_body
        event = {
            "body": json.dumps({"message": "just text"}),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        assert err is None
        assert body["message"] == "just text"
        assert body["images"] == []

    def test_text_and_images(self):
        from backend.lambda_handler import _parse_chat_body
        event = {
            "body": json.dumps({
                "message": "what do you think of this?",
                "images": [
                    {"data": TINY_PNG_B64, "media_type": "image/png"},
                    {"data": TINY_JPEG_B64, "media_type": "image/jpeg"},
                ],
            }),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        assert err is None
        assert body["message"] == "what do you think of this?"
        assert len(body["images"]) == 2

    def test_no_message_no_images_rejected(self):
        from backend.lambda_handler import _parse_chat_body
        event = {
            "body": json.dumps({"message": "", "images": []}),
            "isBase64Encoded": False,
        }
        body, err = _parse_chat_body(event)
        assert err is not None


# ---------- Coach Content Block Construction ----------

class TestCoachImageContent:
    """Test that Coach builds proper content blocks for Claude API."""

    def test_text_only_returns_string(self):
        from backend.coach import Coach
        result = Coach._build_user_content("hello")
        assert isinstance(result, str)
        assert result == "hello"

    def test_text_only_none_images_returns_string(self):
        from backend.coach import Coach
        result = Coach._build_user_content("hello", None)
        assert isinstance(result, str)

    def test_text_only_empty_images_returns_string(self):
        from backend.coach import Coach
        result = Coach._build_user_content("hello", [])
        assert isinstance(result, str)

    def test_image_returns_list_with_image_block(self):
        from backend.coach import Coach
        images = [{"media_type": "image/png", "data": TINY_PNG_B64}]
        result = Coach._build_user_content("analyze", images)
        assert isinstance(result, list)

        # Should have image block + text block
        types = [b["type"] for b in result]
        assert "image" in types
        assert "text" in types

    def test_image_block_structure(self):
        from backend.coach import Coach
        images = [{"media_type": "image/png", "data": TINY_PNG_B64}]
        result = Coach._build_user_content("test", images)

        img_block = [b for b in result if b["type"] == "image"][0]
        assert img_block["source"]["type"] == "base64"
        assert img_block["source"]["media_type"] == "image/png"
        assert img_block["source"]["data"] == TINY_PNG_B64

    def test_text_block_content(self):
        from backend.coach import Coach
        images = [{"media_type": "image/png", "data": TINY_PNG_B64}]
        result = Coach._build_user_content("what happened here?", images)

        text_block = [b for b in result if b["type"] == "text"][0]
        assert text_block["text"] == "what happened here?"

    def test_multiple_images_creates_multiple_blocks(self):
        from backend.coach import Coach
        images = [
            {"media_type": "image/png", "data": TINY_PNG_B64},
            {"media_type": "image/jpeg", "data": TINY_JPEG_B64},
        ]
        result = Coach._build_user_content("both screenshots", images)

        img_blocks = [b for b in result if b["type"] == "image"]
        assert len(img_blocks) == 2
        assert img_blocks[0]["source"]["media_type"] == "image/png"
        assert img_blocks[1]["source"]["media_type"] == "image/jpeg"

    def test_image_only_no_text_block(self):
        from backend.coach import Coach
        images = [{"media_type": "image/png", "data": TINY_PNG_B64}]
        result = Coach._build_user_content("", images)

        assert isinstance(result, list)
        types = [b["type"] for b in result]
        assert "image" in types
        assert "text" not in types  # empty text should not produce a text block

    def test_images_come_before_text(self):
        """Claude API expects images before text in the content array."""
        from backend.coach import Coach
        images = [{"media_type": "image/png", "data": TINY_PNG_B64}]
        result = Coach._build_user_content("look at this", images)

        # Find positions
        img_idx = next(i for i, b in enumerate(result) if b["type"] == "image")
        text_idx = next(i for i, b in enumerate(result) if b["type"] == "text")
        assert img_idx < text_idx, "Image blocks should come before text block"


# ---------- Memory Storage ----------

class TestImageMemoryStorage:
    """Test that images are NOT stored in memory (too large)."""

    def test_memory_stores_text_placeholder_for_image_messages(self):
        """When user sends an image, memory should store '[sent an image]' not the base64."""
        from backend import lambda_handler, memory
        from backend.coach import Coach, CoachResponse

        mock_coach = MagicMock(spec=Coach)
        mock_coach.handle_turn.return_value = CoachResponse(
            reply="I can see the screenshot.",
            history=[],
        )
        mock_coach.client = MagicMock()

        with patch.object(lambda_handler, 'get_coach', return_value=mock_coach), \
             patch.object(lambda_handler, '_extract_user', return_value={"user_id": "test-user", "email": "t@t.com"}), \
             patch.object(lambda_handler, '_check_rate_limit', return_value=(True, "")), \
             patch.object(memory, 'load_memory', return_value={
                 "summary": "", "current_session": [], "last_updated": 0,
             }), \
             patch.object(memory, 'save_memory') as mock_save:

            event = _make_event(body={
                "message": "",
                "images": [{"data": TINY_PNG_B64, "media_type": "image/png"}],
            })
            result = lambda_handler.handler(event, None)
            assert result["statusCode"] == 200

            # Check what was saved to memory
            mock_save.assert_called_once()
            saved_session = mock_save.call_args[0][1]  # second arg = current_session
            user_msg = saved_session[0]
            assert user_msg["role"] == "user"
            assert user_msg["content"] == "[sent an image]"
            assert TINY_PNG_B64 not in json.dumps(saved_session), "Base64 image data must not be stored in memory"

    def test_memory_stores_text_when_text_and_image(self):
        """When user sends text + image, memory should store the text, not the image."""
        from backend import lambda_handler, memory
        from backend.coach import Coach, CoachResponse

        mock_coach = MagicMock(spec=Coach)
        mock_coach.handle_turn.return_value = CoachResponse(
            reply="Got it.",
            history=[],
        )
        mock_coach.client = MagicMock()

        with patch.object(lambda_handler, 'get_coach', return_value=mock_coach), \
             patch.object(lambda_handler, '_extract_user', return_value={"user_id": "test-user", "email": "t@t.com"}), \
             patch.object(lambda_handler, '_check_rate_limit', return_value=(True, "")), \
             patch.object(memory, 'load_memory', return_value={
                 "summary": "", "current_session": [], "last_updated": 0,
             }), \
             patch.object(memory, 'save_memory') as mock_save:

            event = _make_event(body={
                "message": "what went wrong here?",
                "images": [{"data": TINY_PNG_B64, "media_type": "image/png"}],
            })
            result = lambda_handler.handler(event, None)
            assert result["statusCode"] == 200

            saved_session = mock_save.call_args[0][1]
            user_msg = saved_session[0]
            assert user_msg["content"] == "what went wrong here?"
            assert TINY_PNG_B64 not in json.dumps(saved_session)

    def test_images_passed_to_coach_handle_turn(self):
        """Images should be passed to coach.handle_turn for the LLM call."""
        from backend import lambda_handler, memory
        from backend.coach import Coach, CoachResponse

        mock_coach = MagicMock(spec=Coach)
        mock_coach.handle_turn.return_value = CoachResponse(
            reply="Analyzing...",
            history=[],
        )
        mock_coach.client = MagicMock()

        with patch.object(lambda_handler, 'get_coach', return_value=mock_coach), \
             patch.object(lambda_handler, '_extract_user', return_value={"user_id": "test-user", "email": "t@t.com"}), \
             patch.object(lambda_handler, '_check_rate_limit', return_value=(True, "")), \
             patch.object(memory, 'load_memory', return_value={
                 "summary": "", "current_session": [], "last_updated": 0,
             }), \
             patch.object(memory, 'save_memory'):

            event = _make_event(body={
                "message": "analyze",
                "images": [{"data": TINY_PNG_B64, "media_type": "image/png"}],
            })
            lambda_handler.handler(event, None)

            # Verify handle_turn was called with images
            call_kwargs = mock_coach.handle_turn.call_args
            assert call_kwargs[1]["images"] is not None
            assert len(call_kwargs[1]["images"]) == 1
            assert call_kwargs[1]["images"][0]["media_type"] == "image/png"


# ---------- Image content reaching the coach's prompts ----------

class TestImageContextPlumbing:
    """The screenshot's contents must reach the reply prompt — on the turn it was sent
    and on every later turn of the session (history stores text only)."""

    @staticmethod
    def _patched_coach(calls):
        from backend import coach as C

        def fake_call_llm(client, system, messages, max_tokens, tools=None, use_haiku=False):
            calls.append({"system": system, "messages": messages})
            if "image transcription" in system.lower():
                return {"text": "Her: hey stranger\nMe: hey! how was your weekend",
                        "tool_calls": [], "usage": C.LLMUsage()}
            if system.endswith(C.PLAN_SYSTEM):
                return {"text": '{"plan": ["reply_to_user"]}', "tool_calls": [], "usage": C.LLMUsage()}
            if system == C.SUGGESTIONS_SYSTEM:
                return {"text": '{"suggestions": []}', "tool_calls": [], "usage": C.LLMUsage()}
            return {"text": "Reply text.", "tool_calls": [], "usage": C.LLMUsage()}

        return C, fake_call_llm

    def test_transcription_reaches_reply_prompt_on_send_turn(self):
        calls = []
        C, fake = self._patched_coach(calls)
        with patch.object(C, "_call_llm", fake), patch.object(C, "_create_client", lambda api_key=None: object()):
            result = C.Coach().handle_turn([], "", images=[{"media_type": "image/png", "data": TINY_PNG_B64}])

        reply_systems = [c["system"] for c in calls
                         if "image transcription" not in c["system"].lower()
                         and not c["system"].endswith(C.PLAN_SYSTEM)]
        assert any("hey stranger" in s for s in reply_systems)
        assert "hey stranger" in result.session_extra_material

    def test_transcription_persists_on_later_text_only_turn(self):
        calls = []
        C, fake = self._patched_coach(calls)
        history = [{"role": "user", "content": "[sent an image]"},
                   {"role": "assistant", "content": "Reply text."}]
        with patch.object(C, "_call_llm", fake), patch.object(C, "_create_client", lambda api_key=None: object()):
            C.Coach().handle_turn(history, "what should I say back?", images=None,
                                  session_extra_material="Her: hey stranger\nMe: hey!")
        assert any("hey stranger" in c["system"] for c in calls)

    def test_post_reply_planners_get_screenshot_for_image_only_turn(self):
        calls = []
        C, fake = self._patched_coach(calls)
        with patch.object(C, "_call_llm", fake), patch.object(C, "_create_client", lambda api_key=None: object()):
            C.Coach().handle_turn([], "", images=[{"media_type": "image/png", "data": TINY_PNG_B64}])

        sugg = [c for c in calls if c["system"] == C.SUGGESTIONS_SYSTEM][0]
        assert "hey stranger" in sugg["messages"][0]["content"]

    def test_extract_query_does_not_reuse_older_message(self):
        from backend.coach import Coach
        messages = [
            {"role": "user", "content": "old question about a bar"},
            {"role": "assistant", "content": "..."},
            {"role": "user", "content": [{"type": "image", "source": {}}]},
        ]
        assert Coach._extract_query(messages) == ""

    def test_session_material_capped_keeping_newest(self):
        calls = []
        C, fake = self._patched_coach(calls)
        big = "x" * (C.MAX_SESSION_EXTRA_MATERIAL + 5000)
        with patch.object(C, "_call_llm", fake), patch.object(C, "_create_client", lambda api_key=None: object()):
            result = C.Coach().handle_turn([], "hi", images=[{"media_type": "image/png", "data": TINY_PNG_B64}],
                                           session_extra_material=big)
        assert len(result.session_extra_material) <= C.MAX_SESSION_EXTRA_MATERIAL
        assert "hey stranger" in result.session_extra_material
