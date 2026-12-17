# FMC Engine: Frictionless Modular & Containerized Engine

**Reproducible data/CS labs without a lab tech troubleshooting every laptop.**
One `lab.yaml` defines the experiment. FMC Engine turns it into a pinned, hashed container image. It checks each student's machine and datasets, tracks checkpoint progress live for the professor, and grades every submission in the *identical* environment. A built-in AI guide explains problems in plain language when no lab tech is around.

> PS 5.10: Experiment Reproducibility & Environment Configuration Friction in Data/CS Labs

![Live progress](docs/screenshots/live.png)

## Required functionalities → FMC features

| # | Required functionality | FMC Engine feature | Where |
|---|---|---|---|
| 1 | **Package dependencies into reproducible environments** | `fmc build`: lab.yaml → `uv pip compile` lockfile (every transitive dep pinned **with sha256 hashes**) → generated Dockerfile → image tagged by **env hash** (same hash = identical env for every student and the grader). `fmc start` opens the lab inside that image. | `fmc/envbuilder.py`, `fmc/labspec.py` |
| 2 | **Validate dataset paths and versions** | `fmc doctor`: checks the Python version, every pinned package, each dataset's **existence, version, SHA-256 and row count**, and scans code for **machine-specific paths** (`C:\Users\…`, `/Users/…`, `~/…`). Red/green report plus an AI explanation in plain English. `--fix` restores official datasets from the server. `--container` verifies the lab image. | `fmc/doctor.py` |
| 3 | **Run submissions in an identical grading setup** | `fmc grade` / the dashboard's *Grade all* button runs every submission in the **same image**, with no network, CPU/memory limits, read-only official data and hidden tests. Produces a gradebook (dashboard + CSV), per-test points, static issues and AI-suggested feedback. | `fmc/grader.py`, `fmc/runner.py` |

**Plus:** live checkpoint tracking (`fmc check` → professor dashboard), an AI student guide (hints without answers), and an AI instructor copilot (drafts lab.yaml + a student guide from a description).

## Web portals (login)

Open http://localhost:8000 and sign in (demo accounts, password = user name; real auth is on the roadmap):

| Account | Portal |
|---|---|
| `prof` | **Professor portal** for class *CS305 · Section A* (50 students): live checkpoint matrix, gradebook, and **Lab config & Copilot**. Edit the assignment's environment (Python, pinned packages, datasets), or ask the Copilot ("upgrade to numpy 2.1.3 and add matplotlib"), then **Save & rebuild environment for the class**. |
| `riya`, `kabir`, `aarav`, … | **Student portal**: the assignment plus the exact environment set by the professor. **Open sandbox** starts JupyterLab inside the lab image with the student's workspace. **Check & submit** runs the **AI compatibility agent**. |

**AI compatibility agent** (`fmc/compat.py`): on submit, the student's code runs against the professor's configuration (same image, official dataset, checkpoint tests), and the agent scans it for machine-specific paths. If something fails for *environment* reasons (laptop-only paths, APIs missing in the pinned versions, imports), the LLM (or a deterministic rule fallback) proposes a fix limited to compatibility. The fix is guarded against large rewrites. The agent shows a diff, re-runs it in the container, and submits it marked **"🤖 AI-fixed env"** so the professor can view the diff. **Solution logic is never changed:** logic failures are reported, not fixed, so grades reflect the student's work.

![Student submit](docs/screenshots/student_submit.png)

> Note: saving a config in the portal writes `examples/<lab>/lab.yaml`. Run `git checkout examples` to restore the demo lab.

## Architecture

```
Professor (dashboard)                          Student (CLI)
  │ edits / AI-drafts lab.yaml                   │ fmc join · doctor · start · check · submit
  ▼                                              ▼
FastAPI server (server/app.py) ── SQLite: labs, students, checkpoints, doctor reports, submissions, grades
  │  grading worker thread           ▲ progress + doctor reports
  ▼                                  │
Environment Builder: lab.yaml → requirements.lock (uv, hashed) → Dockerfile → image fmc/<lab>:<env-hash>
  │
  ├─ Grader: every submission in the SAME image → pytest per grading test → gradebook / CSV
  └─ AI (Groq via Phoenix llm client, offline rule fallback): doctor explanations, hints, feedback, lab drafting
```

## Quick start

