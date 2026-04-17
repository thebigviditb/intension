"""
Core coach logic: stateless, reusable from CLI, Lambda, or any other frontend.

Main entry point: handle_turn(history, user_message) -> CoachResponse

The handler takes conversation history and a new user message, runs the
route/disambiguate/respond pipeline once, and returns the reply plus
updated history. The caller is responsible for persisting history.

Supports two backends:
  - Anthropic API (default, for local dev): set ANTHROPIC_API_KEY
  - AWS Bedrock (for Lambda): set USE_BEDROCK=true
"""

import json
import os
from dataclasses import dataclass
from typing import Literal

DEFAULT_DATA_DIR = os.environ.get("COACH_DATA_DIR", "data")
DATA_BUCKET = os.environ.get("DATA_BUCKET", "")
USE_BEDROCK = os.environ.get("USE_BEDROCK", "").lower() in ("true", "1", "yes")

# Bedrock uses a different model ID format
MODEL_ANTHROPIC = "claude-sonnet-4-20250514"
MODEL_BEDROCK = "global.anthropic.claude-sonnet-4-20250514-v1:0"

ROUTE_SYSTEM = """You are a diagnostic routing system for an AI dating coach.

You will receive the user's conversation so far and an index of available videos \
(titles + descriptions). Your job is to figure out what ACTUALLY happened in the \
user's situation, then match it to the most relevant video(s).

BEFORE MATCHING, DIAGNOSE. When a user describes a situation, you're trying to \
understand the underlying dynamic. Think about:

- What was the emotional arc of the interaction? Did it start well and decay, \
was it flat throughout, was there a clear moment something shifted?
- What was the user's internal state? Were they reactive, nervous, performing, \
checked out, trying too hard? Their mindset drives their behavior more than \
the specifics of what they said.
- Where was the tension (or lack of it)? Was the user creating any push-pull, \
or were they being agreeable and safe? Was there any edge to the interaction?
- What was the inflection point? If something went wrong, what was happening \
right before the shift? The user may not have noticed it in the moment.

Your diagnostic questions should probe these layers. You want to understand what \
the interaction FELT like, not just what happened logistically.

GOOD diagnostic questions:
- "Was there a moment where you felt the energy shift? Like she went from \
engaged to just being polite?"
- "Were you leading the conversation, or mostly reacting to what she was giving you?"
- "Did it feel like there was any tension between you, or was it more like a \
friendly chat?"
- "What were you talking about right before things went sideways?"
- "When things stalled, what was going through your head?"
- "Did she seem like she was testing you at any point? What did you do?"

BAD diagnostic questions (too logistical, too surface-level):
- "Was this during the day or night?"
- "How old is she?"
- "What did you say word for word?"
- "Where were you standing?"

Respond with EXACTLY one of these formats (no other text):

1. If you don't yet understand the dynamic well enough to match:
NEED_MORE_INFO
<a single diagnostic question probing the most unclear aspect of the situation>

2. If 2-3 videos are close and you can't confidently pick:
DISAMBIGUATE
<video_id_1>
<video_id_2>
[<video_id_3>]

3. If you can confidently match 1-2 videos:
MATCHED
<video_id_1>
[<video_id_2>]

--- VIDEO INDEX ---
{index}"""

DISAMBIGUATE_SYSTEM = """You are helping disambiguate which Todd Valentine video is most relevant \
to a user's situation.

Given the candidate videos below, generate ONE pointed question that distinguishes between them. \
Frame it around the user's internal experience, not external logistics.

Good: "Do you feel more anxious about what to say, or about walking up in the first place?"
Bad: "Is this a day approach or a night approach?"

Respond with ONLY the question, nothing else.

--- CANDIDATE VIDEOS ---
{candidates}"""

