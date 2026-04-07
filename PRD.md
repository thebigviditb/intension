# PRD: Todd Valentine AI Coach — MVP

## Goal
Build a minimal working pipeline that takes 2-3 Todd Valentine YouTube videos, transcribes them, and produces a chat interface where a user can describe a dating scenario and receive advice grounded in Todd's actual teachings.

## Scope
**In:** Download → Transcribe → Distill → Chat interface  
**Out:** Vector DB, RAG pipeline, authentication, UI polish, multi-user support

At MVP scale (2-3 videos), full RAG is overkill. All transcripts fit in a single LLM context window. The distilled knowledge gets passed directly as a system prompt.

---

## Phase 1: Download

**Tool:** `yt-dlp`

Install:
```
pip install yt-dlp
```

Download audio only (no need for video) for 3 manually chosen URLs:
```
yt-dlp -x --audio-format mp3 -o "%(title)s.%(ext)s" [URL]
```

**Video selection guidance:** Pick 2-3 videos that cover different parts of Todd's framework — ideally one on core mindset/intent, one on conversation/verbals, one on a specific scenario type (e.g. same-day lays, text game, or escalation). This gives the distillation pass breadth.

**Output:** 3 MP3 files on local disk.

---

## Phase 2: Transcribe

**Tool:** OpenAI Whisper API (faster than local for 3 videos)

```python
import openai

client = openai.OpenAI(api_key="YOUR_KEY")

for filename in ["video1.mp3", "video2.mp3", "video3.mp3"]:
    with open(filename, "rb") as f:
        transcript = client.audio.transcriptions.create(
            model="whisper-1",
            file=f
        )
    with open(filename.replace(".mp3", ".txt"), "w") as out:
        out.write(transcript.text)
```

**Output:** 3 raw `.txt` transcript files.

---

## Phase 3: Distill

This is the most important step. Raw transcripts have filler, repetition, and unstructured flow. Before building the chat interface, run each transcript through Claude to extract structured knowledge.

**Distillation prompt (run once per transcript):**

```
You are extracting structured knowledge from a transcript of a dating coach named Todd Valentine. 

Todd's framework is grounded in genuine intent, man-to-woman communication, emotional honesty, and progressive escalation. Do NOT generalize into generic dating advice — extract Todd's specific framing, terminology, and reasoning.

From this transcript, extract:

1. CORE PRINCIPLES — Any explicit or implied rules Todd teaches (e.g. "lead with intent", "don't pre-invalidate yourself")
2. NAMED FRAMEWORKS OR CONCEPTS — Any labeled models or mental frameworks Todd uses
3. COMMON MISTAKES — Things Todd says men do wrong, and why they fail
4. SCENARIO DIAGNOSES — Any specific situation Todd analyzes, what he says is going wrong, and what the correct move is
5. VERBATIM QUOTES — Any particularly sharp or memorable lines that capture a principle concisely

Format as structured markdown. Preserve Todd's voice and terminology.

TRANSCRIPT:
[paste transcript]
```

**Output:** 3 distilled `.md` files containing structured knowledge.

---

## Phase 4: Chat Interface

Combine all 3 distilled files into a single system prompt and build a simple chat interface.

**System prompt structure:**
```
You are an AI dating coach trained exclusively on the teachings of Todd Valentine. 

When a user describes a scenario, you:
1. Diagnose what is actually happening (not what the user thinks is happening)
2. Identify the specific mistake or opportunity
3. Recommend the concrete move, grounded in Todd's framework
4. Explain the WHY using Todd's reasoning, not generic logic

You speak directly. No hedging, no life-coach softness. If the user is wrong about something, say so.

Never invent advice Todd didn't teach. If a scenario falls outside the extracted knowledge, say so and reason from first principles of his framework.

--- TODD'S TEACHINGS ---
[paste all 3 distilled .md files here]
```

**Interface options (pick one):**
- **Claude Artifact** — paste system prompt + build a simple React chat UI that calls the Anthropic API. Fastest to ship.
- **OpenAI Playground** — paste system prompt, use GPT-4. Zero code.
- **Simple Python script** — terminal-based chat loop. 20 lines of code.

**Recommended for today:** Claude Artifact with API call. Gives you a shareable link immediately.

---

## Success Criteria for MVP

- [ ] User can type a free-text scenario
- [ ] Response cites or clearly reflects Todd's framework (not generic advice)
- [ ] Response is direct in tone — matches Todd's register
- [ ] At least one response passes the gut-check: "Todd would actually say this"

---

## What This MVP Is NOT

- Not production-ready
- Not scalable beyond ~3-5 videos in context (vector DB needed beyond that)
- Not a product yet — it's a proof of concept to validate that the distillation approach works

---

## Immediate Next Steps

1. Choose 3 videos from Sergio Sorokin's channel (pick diverse topics)
2. Run yt-dlp to download as MP3
3. Transcribe with Whisper
4. Run distillation prompt on each transcript
5. Build chat artifact

Estimated time: 3-5 hours today, mostly waiting on downloads and transcription.
