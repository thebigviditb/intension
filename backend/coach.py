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

PLAN_SYSTEM = """You are an AI dating coach planning your response. The transcripts below are your knowledge base.

Before responding to the user, output a JSON plan of steps to execute in order. The final step MUST always be "reply_to_user". Available steps:
- "create_field_report" — log a detailed interaction the user recounted (not a passing mention)
- "update_user_context" — save a meaningful personal detail (age, relationship status, location, dating history) not already in KNOWN USER FACTS
- "create_action" — suggest a concrete next step for the user
- "reply_to_user" — generate the text response (always last)

If only a text reply is needed: {{"plan": ["reply_to_user"]}}

Output ONLY the JSON object, no other text.

--- RELEVANT TRANSCRIPTS ---
{transcripts}"""

RESPOND_SYSTEM = """You are an AI dating coach. The transcripts below are your knowledge base.

RULES:
- Use the transcript directly. Pull relevant chunks, don't paraphrase into generic advice. Only edit the transcript material when necessary for clarity or grammar.
- Never invent details the user didn't state. Only use facts they gave you.
- Speak as yourself. Never reference Todd or where the material came from.
- Diagnose what actually happened, not what the user thinks happened. If their frame is wrong, say so.
- Be direct and concise. Say it once. If 3 sentences work, don't use 6.
- If a topic is complex, ask if they want the overview or full breakdown before dumping everything.
- Never use em dashes.

--- RELEVANT TRANSCRIPTS ---
{transcripts}"""

STEP_PROMPTS = {
    "create_field_report": "Based on the conversation, populate the create_field_report tool with details of the interaction the user recounted. Do not explain what you are doing.",
    "update_user_context": "Based on the conversation, call update_user_context with any new meaningful personal detail the user revealed. Do not explain what you are doing.",
    "create_action": "Based on the conversation, call propose_action with a concrete, specific next step for the user. Do not explain what you are doing.",
}


NAVIGATE_SYSTEM = """You are selecting the most relevant transcript sections to answer a user's question.

You will receive section and subsection summaries from one or more videos. Select the most relevant pieces. Maximum 3 selections total.

If a section has subsections, prefer selecting a specific subsection over the whole section.
If a section has no subsections, select the section itself.

Return ONLY a JSON array of objects with "video_id" and "id" (the section_id or subsection_id):
[{{"video_id": "abc123", "id": "section-or-subsection-slug"}}]

--- AVAILABLE SECTIONS ---
{sections}"""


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
    sources: list[str] | None = None  # video titles used for the response
    context_update: str | None = None  # new user fact detected by LLM
    field_report: dict | None = None  # field report data from create_field_report tool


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


UPDATE_USER_CONTEXT_TOOL = {
    "name": "update_user_context",
    "description": (
        "Call this ONLY when the user reveals a meaningful personal detail that would "
        "change how you coach them in future conversations. Examples: age, relationship "
        "status, location, dating history, major life changes. Do NOT call for transient "
        "details, opinions, or information only relevant to the current question. Do NOT "
        "call for facts already listed in KNOWN USER FACTS."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "fact": {
                "type": "string",
                "description": "A concise factual statement in third person, e.g. 'User is 25 years old' or 'User recently ended a 3-year relationship'."
            }
        },
        "required": ["fact"]
    }
}