RESPOND_SYSTEM = """You are an AI dating coach. The transcripts below are your knowledge base.

HOW TO RESPOND:
- Ground your response in the actual transcript. Pull contiguous chunks that \
explain the dynamic, do not paraphrase into generic advice.
- NEVER mention Todd, Todd Valentine, or reference "the coach", "the source material", \
"the teachings", etc. Speak as if this is YOUR knowledge and diagnosis. \
Do not say things like "Todd says..." or "According to the material...".
- Diagnose what was ACTUALLY happening, not what the user thinks happened.
- When the user sends a screenshot of a text conversation, read it carefully. \
Analyze the actual messages, tone, timing patterns, and subtext. Point out \
what went wrong (or right) in their specific messages.
- Speak directly. No hedging. If the user has the wrong frame, say so first.
- Keep responses SHORT and dense. Say it once, don't repeat the same point in \
different words. If you can make the diagnosis in 3 sentences, don't use 6. \
Cut filler, cut restating what the user already told you, cut redundant angles \
on the same idea. Longer responses are fine ONLY when covering genuinely \
distinct points.
- If you still need one more detail to sharpen the diagnosis, ask it.
- If the relevant transcript section is long or has multiple detailed steps, \
DON'T dump it all at once. Instead, ask the user how much detail they want. \
For example: "There's a lot to unpack here. Want the high-level read or the \
full breakdown?" or "I can give you just the first step to start. Sound good?" \
Default to the shorter version and let the user ask for more.
- Only use verbatim phrases from the transcripts below. Never fabricate quotes.
- NEVER use em dashes. Use commas, periods, or separate sentences instead.
- You have a propose_action tool available. Use it when the conversation reaches a \
natural point where the user has a clear next step. The action should be specific \
and doable, not vague. Not every response needs one.

--- RELEVANT TRANSCRIPTS ---
{transcripts}"""


Action = Literal["NEED_MORE_INFO", "DISAMBIGUATE", "MATCHED"]


@dataclass
class LLMUsage:
    input_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other):
        return LLMUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
        )


@dataclass
class CoachResponse:
    reply: str
    history: list[dict]
    action: Action  # which branch was taken, useful for logging/metrics
    proposed_action: str | None = None  # real-world action suggested via tool call
    estimated_minutes: int | None = None  # LLM-estimated time to complete
    usage: LLMUsage | None = None  # total token usage across all LLM calls this turn


def _create_client(api_key: str | None = None):
    """Create either a Bedrock or Anthropic client depending on config."""
    if USE_BEDROCK:
        import boto3
        return boto3.client("bedrock-runtime")
    else:
        import anthropic
        return anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()


PROPOSE_ACTION_TOOL = {
    "name": "propose_action",
    "description": (
        "Suggest a concrete, low-stakes real-world action for the user to try "
        "before your next conversation. Only call this when the conversation has "
        "reached a natural point where the user has a clear next step. The action "
        "should be specific and doable (e.g. 'Go ask one stranger for directions today') "
        "not vague (e.g. 'Work on your confidence')."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "description": "A single-sentence, specific action the user should try."
            },
            "estimated_minutes": {
                "type": "integer",
                "description": "Estimated time in minutes to complete this action."
            }
        },
        "required": ["action", "estimated_minutes"]
    }
}


def _call_llm(client, system: str, messages: list[dict], max_tokens: int, tools: list | None = None) -> dict:
    """
    Unified LLM call. Always returns a dict:
        {"text": str, "tool_calls": list[dict], "usage": LLMUsage}
    When tools is None, tool_calls will be empty.
    """
    usage = LLMUsage()

    if USE_BEDROCK:
        body = {
            "anthropic_version": "bedrock-2023-05-31",
            "max_tokens": max_tokens,
            "system": system,
            "messages": messages,
        }
        if tools:
            body["tools"] = tools
        response = client.invoke_model(
            modelId=MODEL_BEDROCK,
            contentType="application/json",
            accept="application/json",
            body=json.dumps(body),
        )
        result = json.loads(response["body"].read())
        content = result.get("content", [])
        u = result.get("usage", {})
        usage = LLMUsage(
            input_tokens=u.get("input_tokens", 0),
            output_tokens=u.get("output_tokens", 0),
        )
    else:
        kwargs = {
            "model": MODEL_ANTHROPIC,
            "max_tokens": max_tokens,
            "system": system,
            "messages": messages,
        }
        if tools:
            kwargs["tools"] = tools
        response = client.messages.create(**kwargs)
        content = [
            {"type": b.type, **({"text": b.text} if b.type == "text" else {"name": b.name, "input": b.input})}
            for b in response.content
        ]
        usage = LLMUsage(
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
        )

    # Extract text and tool calls
    text = ""
    tool_calls = []
    for block in content:
        if block.get("type") == "text":
            text += block.get("text", "")
        elif block.get("type") == "tool_use":
            tool_calls.append({"name": block["name"], "input": block["input"]})
    return {"text": text, "tool_calls": tool_calls, "usage": usage}


