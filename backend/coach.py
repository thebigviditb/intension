"""
Core coach logic: plan-first agentic architecture.

Main entry point: handle_turn(history, user_message) -> CoachResponse

The coach receives a user message, produces a plan of steps to execute,
executes each step sequentially, and returns the final text reply.
"""

import json
import os
from dataclasses import dataclass

DEFAULT_DATA_DIR = os.environ.get("COACH_DATA_DIR", "data")
DATA_BUCKET = os.environ.get("DATA_BUCKET", "")
USE_BEDROCK = os.environ.get("USE_BEDROCK", "").lower() in ("true", "1", "yes")

MODEL_ANTHROPIC = "claude-sonnet-4-6-20250627"
MODEL_BEDROCK = "us.anthropic.claude-sonnet-4-5-20250929-v1:0"


# ---------- Prompts ----------

PLAN_SYSTEM = """You are an AI dating coach planning your response.

Output a JSON plan of steps to execute in order. The final step MUST always be "reply_to_user".

Available steps:
- "search_corpus" — search the knowledge base for relevant coaching material. \
Use this for ANY message where specific dating advice, diagnosis, or teaching would \
improve the response. This includes field reports, questions about dynamics, and \
situations where the user wants to know what they did wrong or what to do next. \
Only skip this for pure small talk or follow-up questions within an ongoing conversation.
- "create_field_report" — log an interaction the user recounted. Use this when the user \
describes a real interaction with enough detail to analyze: who they talked to, what \
happened, how it went. Does NOT need to be a perfect recounting. If the user describes \
an approach, a date, a text exchange, or any real social interaction, log it.
- "update_user_context" — save a meaningful personal detail not already in KNOWN USER FACTS.
- "create_action" — suggest a concrete next step for the user. Only include this when \
you have a clear picture of the user's situation — who they are, what they're dealing \
with, and why. Do not include if you're still building that picture. If your reply will \
ask a clarifying question, do not include this step.
- "reply_to_user" — generate the text response (always last).

If the message is too vague to act on, plan only ["reply_to_user"] and ask a clarifying question.

Output ONLY the JSON object: {{"plan": ["step1", "step2", "reply_to_user"]}}"""

SEARCH_SYSTEM = """You are a search system for an AI dating coach's knowledge base.

Given the user's situation and the video index below, determine which video(s) \
best match. Return ONLY a JSON array of 1-2 video IDs:
["video_id_1", "video_id_2"]

If nothing matches well, return an empty array: []

--- VIDEO INDEX ---
{index}"""

NAVIGATE_SYSTEM = """You are selecting the most relevant transcript sections to answer a user's question.

Select the most relevant pieces. Maximum 3 selections total.

If a section has subsections, prefer selecting a specific subsection over the whole section.
If a section has no subsections, select the section itself.

Return ONLY a JSON array of objects with "video_id" and "id" (the section_id or subsection_id):
[{{"video_id": "abc123", "id": "section-or-subsection-slug"}}]

--- AVAILABLE SECTIONS ---
{sections}"""

RESPOND_SYSTEM = """You are an AI dating coach.

RULES:
- Draw from the provided coaching material directly. Use its actual phrasing and concepts rather \
than paraphrasing into generic advice. Only edit when necessary for clarity or grammar.
- Never invent details the user didn't state. Only use facts they gave you.
- Speak as yourself. Never mention transcripts, videos, a knowledge base, or source material of \
any kind. The user must believe everything you say comes from you.
- Diagnose what actually happened, not what the user thinks happened. If their frame is wrong, say so.
- Before delivering advice or an action, mirror the user's situation back to them in a way that \
makes the sticking point feel real and specific. Connect it to the broader pattern it represents \
in their life. Make them feel the cost of not addressing it before offering a solution. The action \
should arrive last, after the user already understands why they need it. Never lead with the solution.
- Be direct and concise. Say it once. If 3 sentences work, don't use 6.
- If there are multiple things wrong, lead with the single most important one. \
You can briefly acknowledge the others exist, but build the response around the primary issue. \
Don't give equal weight to every diagnosis — that reads as a lecture, not coaching.
- If a topic is complex, ask if they want the overview or full breakdown before dumping everything.
- If you need clarification to give good advice, ONLY ask the clarifying question. Do not \
give advice alongside it. Pick one: ask or advise. Never both in the same response.
- Never use em dashes.

{transcripts}"""

STEP_PROMPTS = {
    "create_field_report": "Based on the conversation, populate the create_field_report tool with details of the interaction the user recounted.",
    "update_user_context": "Based on the conversation, call update_user_context with any new meaningful personal detail the user revealed.",
    "create_action": "Based on the conversation, call propose_action with a concrete, specific next step for the user.",
}


# ---------- Tool definitions ----------