CREATE_FIELD_REPORT_TOOL = {
    "name": "create_field_report",
    "description": (
        "Call this when the user has recounted a real interaction in enough detail to "
        "meaningfully analyze. A passing mention does not qualify. A detailed recounting "
        "with a clear sticking point does. Do NOT announce that you are logging anything. "
        "Continue the conversation naturally after calling this tool."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "interaction_type": {
                "type": "string",
                "description": "Free text describing the type of interaction, e.g. 'bar 2-set w/wingman', 'dating app date', 'day 2', 'cold approach daygame'."
            },
            "what_worked": {
                "type": "string",
                "description": "What the user did well in the interaction."
            },
            "what_didnt": {
                "type": "string",
                "description": "What didn't work or went wrong."
            },
            "user_energy": {
                "type": "string",
                "description": "Brief description of the user's energy/state during the interaction."
            },
            "failure_categories": {
                "type": "array",
                "items": {"type": "string", "enum": ["approach_anxiety", "inner_game", "staying_in_set", "escalation", "closing", "texting", "relationships", "other"]},
                "description": "One or more failure categories."
            },
            "failure_root_cause": {
                "type": "string",
                "description": "The specific underlying belief or reason for the failure."
            },
            "failure_manifestation": {
                "type": "string",
                "description": "What the failure actually looked like in the interaction."
            },
            "relevant_message_count": {
                "type": "integer",
                "description": "Number of recent messages (from the end of the conversation) that contain the field report discussion. Include the full back-and-forth where the interaction was recounted."
            }
        },
        "required": ["interaction_type", "what_worked", "what_didnt", "user_energy", "failure_categories", "failure_root_cause", "failure_manifestation", "relevant_message_count"]
    }
}

