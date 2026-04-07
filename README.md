# Todd Valentine AI Coach — MVP

AI dating coach grounded in Todd Valentine's actual teachings, extracted from YouTube videos.

## Pipeline

1. **Download** — `python 01_download.py [URLs]` — downloads audio from YouTube via yt-dlp
2. **Transcribe** — `python 02_transcribe.py` — transcribes audio via OpenAI Whisper API
3. **Distill** — `python 03_distill.py` — extracts structured knowledge via Claude
4. **Chat** — `python 04_chat.py` — terminal chat interface powered by distilled knowledge

## Setup

```bash
pip install -r requirements.txt
export OPENAI_API_KEY="your-key"      # for transcription
export ANTHROPIC_API_KEY="your-key"   # for distillation + chat
```

## Quick Start

```bash
# 1. Download audio from 2-3 Todd Valentine videos
python 01_download.py "https://youtube.com/watch?v=..." "https://youtube.com/watch?v=..."

# 2. Transcribe
python 02_transcribe.py

# 3. Distill into structured knowledge
python 03_distill.py

# 4. Chat
python 04_chat.py
```

See [PRD.md](PRD.md) for full project spec.
