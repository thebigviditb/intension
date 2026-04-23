"""
Preprocess pipeline: download audio, transcribe, and build retrieval index.

Usage:
    python preprocess.py

Reads URLs from urls.txt (one per line).
Skips any video already present in data/index.json.
"""

import json
import os
import re
import subprocess

import boto3
import whisper

BEDROCK_MODEL = "global.anthropic.claude-sonnet-4-20250514-v1:0"
PRICE_PER_M_INPUT = 3.0
PRICE_PER_M_OUTPUT = 15.0

# Running totals
_total_input_tokens = 0
_total_output_tokens = 0

URLS_FILE = "urls.txt"
DATA_DIR = "data"
AUDIO_DIR = f"{DATA_DIR}/audio"
TRANSCRIPT_DIR = f"{DATA_DIR}/transcripts"
INDEX_FILE = f"{DATA_DIR}/index.json"

WHISPER_MODEL = "base"  # Options: tiny, base, small, medium, large

TOC_CHAR_THRESHOLD = 15000  # ~20 minutes of transcript

TOC_PROMPT = """You are generating a table of contents for a Todd Valentine dating coaching video transcript.

Read the transcript and identify natural topic shifts in his teaching. Return a JSON array of sections.

For each section:
- section_id: a short unique slug (e.g. "opener-breakdown", "frame-control-explained")
- title: short descriptive title (5-8 words)
- summary: two sentences describing what is covered
- char_start: character offset where this section begins in the transcript
- char_end: character offset where this section ends
- type: "instruction" for teaching/commentary, "infield" for raw interaction/demonstration

Sections should follow conceptual transitions, not fixed sizes. A section can be 500 or 5000 characters depending on the topic.

Cover the ENTIRE transcript with no gaps between sections. The first section's char_start must be 0 and the last section's char_end must equal the transcript length.

Return ONLY the JSON array, no other text.

TITLE: {title}
TRANSCRIPT LENGTH: {length} characters
TRANSCRIPT:
{transcript}"""

INDEX_PROMPT = """You are indexing a Todd Valentine dating coaching video for a retrieval system.

Write a 2-3 sentence description that captures:
- The specific scenario or dynamic this video addresses
- The internal state or situation a user would need to be in for this to be relevant
- Any named frameworks or concepts Todd introduces

Be specific — write for retrieval, not comprehension. "Approach anxiety" is not \
specific enough. Describe the exact dynamic.

TITLE: {title}
TRANSCRIPT: {transcript}"""


def load_index() -> list[dict]:
    if os.path.exists(INDEX_FILE):
        with open(INDEX_FILE) as f:
            return json.load(f)
    return []


def save_index(index: list[dict]):
    with open(INDEX_FILE, "w") as f:
        json.dump(index, f, indent=2)


def get_indexed_ids(index: list[dict]) -> set[str]:
    return {entry["video_id"] for entry in index}


def extract_video_id(url: str) -> str | None:
    match = re.search(r"(?:v=|/)([a-zA-Z0-9_-]{11})", url)
    return match.group(1) if match else None


def get_video_duration(url: str) -> float:
    """Get video duration in minutes via yt-dlp."""
    try:
        result = subprocess.run(
            ["yt-dlp", "--get-duration", url],
            capture_output=True, text=True, check=True,
        )
        raw = result.stdout.strip()
        # Format is H:MM:SS or MM:SS or SS
        parts = raw.split(":")
        parts = [int(p) for p in parts]
        if len(parts) == 3:
            return parts[0] * 60 + parts[1] + parts[2] / 60
        elif len(parts) == 2:
            return parts[0] + parts[1] / 60
        else:
            return parts[0] / 60
    except Exception as e:
        print(f"  Warning: Could not get duration: {e}")
        return 0


def get_video_title(url: str) -> str:
    result = subprocess.run(
        ["yt-dlp", "--get-title", url],
        capture_output=True, text=True, check=True,
    )
    return result.stdout.strip()


