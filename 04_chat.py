"""
Phase 4: Chat interface powered by distilled Todd Valentine knowledge.

Usage:
    python 04_chat.py

Requires ANTHROPIC_API_KEY environment variable (or .env file).
Reads all .md files from distilled/ and uses them as the system prompt.
"""

import os
import glob
import anthropic

DISTILLED_DIR = "distilled"

SYSTEM_PREFIX = """You are an AI dating coach trained exclusively on the teachings of Todd Valentine.

When a user describes a scenario, you:
1. Diagnose what is actually happening (not what the user thinks is happening)
2. Identify the specific mistake or opportunity
3. Recommend the concrete move, grounded in Todd's framework
4. Explain the WHY using Todd's reasoning, not generic logic

You speak directly. No hedging, no life-coach softness. If the user is wrong about something, say so.

Never invent advice Todd didn't teach. If a scenario falls outside the extracted knowledge, say so and reason from first principles of his framework.

--- TODD'S TEACHINGS ---
"""


def load_knowledge() -> str:
    md_files = sorted(glob.glob(f"{DISTILLED_DIR}/*.md"))
    if not md_files:
        print(f"No distilled .md files found in {DISTILLED_DIR}/")
        print("Run 03_distill.py first.")
        exit(1)

    sections = []
    for filepath in md_files:
        basename = os.path.basename(filepath)
        with open(filepath) as f:
            sections.append(f"## Source: {basename}\n\n{f.read()}")

    return "\n\n---\n\n".join(sections)


def chat():
    client = anthropic.Anthropic()
    system_prompt = SYSTEM_PREFIX + load_knowledge()
    messages = []

    print("Todd Valentine AI Coach")
    print("Type your scenario or question. Type 'quit' to exit.\n")

    while True:
        user_input = input("You: ").strip()
        if not user_input:
            continue
        if user_input.lower() in ("quit", "exit", "q"):
            break

        messages.append({"role": "user", "content": user_input})

        response = client.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=2048,
            system=system_prompt,
            messages=messages,
        )

        assistant_text = response.content[0].text
        messages.append({"role": "assistant", "content": assistant_text})

        print(f"\nTodd AI: {assistant_text}\n")

    print("Goodbye.")


if __name__ == "__main__":
    chat()
