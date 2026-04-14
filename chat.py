"""
CLI wrapper around the coach backend.

Usage:
    python chat.py

Requires ANTHROPIC_API_KEY environment variable.
Requires data/index.json (run preprocess.py first).
"""

from backend.coach import Coach


def main():
    coach = Coach()
    history: list[dict] = []

    print("Todd Valentine AI Coach")
    print("Type your scenario or question. Type 'quit' to exit.\n")

    while True:
        user_input = input("You: ").strip()
        if not user_input:
            continue
        if user_input.lower() in ("quit", "exit", "q"):
            break

        response = coach.handle_turn(history, user_input)
        history = response.history
        print(f"\nTodd AI: {response.reply}\n")

    print("Goodbye.")


if __name__ == "__main__":
    main()
