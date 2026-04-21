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
    """Call Claude via Bedrock and return the text response."""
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
    return result["content"][0]["text"]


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
            index.append(entry)
        else:
            print("  Step 3: Skipping index (already indexed)")
        save_index(index)
        print(f"  Done: {title}")

    print(f"\nAll done. {len(new_urls)} video(s) processed. Index saved to {INDEX_FILE}")


def generate_tocs_for_existing():
    """Generate TOC for existing indexed videos that don't have sections yet."""
    index = load_index()
    claude_client = boto3.client("bedrock-runtime")
    updated = 0

    for entry in index:
        if "sections" in entry:
            print(f"Skipping {entry['video_id']} (already has TOC)")
            continue
        transcript_path = f"{TRANSCRIPT_DIR}/{entry['transcript_file']}"
        if not os.path.exists(transcript_path):
            print(f"Skipping {entry['video_id']} (transcript missing)")
            continue
        with open(transcript_path) as f:
            transcript = f.read()
        if len(transcript) < TOC_CHAR_THRESHOLD:
            print(f"Skipping {entry['video_id']} (too short: {len(transcript):,} chars)")
            continue

        toc = generate_toc(entry["title"], transcript, claude_client)
        if toc:
            entry["sections"] = toc
            updated += 1

    if updated:
        save_index(index)
        print(f"\nUpdated {updated} video(s) with TOC.")
    else:
        print("No videos needed TOC generation.")


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "--generate-tocs":
        generate_tocs_for_existing()
    else:
        preprocess()
