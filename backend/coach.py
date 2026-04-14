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
USE_BEDROCK = os.environ.get("USE_BEDROCK", "").lower() in ("true", "1", "yes")

# Bedrock uses a different model ID format
MODEL_ANTHROPIC = "claude-sonnet-4-20250514"
MODEL_BEDROCK = "global.anthropic.claude-sonnet-4-20250514-v1:0"

ROUTE_SYSTEM = """You are a routing system for a Todd Valentine AI dating coach.

You will receive the user's conversation so far and an index of available videos \
(titles + descriptions). Your job is to determine which video(s) best match the \
user's situation.

Respond with EXACTLY one of these formats (no other text):

1. If the user's situation is too vague to match:
NEED_MORE_INFO
<a single diagnostic question to ask the user>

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

--- RELEVANT TRANSCRIPTS ---
{transcripts}"""


Action = Literal["NEED_MORE_INFO", "DISAMBIGUATE", "MATCHED"]


@dataclass
class CoachResponse:
    reply: str
    history: list[dict]
    action: Action  # which branch was taken, useful for logging/metrics


def _create_client(api_key: str | None = None):
    """Create either a Bedrock or Anthropic client depending on config."""
    if USE_BEDROCK:
        import boto3
        return boto3.client("bedrock-runtime")
    else:
        import anthropic
        return anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()


def _call_llm(client, system: str, messages: list[dict], max_tokens: int) -> str:
    """Unified LLM call that works with both Anthropic API and Bedrock."""
    if USE_BEDROCK:
        body = json.dumps({
            "anthropic_version": "bedrock-2023-05-31",
            "max_tokens": max_tokens,
            "system": system,
            "messages": messages,
        })
        response = client.invoke_model(
            modelId=MODEL_BEDROCK,
            contentType="application/json",
            accept="application/json",
            body=body,
        )
        result = json.loads(response["body"].read())
        return result["content"][0]["text"]
    else:
        response = client.messages.create(
            model=MODEL_ANTHROPIC,
            max_tokens=max_tokens,
            system=system,
            messages=messages,
        )
        return response.content[0].text


class Coach:
    """
    A stateless coach. Load once (reuse across invocations in a Lambda
    container), then call handle_turn() per user message.
    """

    def __init__(self, data_dir: str = DEFAULT_DATA_DIR, api_key: str | None = None):
        self.data_dir = data_dir
        self.index_file = os.path.join(data_dir, "index.json")
        self.transcript_dir = os.path.join(data_dir, "transcripts")
        self.client = _create_client(api_key)
        self.index = self._load_index()
        self._transcript_cache: dict[str, str] = {}

    # ---------- Loading ----------

    def _load_index(self) -> list[dict]:
        if not os.path.exists(self.index_file):
            raise FileNotFoundError(
                f"No index found at {self.index_file}. Run preprocess.py first."
            )
        with open(self.index_file) as f:
            return json.load(f)

    def _load_transcript(self, transcript_file: str) -> str:
        if transcript_file in self._transcript_cache:
            return self._transcript_cache[transcript_file]
        path = os.path.join(self.transcript_dir, transcript_file)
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

    def _call_route(self, messages: list[dict]) -> tuple[Action, list[str]]:
        text = _call_llm(
            self.client,
            system=ROUTE_SYSTEM.format(index=self._format_index()),
            messages=messages,
            max_tokens=256,
        )
        return self._parse_route_response(text)

    def _call_disambiguate(self, video_ids: list[str]) -> str:
        text = _call_llm(
            self.client,
            system=DISAMBIGUATE_SYSTEM.format(candidates=self._format_candidates(video_ids)),
            messages=[{"role": "user", "content": "Generate the disambiguation question."}],
            max_tokens=256,
        )
        return text.strip()

    def _call_respond(self, messages: list[dict], video_ids: list[str]) -> str:
        return _call_llm(
            self.client,
            system=RESPOND_SYSTEM.format(transcripts=self._format_transcripts(video_ids)),
            messages=messages,
            max_tokens=1024,
        )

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

    def handle_turn(self, history: list[dict], user_message: str) -> CoachResponse:
        """
        Run one conversation turn.

        history: list of {"role": "user"|"assistant", "content": str}
        user_message: the new user input

        Returns a CoachResponse with the reply and updated history.
        """
        messages = list(history) + [{"role": "user", "content": user_message}]

        action, payload = self._call_route(messages)

        if action == "NEED_MORE_INFO":
            reply = " ".join(payload)
        elif action == "DISAMBIGUATE":
            reply = self._call_disambiguate(payload)
        else:  # MATCHED
            reply = self._call_respond(messages, payload)

        updated_history = messages + [{"role": "assistant", "content": reply}]
        return CoachResponse(reply=reply, history=updated_history, action=action)
