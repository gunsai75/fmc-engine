"""FMC Engine. Loads settings from a .env file (repo root or current folder) if present."""
import pathlib

try:
    from dotenv import load_dotenv

    load_dotenv(pathlib.Path(__file__).resolve().parents[1] / ".env", override=False)
    load_dotenv(override=False)  # .env in the current folder (or its parents)
except ImportError:  # python-dotenv is optional
    pass
