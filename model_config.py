"""Central OpenRouter model configuration for every pipeline stage.

The project .env is loaded from this file's directory (not the shell's
current working directory), so CLI and Streamlit use the same setting.
"""
from pathlib import Path
import os

from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent
load_dotenv(PROJECT_DIR / ".env", override=True)

DEFAULT_OPENROUTER_MODEL = "google/gemma-4-26b-a4b-it:free"
OPENROUTER_MODEL = os.getenv(
    "OPENROUTER_MODEL_PRIMARY", DEFAULT_OPENROUTER_MODEL
).strip()

if not OPENROUTER_MODEL:
    raise RuntimeError(
        "OPENROUTER_MODEL_PRIMARY is empty. Set it in the project .env file."
    )

print(f"[config] OpenRouter model: {OPENROUTER_MODEL}")
