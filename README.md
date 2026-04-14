# Todd Valentine AI Coach — MVP

AI dating coach grounded in Todd Valentine's actual teachings, extracted from YouTube videos.

## Setup

```bash
pip install -r requirements.txt
brew install ffmpeg
export ANTHROPIC_API_KEY='your-key'
```

## Usage

1. Add YouTube URLs to `urls.txt` (one per line)
2. Run preprocessing:
   ```bash
   python preprocess.py
   ```
3. Chat:
   ```bash
   python chat.py
   ```

Adding more videos later? Just add URLs to `urls.txt` and re-run `preprocess.py` — it skips videos already indexed.

See [PRD.md](PRD.md) for full project spec.