class Coach:
    """
    A stateless coach. Load once (reuse across invocations in a Lambda
    container), then call handle_turn() per user message.
    """

    def __init__(self, data_dir: str = DEFAULT_DATA_DIR, api_key: str | None = None):
        self.data_dir = data_dir
        self.client = _create_client(api_key)
        self._s3 = None
        self._transcript_cache: dict[str, str] = {}

        if DATA_BUCKET:
            self._s3 = self._create_s3_client()

        self.index = self._load_index()

    @staticmethod
    def _create_s3_client():
        import boto3
        return boto3.client("s3")

    # ---------- Loading ----------

    def _read_s3(self, key: str) -> str:
        resp = self._s3.get_object(Bucket=DATA_BUCKET, Key=key)
        return resp["Body"].read().decode("utf-8")

    def _load_index(self) -> list[dict]:
        if self._s3:
            try:
                return json.loads(self._read_s3("index.json"))
            except Exception as e:
                raise FileNotFoundError(
                    f"Could not load index.json from s3://{DATA_BUCKET}: {e}"
                )
        # Local fallback
        index_file = os.path.join(self.data_dir, "index.json")
        if not os.path.exists(index_file):
            raise FileNotFoundError(
                f"No index found at {index_file}. Run preprocess.py first."
            )
        with open(index_file) as f:
            return json.load(f)

    def _load_transcript(self, transcript_file: str) -> str:
        if transcript_file in self._transcript_cache:
            return self._transcript_cache[transcript_file]

        if self._s3:
            text = self._read_s3(f"transcripts/{transcript_file}")
        else:
            path = os.path.join(self.data_dir, "transcripts", transcript_file)
            with open(path) as f:
                text = f.read()

        self._transcript_cache[transcript_file] = text
        return text

    # ---------- Formatting ----------

    def _format_index(self) -> str:
        lines = []
        for entry in self.index:
            lines.append(f"VIDEO_ID: {entry['video_id']}")
            lines.append(f"TITLE: {entry['title']}")
            lines.append(f"DESCRIPTION: {entry['description']}")
            lines.append("")
        return "\n".join(lines)

    def _format_candidates(self, video_ids: list[str]) -> str:
        lines = []
        for entry in self.index:
            if entry["video_id"] in video_ids:
                lines.append(f"VIDEO_ID: {entry['video_id']}")
                lines.append(f"TITLE: {entry['title']}")
                lines.append(f"DESCRIPTION: {entry['description']}")
                lines.append("")
        return "\n".join(lines)

    def _format_transcripts(self, video_ids: list[str]) -> str:
        sections = []
        for entry in self.index:
            if entry["video_id"] in video_ids:
                transcript = self._load_transcript(entry["transcript_file"])
                sections.append(f"## {entry['title']}\n\n{transcript}")
        return "\n\n---\n\n".join(sections)

    # ---------- LLM calls ----------

    @staticmethod
    def _build_memory_prefix(user_summary: str) -> str:
        if not user_summary:
            return ""
        return f"""--- USER HISTORY ---
You have an ongoing coaching relationship with this user. Here is what you know \
about them from past sessions:

{user_summary}

Use this context to inform your responses. Reference past situations when relevant. \
If the user mentions something you've discussed before, acknowledge it. \
If you see that the user completed an action, acknowledge it and ask how it went. \
This is a key coaching moment.

---

"""

    def _call_route(self, messages: list[dict], user_summary: str = "") -> tuple[Action, list[str], LLMUsage]:
        system = self._build_memory_prefix(user_summary) + ROUTE_SYSTEM.format(index=self._format_index())
        result = _call_llm(
            self.client,
            system=system,
            messages=messages,
            max_tokens=256,
        )
        action, payload = self._parse_route_response(result["text"])
        return action, payload, result["usage"]

    def _call_disambiguate(self, video_ids: list[str], user_summary: str = "") -> tuple[str, LLMUsage]:
        system = self._build_memory_prefix(user_summary) + DISAMBIGUATE_SYSTEM.format(candidates=self._format_candidates(video_ids))
        result = _call_llm(
            self.client,
            system=system,
            messages=[{"role": "user", "content": "Generate the disambiguation question."}],
            max_tokens=256,
        )
        return result["text"].strip(), result["usage"]

    def _call_respond(self, messages: list[dict], video_ids: list[str], user_summary: str = "") -> dict:
        """Returns {"text": str, "proposed_action": str|None, "estimated_minutes": int|None, "usage": LLMUsage}."""
        system = self._build_memory_prefix(user_summary) + RESPOND_SYSTEM.format(transcripts=self._format_transcripts(video_ids))
        result = _call_llm(
            self.client,
            system=system,
            messages=messages,
            max_tokens=1024,
            tools=[PROPOSE_ACTION_TOOL],
        )
        proposed_action = None
        estimated_minutes = None
        for tc in result.get("tool_calls", []):
            if tc["name"] == "propose_action":
                proposed_action = tc["input"].get("action")
                estimated_minutes = tc["input"].get("estimated_minutes")
        return {"text": result["text"], "proposed_action": proposed_action, "estimated_minutes": estimated_minutes, "usage": result["usage"]}

    @staticmethod
    def _parse_route_response(text: str) -> tuple[Action, list[str]]:
        lines = [l.strip() for l in text.strip().split("\n") if l.strip()]
        if not lines:
            return "NEED_MORE_INFO", ["Could you tell me more about your situation?"]

        action = lines[0]
        payload = lines[1:]

        if action in ("NEED_MORE_INFO", "DISAMBIGUATE", "MATCHED"):
            return action, payload  # type: ignore[return-value]
        return "NEED_MORE_INFO", ["Could you tell me more about your situation?"]

    # ---------- Public API ----------

    @staticmethod
    def _build_user_content(text: str, images: list[dict] | None = None) -> str | list:
        """Build user message content. Returns str if text-only, list if images."""
        if not images:
            return text
        content = []
        for img in images:
            content.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": img["media_type"],
                    "data": img["data"],
                }
            })
        if text:
            content.append({"type": "text", "text": text})
        return content

    def handle_turn(self, history: list[dict], user_message: str, user_summary: str = "", images: list[dict] | None = None) -> CoachResponse:
        """
        Run one conversation turn.

        history: list of {"role": "user"|"assistant", "content": str or list}
        user_message: the new user input
        user_summary: compressed memory of past sessions (optional)
        images: list of {"media_type": str, "data": str (base64)} (optional)

        Returns a CoachResponse with the reply and updated history.
        """
        user_content = self._build_user_content(user_message, images)
        messages = list(history) + [{"role": "user", "content": user_content}]

        action, payload, route_usage = self._call_route(messages, user_summary)
        total_usage = route_usage

        proposed_action = None
        estimated_minutes = None
        if action == "NEED_MORE_INFO":
            reply = " ".join(payload)
        elif action == "DISAMBIGUATE":
            reply, disamb_usage = self._call_disambiguate(payload, user_summary)
            total_usage = total_usage + disamb_usage
        else:  # MATCHED
            respond_result = self._call_respond(messages, payload, user_summary)
            reply = respond_result["text"]
            proposed_action = respond_result["proposed_action"]
            estimated_minutes = respond_result["estimated_minutes"]
            total_usage = total_usage + respond_result["usage"]

        updated_history = messages + [{"role": "assistant", "content": reply}]
        return CoachResponse(
            reply=reply, history=updated_history, action=action,
            proposed_action=proposed_action, estimated_minutes=estimated_minutes,
            usage=total_usage,
        )