Requires Python 3.10+, Docker Desktop and [uv](https://docs.astral.sh/uv/) (recommended).

```bash
uv venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
uv pip install -e .
export GROQ_API_KEY=...                     # optional: AI uses offline rules without it

# 1. Professor: build the reproducible environment (cached afterwards)
cd examples/iris-lab && fmc build && cd ../..

# 2. Start the server + dashboard → http://localhost:8000
FMC_LABS_DIR=examples uvicorn server.app:app --port 8000
```

**Windows (PowerShell):**

```powershell
uv venv; .\.venv\Scripts\Activate.ps1
uv pip install -e .
$env:GROQ_API_KEY = "..."                   # optional
cd examples\iris-lab; fmc build; cd ..\..
$env:FMC_LABS_DIR = "examples"; uvicorn server.app:app --port 8000
# second terminal (venv activated):
.\demo\reset.ps1
cd demo-ws\riya; fmc join --student riya; fmc doctor --python .venv-laptop\Scripts\python.exe
```

Docker Desktop must be running (WSL2 backend). If PowerShell blocks scripts: `Set-ExecutionPolicy -Scope Process Bypass`.

Settings: copy `.env.example` to `.env` (`copy .env.example .env` on Windows) and fill in `GROQ_API_KEY`. The server and CLI load it automatically, and `.env` is git-ignored.

Environment variables: `GROQ_API_KEY` / `GROQ_MODEL` (AI), `FMC_SERVER` (default `http://localhost:8000`), `FMC_STUDENT`, `FMC_BASE_IMAGE` (override the `python:<ver>-slim` base, e.g. `mirror.gcr.io/library/python:3.11-slim` if Docker Hub rate-limits you), `FMC_PIP_CERT` (campus proxy CA for builds), `FMC_OFFLINE=1` (force offline AI).

## Demo (≈3 min)

Preparation (second terminal): `./demo/reset.sh` (Windows: `.\demo\reset.ps1`). This simulates a class of 4 students doing the lab in the container, plus Kabir, who submits code that "works on my laptop". It also creates Riya's **broken laptop** in `demo-ws/riya`.

1. **Student env check.** `cd demo-ws/riya && fmc join --student riya && fmc doctor --python .venv-laptop/bin/python` (Windows: `.venv-laptop\Scripts\python.exe`)
   → red: numpy 2.1.3 ≠ 1.26.4, pandas drift, scikit-learn missing, dataset sha256/row mismatch, `C:\Users\Riya\…` path, with the AI guide explaining each fix.
   Then run `fmc doctor --fix --container` (the dataset is restored and the lab container is all green), fix the path in `solution.py` to `data/iris.csv`, and run `fmc doctor --container` → **ALL GREEN**.
2. **Sandbox + checkpoints.** `fmc start --jupyter` opens the lab sandbox: the identical container with the student's folder mounted, served as JupyterLab at http://localhost:8888/lab?token=fmc. The student edits `solution.py` (or uses the terminal) there. Nothing is installed on the laptop.
   Then `fmc check` runs the checkpoints in the lab container. The professor dashboard updates live, and failing checkpoints get an AI hint (no answers given away).
3. **Identical grading.** `fmc submit`, then on the dashboard go to *Gradebook → Grade all submissions in identical container*. Kabir's `C:\` path bug is caught (0/10 + a "hardcoded path" flag + AI feedback). Download the CSV.
4. **Copilot.** In the *Lab config & Copilot* tab, describe a new lab and get a draft lab.yaml + student guide.

5. **Portals.** Log in as `riya` → **Check & submit**: her `C:\Users\Riya\…` path fails in the professor's environment, the AI agent fixes only that line (diff shown), re-runs (0 → 4/4) and submits it marked AI-fixed. Log in as `prof` → Gradebook → Grade all → Riya's row shows "🤖 AI-fixed env (view diff)". Then Lab config → Copilot "upgrade numpy…" → Save & rebuild.

Close: *"No lab tech had to troubleshoot a single laptop."*

See [PITCH.md](PITCH.md) for the pitch outline.

## CLI reference

| Command | Who | What |
|---|---|---|
| `fmc build [--force]` | Professor | lock + Dockerfile + image |
| `fmc publish` | Professor | register lab.yaml with the server |
| `fmc grade <submissions-dir>` | Professor | batch grade in the lab image → `gradebook.csv` |
| `fmc draft "<description>"` | Professor | AI-draft a lab.yaml + guide |
| `fmc join --student <id>` | Student | link this lab folder to you + the server |
| `fmc doctor [--fix] [--container] [--python PATH]` | Student | environment + dataset + path validation |
| `fmc start [--jupyter]` | Student | open the identical container with your files mounted |
| `fmc check` | Student | run checkpoint tests, report progress, get a hint |
| `fmc submit` | Student | upload your solution |

## lab.yaml

See [`examples/iris-lab/lab.yaml`](examples/iris-lab/lab.yaml): python version, pinned packages, datasets (path + version + sha256 + rows), checkpoints (title + pytest file + hint) and grading tests (pytest node id + points).

## Built on Phoenix

FMC Engine reuses parts of [Phoenix Self-Healing Software System](https://github.com/Rudranshhhhh/Phoenix-Self-Healing-Software-System) (MIT):

| Phoenix | FMC Engine |
|---|---|
| `agent/ai/llm_engine/client.py` (Groq client with retries and graceful degradation) | `fmc/llm/groq_client.py` (copied) |
| `agent/sandbox/docker_runner.py` helpers (`_docker_available`, `_run_cmd`, `_slug`, `_stop_and_remove_container`, `_remove_image`) | `fmc/sandbox/docker_utils.py` (copied), used by the builder and runner |
| Docker sandbox hardening (non-privileged, isolated, always cleaned up) | `fmc/runner.py` (no network, CPU/memory limits, timeout kill) |
| Mock LLM client for offline demos | offline rule fallback in `fmc/llm/assistant.py` |
| `phoenix-api` FastAPI app + stores + background agent jobs | `server/app.py` (SQLite stores, grading worker thread) |

## Roadmap

Admin role and real auth (the role switcher is a demo stub) · multi-lab tenancy · GitHub Classroom / LMS export · devcontainer + Codespaces / cloud lab runners · GPU labs · plagiarism signals from checkpoint timelines.