def download_audio(url: str, video_id: str, title: str) -> str:
    os.makedirs(AUDIO_DIR, exist_ok=True)
    safe_title = re.sub(r'[^\w\s-]', '', title).strip()
    filename = f"{video_id}__{safe_title}.mp3"
    output_path = f"{AUDIO_DIR}/{filename}"

    if os.path.exists(output_path):
        print(f"  Audio already exists: {filename}")
        return output_path

    subprocess.run(
        [
            "yt-dlp", "-x",
            "--audio-format", "mp3",
            "-o", output_path,
            url,
        ],
        check=True,
    )
    return output_path


def call_bedrock(client, prompt: str, max_tokens: int = 4096) -> str:
    """Call Claude via Bedrock and return the text response. Tracks token usage."""
    global _total_input_tokens, _total_output_tokens
    body = json.dumps({
        "anthropic_version": "bedrock-2023-05-31",
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    })
    response = client.invoke_model(
        modelId=BEDROCK_MODEL,
        contentType="application/json",
        accept="application/json",
        body=body,
    )
    result = json.loads(response["body"].read())
    usage = result.get("usage", {})
    _total_input_tokens += usage.get("input_tokens", 0)
    _total_output_tokens += usage.get("output_tokens", 0)
    return result["content"][0]["text"]


def print_cost_summary():
    cost_input = (_total_input_tokens / 1_000_000) * PRICE_PER_M_INPUT
    cost_output = (_total_output_tokens / 1_000_000) * PRICE_PER_M_OUTPUT
    total = cost_input + cost_output
    print(f"\n--- Cost Summary ---")
    print(f"Input tokens:  {_total_input_tokens:,}")
    print(f"Output tokens: {_total_output_tokens:,}")
    print(f"Input cost:    ${cost_input:.4f}")
    print(f"Output cost:   ${cost_output:.4f}")
    print(f"Total cost:    ${total:.4f}")


def transcribe_audio(audio_path: str, video_id: str, model) -> str:
    os.makedirs(TRANSCRIPT_DIR, exist_ok=True)
    transcript_path = f"{TRANSCRIPT_DIR}/{video_id}.txt"

    if os.path.exists(transcript_path):
        print(f"  Transcript already exists: {video_id}.txt")
        with open(transcript_path) as f:
            return f.read()

    print(f"  Transcribing...")
    result = model.transcribe(audio_path)
    text = result["text"]

    with open(transcript_path, "w") as f:
        f.write(text)
    return text


def generate_toc(title: str, transcript: str, client) -> list[dict] | None:
    """Generate a table of contents for long transcripts. Returns None if too short."""
    if len(transcript) < TOC_CHAR_THRESHOLD:
        return None

    print(f"  Generating table of contents ({len(transcript):,} chars)...")
    raw = call_bedrock(client, TOC_PROMPT.format(
        title=title,
        length=len(transcript),
        transcript=transcript,
    ), max_tokens=4096).strip()
    # Strip markdown code fences if present
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1] if "\n" in raw else raw[3:]
    if raw.endswith("```"):
        raw = raw[:-3]
    raw = raw.strip()

    try:
        sections = json.loads(raw)
        if not isinstance(sections, list) or len(sections) == 0:
            print(f"  Warning: TOC generation returned invalid structure")
            return None
        # Validate sections
        for s in sections:
            if not all(k in s for k in ("section_id", "title", "summary", "char_start", "char_end")):
                print(f"  Warning: Section missing required fields: {s.get('section_id', '?')}")
                return None
            s["char_start"] = int(s["char_start"])
            s["char_end"] = int(s["char_end"])
            if "type" not in s:
                s["type"] = "instruction"
        print(f"  Generated {len(sections)} sections")
        return sections
    except json.JSONDecodeError as e:
        print(f"  Warning: TOC JSON parse error: {e}")
        return None


