"""
Phase 3: Distill transcripts into structured knowledge using Claude.

Usage:
    python 03_distill.py

Requires ANTHROPIC_API_KEY environment variable (or .env file).
Reads all .txt files from transcripts/ and writes distilled .md files to distilled/.
"""

import os
import glob
import anthropic

TRANSCRIPT_DIR = "transcripts"
DISTILLED_DIR = "distilled"

DISTILLATION_PROMPT = """You are extracting structured knowledge from a transcript of a dating coach named Todd Valentine.

Todd's framework is grounded in genuine intent, man-to-woman communication, emotional honesty, and progressive escalation. Do NOT generalize into generic dating advice — extract Todd's specific framing, terminology, and reasoning.

From this transcript, extract:

1. CORE PRINCIPLES — Any explicit or implied rules Todd teaches (e.g. "lead with intent", "don't pre-invalidate yourself")
2. NAMED FRAMEWORKS OR CONCEPTS — Any labeled models or mental frameworks Todd uses
3. COMMON MISTAKES — Things Todd says men do wrong, and why they fail
4. SCENARIO DIAGNOSES — Any specific situation Todd analyzes, what he says is going wrong, and what the correct move is
5. VERBATIM QUOTES — Any particularly sharp or memorable lines that capture a principle concisely

Format as structured markdown. Preserve Todd's voice and terminology.

TRANSCRIPT:
"""


def distill_all():
    os.makedirs(DISTILLED_DIR, exist_ok=True)
    client = anthropic.Anthropic()

    txt_files = sorted(glob.glob(f"{TRANSCRIPT_DIR}/*.txt"))
    if not txt_files:
        print(f"No .txt files found in {TRANSCRIPT_DIR}/")
        return

    for filepath in txt_files:
        basename = os.path.splitext(os.path.basename(filepath))[0]
        out_path = f"{DISTILLED_DIR}/{basename}.md"

        if os.path.exists(out_path):
            print(f"Skipping {basename} (distilled file already exists)")
            continue

        print(f"Distilling: {basename}...")
        with open(filepath) as f:
            transcript = f.read()

        message = client.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=4096,
            messages=[
                {"role": "user", "content": DISTILLATION_PROMPT + transcript}
            ],
        )
        with open(out_path, "w") as out:
            out.write(message.content[0].text)
        print(f"  -> {out_path}")

    print("\nDone.")


if __name__ == "__main__":
    distill_all()