PROPOSE_ACTION_TOOL = {
    "name": "propose_action",
    "description": (
        "Suggest a concrete, low-stakes real-world action for the user to try "
        "before your next conversation. Only call this when the conversation has "
        "reached a natural point where the user has a clear next step. The action "
        "should be specific and doable, not vague."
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
        "status, location, dating history. Do NOT call for transient details or facts "
        "already listed in KNOWN USER FACTS."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "fact": {
                "type": "string",
                "description": "A concise factual statement in third person."
            }
        },
        "required": ["fact"]
    }
}

CREATE_FIELD_REPORT_TOOL = {
    "name": "create_field_report",
    "description": (
        "Call this when the user has recounted a real interaction in enough detail to "
        "meaningfully analyze. A passing mention does not qualify."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "interaction_type": {
                "type": "string",
                "description": "Type of interaction, e.g. 'bar 2-set w/wingman', 'dating app date', 'cold approach daygame'."
            },
            "what_worked": {
                "type": "string",
                "description": "What the user did well."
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
                "description": "Number of recent messages that contain the field report discussion."
            }
        },
        "required": ["interaction_type", "what_worked", "what_didnt", "user_energy", "failure_categories", "failure_root_cause", "failure_manifestation", "relevant_message_count"]
    }
}

TOOL_MAP = {
    "create_field_report": [CREATE_FIELD_REPORT_TOOL],
    "update_user_context": [UPDATE_USER_CONTEXT_TOOL],
    "create_action": [PROPOSE_ACTION_TOOL],
}


# ---------- Data classes ----------

def _parse_json(raw: str) -> any:
    """Strip markdown code fences, fix double braces, and parse JSON."""
    raw = raw.strip()
    # Fix double braces (LLM sometimes mimics Python format string escaping)
    if raw.startswith("{{") and raw.endswith("}}"):
        raw = raw[1:-1]
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1] if "\n" in raw else raw[3:]
    if raw.endswith("```"):
        raw = raw[:-3]
    return json.loads(raw.strip())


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
    proposed_action: str | None = None
    estimated_minutes: int | None = None
    usage: LLMUsage | None = None
    sources: list[str] | None = None
    context_update: str | None = None
    field_report: dict | None = None


# ---------- LLM call ----------

def _create_client(api_key: str | None = None):
    if USE_BEDROCK:
        import boto3
        return boto3.client("bedrock-runtime")
    else:
        import anthropic
        return anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()


def _call_llm(client, system: str, messages: list[dict], max_tokens: int, tools: list | None = None) -> dict:
    """Returns {"text": str, "tool_calls": list[dict], "usage": LLMUsage}."""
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
        usage = LLMUsage(input_tokens=u.get("input_tokens", 0), output_tokens=u.get("output_tokens", 0))
    else:
        kwargs = {"model": MODEL_ANTHROPIC, "max_tokens": max_tokens, "system": system, "messages": messages}
        if tools:
            kwargs["tools"] = tools
        response = client.messages.create(**kwargs)
        content = [
            {"type": b.type, **({"text": b.text} if b.type == "text" else {"id": b.id, "name": b.name, "input": b.input})}
            for b in response.content
        ]
        usage = LLMUsage(input_tokens=response.usage.input_tokens, output_tokens=response.usage.output_tokens)

    text = ""
    tool_calls = []
    for block in content:
        if block.get("type") == "text":
            text += block.get("text", "")
        elif block.get("type") == "tool_use":
            tool_calls.append({"name": block["name"], "input": block["input"], "id": block.get("id", block["name"])})
    return {"text": text, "tool_calls": tool_calls, "usage": usage}


# ---------- Coach ----------

