# daily-broadsheet

An automated, zero-billing local morning newspaper engine that ingests ~85 spectrum-tagged RSS feeds, clusters multi-outlet coverage, synthesizes long-form broadsheet reporting via a free-tier multi-Gemini model rotation pool, and renders a print-style web reader.

## Key Features

- **Multi-Gemini Free-Tier Rotation:** Cycles per story across `gemini-4-hydrogen`, `gemini-3.8-flash`, `gemini-3.6-flash`, `gemini-3-flash-preview`, `gemini-3.5-flash-lite`, and `gemini-3.1-flash-lite` with automatic fallback on rate limits.
- **Specialist Broadsheet Journalism:** Synthesizes 1-source and multi-source clusters into 4–5 thematic sections using a 15-year specialist journalist persona grounded strictly in the provided source text.
- **Political Spectrum & Framing Analysis:** Tracks Left, Center, Right, and Institutional outlet balance per story cluster and contrasts framing across ideological lines.
- **Dedicated Section Desks:** Includes U.S. public transit lead prioritization in *Civic, Rail & Urban Design*, live ESPN scoreboards and injury watch in *Sports Desk*, weekly major U.S. album releases via MusicBrainz in *Music*, and local weather mastheads.
- **Interactive Broadsheet Reader:** Local Flask web UI with live background typesetting progress, edition archives, and reader feedback ranking.

---

## Tech Stack

| Layer | Technology / Library | Purpose |
| :--- | :--- | :--- |
| **Language & Runtime** | Python 3.10+ (`.venv`) | Core application execution environment |
| **IDE & Tooling** | VS Code + Pylance | Static type checking, IntelliSense, and local development environment |
| **AI & Structured Outputs** | `google-genai`, Pydantic v2 | Multi-model Gemini rotation and strict JSON schema validation |
| **Ingestion & Scraping** | `feedparser`, `requests`, `trafilatura`, `BeautifulSoup4` | RSS/Atom parsing, full-article extraction, and OpenGraph hero image resolution |
| **External Data APIs** | ESPN Scoreboard API, MusicBrainz `WS/2` API, Weather API | Live sports scores/logos, weekly U.S. album releases, and daily masthead forecasts |
| **Web Server & UI** | Flask, Werkzeug, Jinja2, HTML5 / CSS3 / Vanilla JS | Background typesetting threads, status polling, and broadsheet newspaper layout |
| **Storage** | Local JSON (`editions/*.json`, `feedback.json`) | Zero-database persistence for daily issues and reader feedback weights |

---

## Architecture Overview

```mermaid
flowchart LR
    RSS["~85 RSS Feeds\n(feedparser + requests)"] --> SCRAPE["Full-Text & og:image\n(trafilatura + bs4)"]
    SCRAPE --> CLUSTER["Jaccard Clustering &\nFeedback Ranking"]
    CLUSTER --> GEMINI["Multi-Gemini Rotation\n(google-genai + Pydantic)"]
    ESPN["ESPN & MusicBrainz APIs"] --> EDITION["editions/edition_YYYY-MM-DD.json"]
    GEMINI --> EDITION
    EDITION --> UI["Flask Web Reader\n(paper_ui.py + paper.html)"]
```

---

## Quick Start

1. **Create and activate a virtual environment:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

2. **Install dependencies:**
   ```powershell
   pip install flask requests feedparser trafilatura beautifulsoup4 google-genai pydantic
   ```

3. **Configure environment variables:**
   Copy `.env.example` to `.env` and add your free Google AI Studio API key:
   ```env
   GEMINI_API_KEY=your_ai_studio_key_here
   GEMINI_FREE_MODEL_POOL=gemini-4-hydrogen,gemini-3.8-flash,gemini-3.6-flash,gemini-3-flash-preview,gemini-3.5-flash-lite,gemini-3.1-flash-lite
   GEMINI_SYNTHESIS_MODEL=gemini-4-hydrogen
   GEMINI_FAST_MODEL=gemini-3.5-flash-lite
   GEMINI_THINKING_LEVEL=LOW
   ```

4. **Launch the broadsheet server:**
   ```powershell
   .\.venv\Scripts\python paper_ui.py
   ```
   Open `http://127.0.0.1:5000` in your browser and click **Typeset Today**.

---

## Project Structure

```text
daily-broadsheet/
├── daily_paper.py        # Main RSS ingestion, clustering, MusicBrainz lookup & Gemini synthesis
├── sports_desk.py        # Sports beat digest, injury watch & ESPN scoreboard integration
├── feed_sources.py       # Feed parsing, tokenization & HTTP helpers
├── feedback_store.py     # Persistent reader rating storage & cluster ranking
├── weather.py            # Daily masthead weather forecast fetcher
├── paper_ui.py           # Flask server, background worker threads & status endpoints
├── settings.py           # Environment loader & Gemini free-tier model pool configuration
├── templates/
│   └── paper.html        # Multi-column broadsheet HTML/CSS/JS frontend
├── editions/             # Generated daily JSON editions (gitignored)
├── .env.example          # Safe environment variable template
└── .gitignore            # Excludes .env, .venv, editions/, and local feedback state
```