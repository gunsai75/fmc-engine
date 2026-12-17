"""FMC Engine. Loads settings from a .env file (repo root or current folder) if present.

Uses a small built-in parser (no python-dotenv needed), so it works in any venv.
Tolerates a UTF-8 BOM (Windows Notepad), quotes, `export ` and inline comments.
A variable already set to a non-empty value in the shell wins over .env; an *empty*
shell variable (e.g. `$env:GROQ_API_KEY = ""`) is filled from .env.
"""
import os
import pathlib

ENV_FILES_LOADED: list = []


def _parse(path: pathlib.Path) -> dict:
    out = {}
    for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.lower().startswith("export "):
            line = line[7:].lstrip()
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1]
        elif " #" in v:
            v = v.split(" #", 1)[0].rstrip()
        if k:
            out[k] = v
    return out


def _load_env() -> None:
    root = pathlib.Path(__file__).resolve().parents[1]
    candidates = [root / ".env", pathlib.Path.cwd() / ".env"]
    seen = set()
    for p in candidates:
        try:
            rp = p.resolve()
        except OSError:
            continue
        if rp in seen or not rp.is_file():
            continue
        seen.add(rp)
        try:
            values = _parse(rp)
        except OSError:
            continue
        for k, v in values.items():
            if v and not os.environ.get(k):
                os.environ[k] = v
        ENV_FILES_LOADED.append(str(rp))


_load_env()