SUBSECTION_PROMPT = """You are splitting a long section of a Todd Valentine coaching video into subsections.

This section is titled "{section_title}" and covers: {section_summary}

Split it into subsections following natural topic transitions. Each subsection should be at least {min_chars} characters.

Return a JSON array. For each subsection:
- subsection_id: a short unique slug (prefix with the parent section id: "{parent_id}_")
- title: short descriptive title (5-8 words)
- summary: two sentences describing what is covered
- char_start: character offset relative to the START OF THE FULL TRANSCRIPT (the offsets you see below are absolute)
- char_end: character offset relative to the START OF THE FULL TRANSCRIPT

Cover the entire chunk with no gaps. The first subsection's char_start must be {chunk_start} and the last subsection's char_end must be {chunk_end}.

Return ONLY the JSON array, no other text.

SECTION TRANSCRIPT (chars {chunk_start}-{chunk_end}):
{chunk_text}"""

MIN_SUBSECTION_MINUTES = 5


def generate_subsections(section: dict, transcript: str, chars_per_minute: float, client) -> list[dict] | None:
    """Split a long section into subsections. Returns None if not needed."""
    section_chars = section["char_end"] - section["char_start"]
    section_minutes = section_chars / chars_per_minute if chars_per_minute > 0 else 0

    if section_minutes <= 20:
        return None

    min_chars = int(MIN_SUBSECTION_MINUTES * chars_per_minute)
    chunk_text = transcript[section["char_start"]:section["char_end"]]

    print(f"    Splitting section '{section['section_id']}' ({section_minutes:.0f} min) into subsections...")
    raw = call_bedrock(client, SUBSECTION_PROMPT.format(
        section_title=section["title"],
        section_summary=section["summary"],
        parent_id=section["section_id"],
        min_chars=min_chars,
        chunk_start=section["char_start"],
        chunk_end=section["char_end"],
        chunk_text=chunk_text,
    ), max_tokens=4096).strip()

    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1] if "\n" in raw else raw[3:]
    if raw.endswith("```"):
        raw = raw[:-3]
    raw = raw.strip()

    try:
        subsections = json.loads(raw)
        if not isinstance(subsections, list) or len(subsections) == 0:
            print(f"    Warning: Subsection generation returned invalid structure")
            return None
        for s in subsections:
            if not all(k in s for k in ("subsection_id", "title", "summary", "char_start", "char_end")):
                print(f"    Warning: Subsection missing required fields: {s.get('subsection_id', '?')}")
                return None
            s["char_start"] = int(s["char_start"])
            s["char_end"] = int(s["char_end"])
        print(f"    Generated {len(subsections)} subsections")
        return subsections
    except json.JSONDecodeError as e:
        print(f"    Warning: Subsection JSON parse error: {e}")
        return None


def split_long_sections(sections: list[dict], transcript: str, total_duration_minutes: float, client):
    """Check each section and generate subsections for any that exceed 20 minutes."""
    if total_duration_minutes <= 0:
        return
    chars_per_minute = len(transcript) / total_duration_minutes

    for section in sections:
        if "subsections" in section:
            continue
        subsections = generate_subsections(section, transcript, chars_per_minute, client)
        if subsections:
            section["subsections"] = subsections


def generate_description(title: str, transcript: str, client) -> str:
    print(f"  Generating index description...")
    return call_bedrock(client, INDEX_PROMPT.format(title=title, transcript=transcript), max_tokens=512)


