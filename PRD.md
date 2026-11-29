# PRD: InTension AI Coach - MVP

## Goal
Conversational AI coach grounded in a dating coach's teachings. As the user describes their situation, the system identifies the most relevant videos, asks clarifying questions to disambiguate if needed, and responds using actual chunks of the coach's transcripts.

---

## File Structure

```
/ai-coach
  urls.txt          ← one YouTube URL per line
  preprocess.py     ← download, transcribe, build index
  chat.py           ← run the coach
  /data
    /audio          ← downloaded MP3s (gitignored)
    /transcripts    ← raw .txt files (gitignored)
    index.json      ← video index (committed)
```

---

## urls.txt

One URL per line. Add more any time and re-run `preprocess.py` — it skips videos already in the index.

```
https://www.youtube.com/watch?v=pbzQORLUxo8
https://www.youtube.com/watch?v=BqYFdCmZf1k
https://www.youtube.com/watch?v=LWSRpGKiD6Q
```

---

## preprocess.py

Runs three steps in sequence for any URL not already in `index.json`:

**Step 1 — Download**
- Use `yt-dlp` to pull audio-only MP3 into `/data/audio`
- Filename: `{video_id}__{title}.mp3`

**Step 2 — Transcribe**
- Run each new MP3 through OpenAI Whisper API
- Save raw transcript to `/data/transcripts/{video_id}.txt`

**Step 3 — Index**
- For each new transcript, call Claude to generate a retrieval-optimized description:

```
You are indexing a dating coaching video for a retrieval system.

Write a 2-3 sentence description that captures:
- The specific scenario or dynamic this video addresses
- The internal state or situation a user would need to be in for this to be relevant
- Any named frameworks or concepts the coach introduces

Be specific — write for retrieval, not comprehension. "Approach anxiety" is not 
specific enough. Describe the exact dynamic.

TITLE: {title}
TRANSCRIPT: {transcript}
```

- Append to `index.json`:
```json
[
  {
    "video_id": "pbzQORLUxo8",
    "title": "How To Get The Girl Who Friendzoned You",
    "description": "...",
    "transcript_file": "pbzQORLUxo8.txt"
  }
]
```

---

## chat.py

Terminal-based conversation loop. Three possible LLM calls per user turn:

**Call 1 — Route**
- Input: conversation so far + full index (titles + descriptions only)
- Returns one of:
  - `NEED_MORE_INFO` + follow-up question — situation too vague
  - `DISAMBIGUATE` + list of candidate video IDs — too close to choose between
  - `MATCHED` + 1-2 video IDs — confident match

**Call 1.5 — Disambiguate** *(only if `DISAMBIGUATE`)*
- Input: candidate videos' titles + descriptions
- Generates one pointed question that distinguishes between them
- Framed around the user's internal experience, not external logistics
  - ✓ "Do you feel more anxious about what to say, or about walking up in the first place?"
  - ✗ "Is this a day approach or a night approach?"
- User answers → appended to conversation → Call 1 re-runs → resolves to `MATCHED`

**Call 2 — Respond** *(only if `MATCHED`)*
- Input: conversation so far + full transcripts of matched videos
- Pulls the most relevant contiguous chunks and responds in the coach's language
- Asks one follow-up diagnostic question if more detail would sharpen the diagnosis

**System prompt for Call 2:**
```
You are an AI dating coach trained on the coach's teachings.
The transcripts of the most relevant videos are below.

HOW TO RESPOND:
- Ground your response in the actual transcript. Pull contiguous chunks where 
  the coach explains the dynamic — do not paraphrase into generic advice.
- Use the coach's exact words where they fit. The user should feel like they're 
  getting the coach's diagnosis, not a summary of it.
- Diagnose what was ACTUALLY happening, not what the user thinks happened.
- Speak directly. No hedging. If the user has the wrong frame, say so first.
- If you still need one more detail to sharpen the diagnosis, ask it.

--- RELEVANT TRANSCRIPTS ---
{transcripts}
```

---

## Success Criteria

- [ ] Adding a URL to `urls.txt` and re-running `preprocess.py` just works
- [ ] Disambiguation questions feel diagnostic, not like search filters
- [ ] Responses contain recognizable coach language, not generic dating advice
- [ ] At least one response triggers the "oh god, that's exactly what I did" reaction

---

## Scaling

Adding the full corpus later requires only:
1. Paste all URLs into `urls.txt`
2. Run `preprocess.py` — it handles the rest incrementally

No architecture changes needed.