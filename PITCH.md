# FMC Engine: pitch outline (≈5 min + 3 min demo)

## 1. The problem (30s)
- In data/CS labs, up to **30% of lab time** goes to OS-specific dependency conflicts, broken package versions and dataset paths that only work on one laptop.
- At our college, experiments are pushed onto paid cloud services because local setup needs heavy troubleshooting. **Lab techs end up mentoring on tech they were never trained in.**
- Grading is inconsistent: "works on my machine" code fails on the instructor's machine, and nobody knows whose environment is right.

## 2. Our solution (30s)
**FMC Engine: Frictionless, Modular, Containerized.** One `lab.yaml` is the single source of truth. From it we build one hashed environment used by every student *and* the grader.
- Students: `fmc doctor` → `fmc start` → `fmc check` → `fmc submit`
- Professors: a live checkpoint dashboard plus one-click identical grading
- AI guide: plain-language help when no lab tech is available

## 3. How it meets the 3 requirements (60s, show the table from the README)
1. **Reproducible environments:** uv lockfile with sha256 hashes → generated Dockerfile → image tagged by env hash.
2. **Dataset paths & versions:** dataset version + SHA-256 + row count, plus detection of machine-specific paths. Auto-restore with `--fix`.
3. **Identical grading:** every submission runs in the same image, with no network, resource limits and read-only official data. Produces a gradebook + CSV + AI feedback.

## 4. Live demo (3 min)
1. Riya's broken laptop → `fmc doctor`: 6 red flags (numpy 2.1, sklearn missing, edited dataset, `C:\` path) → the AI explains → `--fix` + container → all green.
2. `fmc check` → the professor dashboard updates live; the AI gives a hint, not the answer.
3. Grade all 5 submissions in the identical container in about 10s → Kabir's "works on my laptop" path bug is caught, with AI feedback. Then the CSV export.
4. Copilot: describe a lab in one sentence → a draft lab.yaml.
> "No lab tech had to troubleshoot a single laptop."

## 5. Architecture (30s)
CLI (Typer/Rich) → FastAPI + SQLite → environment builder (uv + Docker) → sandboxed grader → Groq LLM (offline fallback). Built on our team's **Phoenix** self-healing CI system: its LLM client, Docker sandbox helpers and API design.

## 6. Impact (30s)
- Lab setup goes from "an hour of troubleshooting" to `fmc doctor` + `fmc start`.
- Fair grading: one environment, with a hash on every grade.
- Lab techs supervise instead of debugging. Students get 24/7 help from the AI guide.
- Runs on free tools (Docker, uv, pytest, Groq free tier). No paid cloud required.

## 7. Roadmap (20s)
Admin role + SSO · multi-course tenancy · LMS / GitHub Classroom export · devcontainers & Codespaces · GPU labs · integrity signals from checkpoint timelines.

## 8. Ask / close (10s)
"FMC Engine makes every lab run the same on every laptop, so teachers teach and students learn."