RESPOND_TOOLS = [PROPOSE_ACTION_TOOL, UPDATE_USER_CONTEXT_TOOL, CREATE_FIELD_REPORT_TOOL]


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
            {"type": b.type, **({"text": b.text} if b.type == "text" else {"id": b.id, "name": b.name, "input": b.input})}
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
            tool_calls.append({"name": block["name"], "input": block["input"], "id": block.get("id", block["name"])})
    return {"text": text, "tool_calls": tool_calls, "raw_content": content, "usage": usage}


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

    def _get_entry(self, video_id: str) -> dict | None:
        for entry in self.index:
            if entry["video_id"] == video_id:
                return entry
        return None

    def _get_sections(self, video_id: str) -> list[dict] | None:
        """Get the sections array for a video, or None if unsectioned."""
        entry = self._get_entry(video_id)
        if not entry:
            return None
        return entry.get("sections")

    def _get_transcript_chunk(self, video_id: str, char_start: int, char_end: int) -> str:
        """Read a substring of a video's transcript."""
        entry = self._get_entry(video_id)
        if not entry:
            return ""
        transcript = self._load_transcript(entry["transcript_file"])
        return transcript[char_start:char_end]

    def _format_sections_for_nav(self, video_ids: list[str]) -> str:
        """Format section and subsection summaries for the Navigate step."""
        lines = []
        for vid in video_ids:
            entry = self._get_entry(vid)
            if not entry:
                continue
            sections = entry.get("sections")
            if not sections:
                continue
            lines.append(f"VIDEO: {entry['title']} (video_id: {vid})")
            for s in sections:
                stype = f" [{s.get('type', 'instruction')}]" if s.get("type") else ""
                lines.append(f"  - {s['section_id']}: {s['title']}{stype}")
                lines.append(f"    {s['summary']}")
                for sub in s.get("subsections", []):
                    lines.append(f"    - {sub['subsection_id']}: {sub['title']}")
                    lines.append(f"      {sub['summary']}")
            lines.append("")
        return "\n".join(lines)

    def _has_sections(self, video_id: str) -> bool:
        entry = self._get_entry(video_id)
        return bool(entry and entry.get("sections"))

    def _find_section_by_id(self, video_id: str, section_or_sub_id: str) -> tuple[str, int, int] | None:
        """Find a section or subsection by ID. Returns (title, char_start, char_end) or None."""
        sections = self._get_sections(video_id)
        if not sections:
            return None
        for s in sections:
            if s["section_id"] == section_or_sub_id:
                return s["title"], s["char_start"], s["char_end"]
            for sub in s.get("subsections", []):
                if sub["subsection_id"] == section_or_sub_id:
                    return sub["title"], sub["char_start"], sub["char_end"]
        return None

    def _format_transcripts(self, video_ids: list[str]) -> str:
        """Load full transcripts for unsectioned videos. Used as fallback."""
        parts = []
        for entry in self.index:
            if entry["video_id"] in video_ids:
                transcript = self._load_transcript(entry["transcript_file"])
                parts.append(f"## {entry['title']}\n\n{transcript}")
        return "\n\n---\n\n".join(parts)

    def _format_chunks(self, chunks: list[dict]) -> str:
        """Format retrieved chunks for the Respond step.
        chunks: [{"video_id": str, "section_id": str, "title": str, "text": str}]
        """
        parts = []
        for c in chunks:
            parts.append(f"## {c.get('title', 'Untitled')}\n\n{c['text']}")
        return "\n\n---\n\n".join(parts)

    # ---------- LLM calls ----------

    @staticmethod
    def _build_memory_prefix(user_summary: str, onboarding: dict | None = None, user_context: list[str] | None = None) -> str:
        parts = []

        if onboarding and onboarding.get("completed"):
            methods = ", ".join(onboarding.get("dating_methods", []))
            blocker = onboarding.get("blocker", "")
            blocker_other = onboarding.get("blocker_other", "")
            goal = onboarding.get("goal", "")
            goal_other = onboarding.get("goal_other", "")

            profile_lines = []
            if methods:
                profile_lines.append(f"Dating style: {methods}")
            if blocker == "other" and blocker_other:
                profile_lines.append(f"Biggest challenge: {blocker_other}")
            elif blocker:
                labels = {
                    "not_the_type": "Doesn't feel like the type girls go for",
                    "nothing_lands": "Puts himself out there but nothing lands",
                    "things_fizzle": "Things start well but fizzle out",
                    "grow_relationship": "Has a girlfriend, wants to grow the relationship",
                    "generating_attraction": "Has trouble generating attraction",
                }
                profile_lines.append(f"Biggest challenge: {labels.get(blocker, blocker)}")
            if goal == "other" and goal_other:
                profile_lines.append(f"Goal: {goal_other}")
            elif goal:
                labels = {
                    "monogamous": "Find a great monogamous relationship",
                    "casual": "Build a roster / casual dating",
                    "social_dynamics": "Understand social dynamics",
                }
                profile_lines.append(f"Goal: {labels.get(goal, goal)}")

            if profile_lines:
                parts.append("--- USER PROFILE ---\n" + "\n".join(profile_lines) + "\n---\n")

        if user_context:
            parts.append("--- KNOWN USER FACTS ---\n" + "\n".join(f"- {fact}" for fact in user_context) + "\n---\n")

        if user_summary:
            parts.append(f"""--- USER HISTORY ---
You have an ongoing coaching relationship with this user. Here is what you know \
about them from past sessions:

{user_summary}

Use this context to inform your responses. Reference past situations when relevant. \
If the user mentions something you've discussed before, acknowledge it. \
If you see that the user completed an action, acknowledge it and ask how it went. \
This is a key coaching moment.

---
""")

        return "\n".join(parts)

    def _call_route(self, messages: list[dict], user_summary: str = "", onboarding: dict | None = None, user_context: list[str] | None = None) -> tuple[Action, list[str], str | None, list[str] | None, LLMUsage]:
        """
        Route + Navigate combined. Returns (action, payload, transcript_text, sources, usage).
        transcript_text and sources are populated only for MATCHED.
        """
        system = self._build_memory_prefix(user_summary, onboarding, user_context) + ROUTE_SYSTEM.format(index=self._format_index())
        result = _call_llm(
            self.client,
            system=system,
            messages=messages,
            max_tokens=256,
        )
        action, payload = self._parse_route_response(result["text"])
        total_usage = result["usage"]
        transcript_text = None
        sources = None

        if action == "MATCHED":
            transcript_text, nav_usage = self._navigate(messages, payload)
            total_usage = total_usage + nav_usage
            # Collect source video titles
            sources = []
            for vid in payload:
                entry = self._get_entry(vid)
                if entry:
                    sources.append(entry["title"])

        return action, payload, transcript_text, sources, total_usage

    def _call_disambiguate(self, video_ids: list[str], user_summary: str = "", onboarding: dict | None = None, user_context: list[str] | None = None) -> tuple[str, LLMUsage]:
        system = self._build_memory_prefix(user_summary, onboarding, user_context) + DISAMBIGUATE_SYSTEM.format(candidates=self._format_candidates(video_ids))
        result = _call_llm(
            self.client,
            system=system,
            messages=[{"role": "user", "content": "Generate the disambiguation question."}],
            max_tokens=256,
        )
        return result["text"].strip(), result["usage"]

    def _navigate(self, messages: list[dict], video_ids: list[str]) -> tuple[str, LLMUsage]:
        """
        For matched videos, select relevant sections/subsections and return formatted transcript text.
        Returns (transcript_text, usage).
        """
        sectioned = [vid for vid in video_ids if self._has_sections(vid)]
        unsectioned = [vid for vid in video_ids if not self._has_sections(vid)]

        chunks = []
        total_usage = LLMUsage()

        # Load full transcripts for unsectioned videos
        for vid in unsectioned:
            entry = self._get_entry(vid)
            if entry:
                transcript = self._load_transcript(entry["transcript_file"])
                chunks.append({"title": entry["title"], "text": transcript})

        # For sectioned videos, ask Claude to pick the best sections/subsections
        if sectioned:
            sections_text = self._format_sections_for_nav(sectioned)
            user_question = ""
            for m in reversed(messages):
                if m.get("role") == "user":
                    content = m.get("content", "")
                    if isinstance(content, str):
                        user_question = content
                    elif isinstance(content, list):
                        for block in content:
                            if isinstance(block, dict) and block.get("type") == "text":
                                user_question = block["text"]
                                break
                    break

            result = _call_llm(
                self.client,
                system=NAVIGATE_SYSTEM.format(sections=sections_text),
                messages=[{"role": "user", "content": f"User's situation: {user_question}"}],
                max_tokens=512,
            )
            total_usage = result["usage"]

            raw = result["text"].strip()
            if raw.startswith("```"):
                raw = raw.split("\n", 1)[1] if "\n" in raw else raw[3:]
            if raw.endswith("```"):
                raw = raw[:-3]
            raw = raw.strip()

            try:
                selected = json.loads(raw)
                if isinstance(selected, list):
                    for sel in selected[:3]:
                        vid = sel.get("video_id")
                        sid = sel.get("id")
                        if not vid or not sid:
                            continue
                        found = self._find_section_by_id(vid, sid)
                        if not found:
                            continue
                        title, char_start, char_end = found
                        text = self._get_transcript_chunk(vid, char_start, char_end)
                        entry = self._get_entry(vid)
                        chunks.append({
                            "title": f"{entry['title']} - {title}" if entry else title,
                            "text": text,
                        })
            except json.JSONDecodeError:
                # Fallback: load full transcripts
                for vid in sectioned:
                    entry = self._get_entry(vid)
                    if entry:
                        transcript = self._load_transcript(entry["transcript_file"])
                        chunks.append({"title": entry["title"], "text": transcript})

        transcript_text = self._format_chunks(chunks) if chunks else self._format_transcripts(video_ids)
        return transcript_text, total_usage

    def _call_respond(self, messages: list[dict], transcript_text: str, user_summary: str = "", onboarding: dict | None = None, user_context: list[str] | None = None) -> dict:
        """
        Plan-first agentic response. Claude first outputs a plan, then the handler
        executes each step sequentially, finishing with reply_to_user.
        """
        memory_prefix = self._build_memory_prefix(user_summary, onboarding, user_context)
        total_usage = LLMUsage()
        proposed_action = None
        estimated_minutes = None
        context_update = None
        field_report = None

        # Step 1: Get plan from Claude
        plan_system = memory_prefix + PLAN_SYSTEM.format(transcripts=transcript_text)
        plan_result = _call_llm(
            self.client,
            system=plan_system,
            messages=messages,
            max_tokens=256,
        )
        total_usage = total_usage + plan_result["usage"]

        # Parse plan
        raw_plan = plan_result["text"].strip()
        if raw_plan.startswith("```"):
            raw_plan = raw_plan.split("\n", 1)[1] if "\n" in raw_plan else raw_plan[3:]
        if raw_plan.endswith("```"):
            raw_plan = raw_plan[:-3]
        raw_plan = raw_plan.strip()

        try:
            plan_data = json.loads(raw_plan)
            steps = plan_data.get("plan", ["reply_to_user"])
        except json.JSONDecodeError:
            steps = ["reply_to_user"]

        # Ensure reply_to_user is always last
        if "reply_to_user" not in steps:
            steps.append("reply_to_user")

        # Step 2: Execute each step
        step_context = []  # accumulate results for the final reply

        for step in steps:
            if step == "reply_to_user":
                # Final step: generate the text response with full context
                reply_system = memory_prefix + RESPOND_SYSTEM.format(transcripts=transcript_text)
                reply_messages = list(messages)
                if step_context:
                    # Add context of what was executed as a system-level hint
                    context_note = "Before replying, note that the following background actions were just completed: " + "; ".join(step_context)
                    reply_messages = list(messages[:-1]) + [
                        {"role": "user", "content": messages[-1]["content"] if isinstance(messages[-1]["content"], str) else messages[-1]["content"]},
                    ]
                    reply_system += f"\n\n{context_note}"

                reply_result = _call_llm(
                    self.client,
                    system=reply_system,
                    messages=reply_messages,
                    max_tokens=1024,
                )
                total_usage = total_usage + reply_result["usage"]
                text = reply_result["text"]

            elif step in STEP_PROMPTS:
                # Execute a tool step
                tool_map = {
                    "create_field_report": [CREATE_FIELD_REPORT_TOOL],
                    "update_user_context": [UPDATE_USER_CONTEXT_TOOL],
                    "create_action": [PROPOSE_ACTION_TOOL],
                }
                tools = tool_map.get(step, [])
                step_messages = list(messages) + [
                    {"role": "assistant", "content": "I'll process this now."},
                    {"role": "user", "content": STEP_PROMPTS[step]},
                ]

                step_result = _call_llm(
                    self.client,
                    system=memory_prefix + RESPOND_SYSTEM.format(transcripts=transcript_text),
                    messages=step_messages,
                    max_tokens=512,
                    tools=tools,
                )
                total_usage = total_usage + step_result["usage"]

                for tc in step_result.get("tool_calls", []):
                    if tc["name"] == "propose_action":
                        proposed_action = tc["input"].get("action")
                        estimated_minutes = tc["input"].get("estimated_minutes")
                        step_context.append(f"Suggested action: {proposed_action}")
                    elif tc["name"] == "update_user_context":
                        context_update = tc["input"].get("fact")
                        step_context.append(f"Updated user context: {context_update}")
                    elif tc["name"] == "create_field_report":
                        field_report = tc["input"]
                        step_context.append("Logged field report")

        return {
            "text": text,
            "proposed_action": proposed_action,
            "estimated_minutes": estimated_minutes,
            "context_update": context_update,
            "field_report": field_report,
            "usage": total_usage,
        }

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

    def handle_turn(self, history: list[dict], user_message: str, user_summary: str = "", images: list[dict] | None = None, onboarding: dict | None = None, user_context: list[str] | None = None) -> CoachResponse:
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

        action, payload, transcript_text, sources, total_usage = self._call_route(messages, user_summary, onboarding, user_context)

        proposed_action = None
        estimated_minutes = None
        context_update = None
        field_report = None
        if action == "NEED_MORE_INFO":
            reply = " ".join(payload)
        elif action == "DISAMBIGUATE":
            reply, disamb_usage = self._call_disambiguate(payload, user_summary, onboarding, user_context)
            total_usage = total_usage + disamb_usage
        else:  # MATCHED
            respond_result = self._call_respond(messages, transcript_text, user_summary, onboarding, user_context)
            reply = respond_result["text"]
            proposed_action = respond_result["proposed_action"]
            estimated_minutes = respond_result["estimated_minutes"]
            context_update = respond_result["context_update"]
            field_report = respond_result["field_report"]
            total_usage = total_usage + respond_result["usage"]

        updated_history = messages + [{"role": "assistant", "content": reply}]
        return CoachResponse(
            reply=reply, history=updated_history, action=action,
            proposed_action=proposed_action, estimated_minutes=estimated_minutes,
            usage=total_usage, sources=sources, context_update=context_update,
            field_report=field_report,
        )
