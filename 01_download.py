"""
Phase 1: Download audio from YouTube videos using yt-dlp.

Usage:
    python 01_download.py [URL1] [URL2] [URL3]

If no URLs are provided, uses a default list (edit VIDEOS below).
"""

import subprocess
import sys
import os

# Edit these with your chosen Todd Valentine video URLs
VIDEOS = [
    # "https://www.youtube.com/watch?v=EXAMPLE1",  # Core mindset/intent
    # "https://www.youtube.com/watch?v=EXAMPLE2",  # Conversation/verbals
    # "https://www.youtube.com/watch?v=EXAMPLE3",  # Specific scenario
]

OUTPUT_DIR = "audio"


def download(urls: list[str]):
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    for url in urls:
        print(f"\n--- Downloading: {url} ---")
        subprocess.run(
            [
                "yt-dlp",
                "-x",
                "--audio-format", "mp3",
                "-o", f"{OUTPUT_DIR}/%(title)s.%(ext)s",
                url,
            ],
            check=True,
        )
    print(f"\nDone. Audio files saved to {OUTPUT_DIR}/")


if __name__ == "__main__":
    urls = sys.argv[1:] if len(sys.argv) > 1 else VIDEOS
    if not urls:
        print("No URLs provided. Either pass URLs as arguments or edit VIDEOS in this script.")
        sys.exit(1)
    download(urls)
