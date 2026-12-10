import os
from pathlib import Path
from google import genai
from google.genai import types


def _load_local_env() -> None:
    env_path = Path(__file__).with_name(".env")
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_local_env()

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()

GEMINI_FREE_MODEL_POOL = [
    m.strip()
    for m in os.environ.get(
        "GEMINI_FREE_MODEL_POOL",
        "gemini-4-hydrogen,gemini-3.8-flash,gemini-3.6-flash,gemini-3-flash-preview,gemini-3.5-flash-lite,gemini-3.1-flash-lite",
    ).split(",")
    if m.strip()
]

GEMINI_SYNTHESIS_MODEL = os.environ.get(
    "GEMINI_SYNTHESIS_MODEL",
    GEMINI_FREE_MODEL_POOL[0],
).strip()
GEMINI_FAST_MODEL = os.environ.get("GEMINI_FAST_MODEL", "gemini-3.5-flash-lite").strip()
GEMINI_THINKING_LEVEL = os.environ.get("GEMINI_THINKING_LEVEL", "LOW").strip().upper()
MIN_SECONDS_BETWEEN_CALLS = 3.5
THESPORTSDB_API_KEY = os.environ.get("THESPORTSDB_API_KEY", "123").strip() or "123"


def create_genai_client() -> genai.Client | None:
    if not GEMINI_API_KEY:
        return None
    return genai.Client(
        api_key=GEMINI_API_KEY,
        http_options=types.HttpOptions(timeout=90_000),
    )