"""
Phase 2: Transcribe MP3 files using OpenAI Whisper API.

Usage:
    python 02_transcribe.py

Requires OPENAI_API_KEY environment variable (or .env file).
Reads all .mp3 files from audio/ and writes .txt transcripts to transcripts/.
"""

import os
import glob
import openai

AUDIO_DIR = "audio"
TRANSCRIPT_DIR = "transcripts"


def transcribe_all():
    os.makedirs(TRANSCRIPT_DIR, exist_ok=True)
    client = openai.OpenAI()

    mp3_files = sorted(glob.glob(f"{AUDIO_DIR}/*.mp3"))
    if not mp3_files:
        print(f"No .mp3 files found in {AUDIO_DIR}/")
        return

    for filepath in mp3_files:
        basename = os.path.splitext(os.path.basename(filepath))[0]
        out_path = f"{TRANSCRIPT_DIR}/{basename}.txt"

        if os.path.exists(out_path):
            print(f"Skipping {basename} (transcript already exists)")
            continue

        print(f"Transcribing: {basename}...")
        with open(filepath, "rb") as f:
            transcript = client.audio.transcriptions.create(
                model="whisper-1",
                file=f,
            )
        with open(out_path, "w") as out:
            out.write(transcript.text)
        print(f"  -> {out_path}")

    print("\nDone.")


if __name__ == "__main__":
    transcribe_all()