def preprocess():
    if not os.path.exists(URLS_FILE):
        print(f"No {URLS_FILE} found. Create it with one YouTube URL per line.")
        return

    with open(URLS_FILE) as f:
        urls = list(dict.fromkeys(
            line.strip() for line in f if line.strip() and not line.startswith("#")
        ))

    if not urls:
        print(f"{URLS_FILE} is empty.")
        return

    index = load_index()
    indexed_ids = get_indexed_ids(index)

    # Filter to new URLs or URLs with missing transcripts
    new_urls = []
    retranscribe_urls = []
    for url in urls:
        vid = extract_video_id(url)
        if not vid:
            continue
        if vid not in indexed_ids:
            new_urls.append((url, vid))
        elif not os.path.exists(f"{TRANSCRIPT_DIR}/{vid}.txt"):
            retranscribe_urls.append((url, vid))
            print(f"Re-processing {vid} (transcript missing locally)")
        else:
            print(f"Skipping {vid} (already indexed)")

    # Combine both lists
    new_urls = new_urls + retranscribe_urls

    if not new_urls:
        print("All videos already indexed. Nothing to do.")
        return

    print(f"\nProcessing {len(new_urls)} new video(s)...\n")

    # Load models once
    print(f"Loading Whisper '{WHISPER_MODEL}' model...")
    whisper_model = whisper.load_model(WHISPER_MODEL)
    claude_client = boto3.client("bedrock-runtime")

    for url, video_id in new_urls:
        print(f"\n--- {video_id} ---")

        # Step 1: Download
        print("  Step 1: Downloading audio...")
        title = get_video_title(url)
        duration = get_video_duration(url)
        audio_path = download_audio(url, video_id, title)

        # Step 2: Transcribe
        print("  Step 2: Transcribing...")
        transcript = transcribe_audio(audio_path, video_id, whisper_model)

        # Step 3: Index (skip if already in index, e.g. retranscribe)
        if video_id not in indexed_ids:
            print("  Step 3: Indexing...")
            description = generate_description(title, transcript, claude_client)
            entry = {
                "video_id": video_id,
                "title": title,
                "description": description,
                "transcript_file": f"{video_id}.txt",
            }
            # Step 4: Generate TOC for long videos
            toc = generate_toc(title, transcript, claude_client)
            if toc:
                entry["sections"] = toc
                # Step 5: Split long sections into subsections
                if duration > 0:
                    split_long_sections(toc, transcript, duration, claude_client)
            index.append(entry)
        else:
            print("  Step 3: Skipping index (already indexed)")
        save_index(index)
        print(f"  Done: {title}")

    print(f"\nAll done. {len(new_urls)} video(s) processed. Index saved to {INDEX_FILE}")

    # Auto-generate TOC for any indexed videos that are missing it
    _backfill_tocs(index, claude_client)

    print_cost_summary()


def _backfill_tocs(index: list[dict], claude_client=None):
    """Generate TOC and subsections for existing indexed videos that need them."""
    if claude_client is None:
        claude_client = boto3.client("bedrock-runtime")

    updated = 0
    for entry in index:
        transcript_path = f"{TRANSCRIPT_DIR}/{entry['transcript_file']}"
        if not os.path.exists(transcript_path):
            continue
        with open(transcript_path) as f:
            transcript = f.read()

        # Generate TOC if missing
        if "sections" not in entry:
            if len(transcript) < TOC_CHAR_THRESHOLD:
                continue
            toc = generate_toc(entry["title"], transcript, claude_client)
            if toc:
                entry["sections"] = toc
                updated += 1

        # Generate subsections for long sections that don't have them
        if "sections" in entry:
            # Estimate duration from transcript length (~750 chars/min for Whisper base)
            estimated_duration = len(transcript) / 750
            needs_subsections = any(
                "subsections" not in s and (s["char_end"] - s["char_start"]) / (len(transcript) / max(estimated_duration, 1)) > 20
                for s in entry["sections"]
            )
            if needs_subsections:
                split_long_sections(entry["sections"], transcript, estimated_duration, claude_client)
                updated += 1

    if updated:
        save_index(index)
        print(f"\nUpdated TOC/subsections for {updated} video(s).")


if __name__ == "__main__":
    try:
        preprocess()
    except Exception as e:
        print(f"\nError: {e}")
        print_cost_summary()
        raise

    # Sync to Google Drive for Supermemory
    try:
        from sync_drive import sync as sync_drive
        print("\nSyncing to Google Drive...")
        sync_drive()
    except Exception as e:
        print(f"Drive sync skipped: {e}")