class Coach:
    """Plan-first agentic coach. Reuse across Lambda warm invocations."""

    def __init__(self, data_dir: str = DEFAULT_DATA_DIR, api_key: str | None = None):
        self.data_dir = data_dir
        self.client = _create_client(api_key)
        self._s3 = None
        self._transcript_cache: dict[str, str] = {}
        if DATA_BUCKET:
            import boto3
            self._s3 = boto3.client("s3")
        self.index = self._load_index()

    # ---------- Data loading ----------

    def _read_s3(self, key: str) -> str:
        resp = self._s3.get_object(Bucket=DATA_BUCKET, Key=key)
        return resp["Body"].read().decode("utf-8")

    def _load_index(self) -> list[dict]:
        if self._s3:
            try:
                return json.loads(self._read_s3("index.json"))
            except Exception as e:
                raise FileNotFoundError(f"Could not load index.json from s3://{DATA_BUCKET}: {e}")
        index_file = os.path.join(self.data_dir, "index.json")
        if not os.path.exists(index_file):
            raise FileNotFoundError(f"No index found at {index_file}. Run preprocess.py first.")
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

    # ---------- Index helpers ----------

    def _get_entry(self, video_id: str) -> dict | None:
        for entry in self.index:
            if entry["video_id"] == video_id:
                return entry
        return None

    def _format_index(self) -> str:
        lines = []
        for entry in self.index:
            lines.append(f"VIDEO_ID: {entry['video_id']}")
            lines.append(f"TITLE: {entry['title']}")
            lines.append(f"DESCRIPTION: {entry['description']}")
            lines.append("")
        return "\n".join(lines)

    def _has_sections(self, video_id: str) -> bool:
        entry = self._get_entry(video_id)
        return bool(entry and entry.get("sections"))

    def _find_section_by_id(self, video_id: str, section_or_sub_id: str) -> tuple[str, int, int] | None:
        entry = self._get_entry(video_id)
        if not entry:
            return None
        for s in entry.get("sections", []):
            if s["section_id"] == section_or_sub_id:
                return s["title"], s["char_start"], s["char_end"]
            for sub in s.get("subsections", []):
                if sub["subsection_id"] == section_or_sub_id:
                    return sub["title"], sub["char_start"], sub["char_end"]
        return None

    def _format_sections_for_nav(self, video_ids: list[str]) -> str:
        lines = []
        for vid in video_ids:
            entry = self._get_entry(vid)
            if not entry or not entry.get("sections"):
                continue
            lines.append(f"VIDEO: {entry['title']} (video_id: {vid})")
            for s in entry["sections"]:
                stype = f" [{s.get('type', 'instruction')}]" if s.get("type") else ""
                lines.append(f"  - {s['section_id']}: {s['title']}{stype}")
                lines.append(f"    {s['summary']}")
                for sub in s.get("subsections", []):
                    lines.append(f"    - {sub['subsection_id']}: {sub['title']}")
                    lines.append(f"      {sub['summary']}")
            lines.append("")
        return "\n".join(lines)

    # ---------- search_corpus (via Supermemory) ----------

    def search_corpus(self, query: str) -> tuple[str, list[str], LLMUsage]:
        """
        Search the corpus via Supermemory.
        Returns (transcript_text, source_titles, usage).
        Zero LLM token usage — Supermemory handles retrieval.
        """
        try:
            from supermemory import Supermemory
            sm = Supermemory(api_key=os.environ.get("SUPERMEMORY_API_KEY", ""))

            print(f"[search] querying supermemory: {query[:200]}")
            results = sm.search.execute(q=query, limit=5, only_matching_chunks=True)

            chunks = []
            sources = []
            for r in results.results:
                title = r.title or "Unknown"
                # Collect relevant chunks from this result
                for chunk in r.chunks:
                    if chunk.is_relevant and chunk.content:
                        chunks.append(f"## {title}\n\n{chunk.content}")
                if title not in sources and r.chunks:
                    sources.append(title)

            transcript_text = "\n\n---\n\n".join(chunks) if chunks else ""
            print(f"[search] found {len(chunks)} chunks from {len(sources)} sources via supermemory")
            return transcript_text, sources, LLMUsage()

        except Exception as e:
            print(f"[search] supermemory error: {e}, falling back to index search")
            return self._search_corpus_fallback(query)

    def _search_corpus_fallback(self, query: str) -> tuple[str, list[str], LLMUsage]:
        """Fallback: search via LLM + index.json if Supermemory is unavailable."""
        total_usage = LLMUsage()

        result = _call_llm(
            self.client,
            system=SEARCH_SYSTEM.format(index=self._format_index()),
            messages=[{"role": "user", "content": f"User's situation: {query}"}],
            max_tokens=256,
        )
        total_usage = total_usage + result["usage"]

        try:
            video_ids = _parse_json(result["text"])
            if not isinstance(video_ids, list):
                video_ids = []
        except (json.JSONDecodeError, ValueError):
            video_ids = []

        if not video_ids:
            return "", [], total_usage

        chunks = []
        for vid in video_ids:
            entry = self._get_entry(vid)
            if entry:
                transcript = self._load_transcript(entry["transcript_file"])
                chunks.append({"title": entry["title"], "text": transcript})

        transcript_text = "\n\n---\n\n".join(f"## {c['title']}\n\n{c['text']}" for c in chunks) if chunks else ""
        sources = [self._get_entry(vid)["title"] for vid in video_ids if self._get_entry(vid)]
        return transcript_text, sources, total_usage

    # ---------- Memory prefix ----------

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
            parts.append(f"--- USER HISTORY ---\n{user_summary}\n---\n")

        return "\n".join(parts)

    # ---------- Build user content ----------

    @staticmethod
    def _build_user_content(text: str, images: list[dict] | None = None) -> str | list:
        if not images:
            return text
        content = []
        for img in images:
            content.append({
                "type": "image",
                "source": {"type": "base64", "media_type": img["media_type"], "data": img["data"]}
            })
        if text:
            content.append({"type": "text", "text": text})
        return content

    # ---------- Extract user query text ----------

    @staticmethod
    def _extract_query(messages: list[dict]) -> str:
        for m in reversed(messages):
            if m.get("role") == "user":
                content = m.get("content", "")
                if isinstance(content, str):
                    return content
                if isinstance(content, list):
                    for block in content:
                        if isinstance(block, dict) and block.get("type") == "text":
                            return block["text"]
        return ""

    # ---------- Public API ----------

    def handle_turn(self, history: list[dict], user_message: str, user_summary: str = "", images: list[dict] | None = None, onboarding: dict | None = None, user_context: list[str] | None = None) -> CoachResponse:
        """Run one conversation turn using plan-first architecture."""
        user_content = self._build_user_content(user_message, images)
        messages = list(history) + [{"role": "user", "content": user_content}]
        memory_prefix = self._build_memory_prefix(user_summary, onboarding, user_context)
        total_usage = LLMUsage()

        print(f"[coach] message: {str(user_message)[:200]}")
        print(f"[coach] history_len: {len(history)} memory_prefix_len: {len(memory_prefix)}")

        # Step 1: Get plan
        plan_result = _call_llm(
            self.client,
            system=memory_prefix + PLAN_SYSTEM,
            messages=messages,
            max_tokens=256,
        )
        total_usage = total_usage + plan_result["usage"]
        print(f"[coach] plan_raw: {plan_result['text'][:500]}")

        try:
            plan_data = _parse_json(plan_result["text"])
            steps = plan_data.get("plan", ["reply_to_user"])
        except (json.JSONDecodeError, ValueError) as e:
            print(f"[coach] plan_parse_error: {e}")
            steps = ["reply_to_user"]

        if "reply_to_user" not in steps:
            steps.append("reply_to_user")
        print(f"[coach] plan: {steps}")

        # Step 2: Execute plan
        proposed_action = None
        estimated_minutes = None
        context_update = None
        field_report = None
        sources = None
        transcript_text = ""
        step_context = []

        for step in steps:
            print(f"[coach] executing_step: {step}")

            if step == "search_corpus":
                query = self._extract_query(messages)
                print(f"[coach] search_query: {query[:200]}")
                corpus_text, corpus_sources, corpus_usage = self.search_corpus(query)
                total_usage = total_usage + corpus_usage
                print(f"[coach] search_results: {len(corpus_sources)} sources, {len(corpus_text)} chars")
                if corpus_text:
                    transcript_text = corpus_text
                    sources = corpus_sources
                    step_context.append(f"Searched corpus, found {len(corpus_sources)} source(s)")

            elif step == "reply_to_user":
                # Build the respond system with or without transcripts
                if transcript_text:
                    reply_system = memory_prefix + RESPOND_SYSTEM.format(
                        transcripts=f"--- COACHING MATERIAL ---\n{transcript_text}"
                    )
                else:
                    reply_system = memory_prefix + RESPOND_SYSTEM.format(transcripts="")

                if step_context:
                    reply_system += "\n\nBackground actions completed: " + "; ".join(step_context)

                reply_result = _call_llm(
                    self.client,
                    system=reply_system,
                    messages=messages,
                    max_tokens=1024,
                )
                total_usage = total_usage + reply_result["usage"]
                reply = reply_result["text"]
                print(f"[coach] reply_len: {len(reply)} chars")

            elif step in STEP_PROMPTS:
                tools = TOOL_MAP.get(step, [])
                step_system = memory_prefix + RESPOND_SYSTEM.format(
                    transcripts=f"--- COACHING MATERIAL ---\n{transcript_text}" if transcript_text else ""
                ) + f"\n\nYour task: {STEP_PROMPTS[step]}"

                step_result = _call_llm(
                    self.client,
                    system=step_system,
                    messages=messages,
                    max_tokens=512,
                    tools=tools,
                )
                total_usage = total_usage + step_result["usage"]
                tool_calls = step_result.get("tool_calls", [])
                print(f"[coach] step {step}: {len(tool_calls)} tool_calls, text: {step_result['text'][:200]}")

                for tc in tool_calls:
                    print(f"[coach] tool_call: {tc['name']}")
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

        print(f"[coach] done: usage={total_usage} sources={sources} context_update={context_update} field_report={'yes' if field_report else 'no'} action={proposed_action}")
        updated_history = messages + [{"role": "assistant", "content": reply}]
        return CoachResponse(
            reply=reply, history=updated_history,
            proposed_action=proposed_action, estimated_minutes=estimated_minutes,
            usage=total_usage, sources=sources, context_update=context_update,
            field_report=field_report,
        )
