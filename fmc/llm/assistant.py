"""FMC AI assistant: student guide + instructor copilot.

Uses the Groq client from Phoenix when GROQ_API_KEY is set; otherwise falls
back to a deterministic rule-based "mock" (same idea as Phoenix's mock_client)
so the demo works offline.
"""
from __future__ import annotations

import json
import os
import re
from typing import Optional

STUDENT_SYSTEM = (
    "You are FMC Guide, a patient lab assistant for university data-science students. "
    "Explain problems in plain, friendly language a first-year student understands. "
    "Give concrete next steps and short commands. NEVER give the full solution code for a "
    "checkpoint: give hints, point to the right function or concept, and at most a one-line example "
    "that is not the answer. Keep answers under 120 words. Use short bullet points."
)

INSTRUCTOR_SYSTEM = (
    "You are FMC Copilot, an assistant for university lab instructors. Be precise and concise."
)

LAB_SCHEMA_EXAMPLE = """id: short-kebab-id
title: "Lab N: ..."
course: "..."
description: >
  ...
entrypoint: solution.py
environment:
  python: "3.11"
  packages:
    - numpy==1.26.4
    - pandas==2.2.2
  jupyter: false
datasets:
  - name: mydata
    path: data/mydata.csv
    version: "1.0"
    sha256: null
checkpoints:
  - id: cp1
    title: ...
    test: tests/checkpoints/test_cp1_xxx.py
    hint: ...
grading:
  - test: tests/grading/test_grading.py::test_xxx
    points: 2
    description: ...
grading_timeout_seconds: 60
"""

_client = None


def _llm():
    global _client
    if os.environ.get("FMC_OFFLINE") == "1" or not os.environ.get("GROQ_API_KEY"):
        return None
    if _client is None:
        try:
            from .groq_client import GroqLLMClient
            _client = GroqLLMClient(max_tokens=900)
        except Exception:
            return None
    return _client


def _strip_think(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


def ask(user_prompt: str, system: str, max_tokens: int = 600) -> Optional[str]:
    c = _llm()
    if not c:
        return None
    out = c.complete(user_prompt=user_prompt, system_prompt=system, max_tokens=max_tokens)
    return _strip_think(out) if out else None


def source_label() -> str:
    return "groq" if _llm() else "offline-rules"


# --------------------------------------------------------------------------- #
# Student guide                                                               #
# --------------------------------------------------------------------------- #
def explain_doctor(lab_title: str, issues: list[dict]) -> str:
    if not issues:
        return "Everything matches the lab environment. You're good to go!"
    prompt = (
        f"Lab: {lab_title}\nThe environment check (fmc doctor) found these problems on the "
        f"student's laptop:\n{json.dumps(issues, indent=2)}\n\n"
        "Explain each problem in plain language and give the exact fix. Mention that `fmc start` "
        "runs the lab inside the identical container, which avoids all local setup problems."
    )
    return ask(prompt, STUDENT_SYSTEM) or _rule_doctor(issues)


def _rule_doctor(issues: list[dict]) -> str:
    lines = []
    for i in issues:
        kind = i.get("kind")
        if kind == "package_version":
            lines.append(f"- **{i['name']}** is {i['found']} on your laptop but the lab needs {i['expected']}. "
                         f"Different versions can change results or break code. Fix: `pip install {i['name']}=={i['expected']}`.")
        elif kind == "package_missing":
            lines.append(f"- **{i['name']}** is not installed. Fix: `pip install {i['name']}=={i['expected']}`.")
        elif kind == "python_version":
            lines.append(f"- You're on Python {i['found']}, the lab uses {i['expected']}. Easiest fix: run `fmc start` so the lab runs in the lab container.")
        elif kind == "dataset_hash":
            lines.append(f"- Your copy of **{i['name']}** is different from the official v{i['expected_version']} file "
                         "(it was edited, re-saved by Excel, or is an old version). Fix: `fmc doctor --fix` re-downloads the official copy.")
        elif kind == "dataset_missing":
            lines.append(f"- The dataset **{i['name']}** is missing at `{i['path']}`. Fix: `fmc doctor --fix`.")
        elif kind == "dataset_rows":
            lines.append(f"- **{i['name']}** has {i['found']} rows, expected {i['expected']}. Restore it with `fmc doctor --fix`.")
        elif kind == "hardcoded_path":
            lines.append(f"- `{i['file']}` line {i['line']} uses a path that only exists on your computer (`{i['path']}`). "
                         f"It will fail on the grader and on other laptops. Use the relative path `{i.get('suggest', 'data/<file>')}` instead.")
        else:
            lines.append(f"- {i.get('message', kind)}")
    lines.append("\nTip: `fmc start` opens the lab in the exact same container the grader uses, so none of this can happen there.")
    return "\n".join(lines)


def checkpoint_hint(lab_title: str, checkpoint: dict, error: str, code: str = "") -> str:
    prompt = (
        f"Lab: {lab_title}\nCheckpoint: {checkpoint.get('title')}\n"
        f"Instructor hint: {checkpoint.get('hint', '')}\n"
        f"Test failure output:\n{error[-2500:]}\n\n"
        f"Student code (may be partial):\n{code[-3000:]}\n\n"
        "Explain what the error means and give a hint for the next step without writing the solution."
    )
    out = ask(prompt, STUDENT_SYSTEM)
    if out:
        return out
    e = error or ""
    if "NotImplementedError" in e:
        tip = "You haven't implemented this function yet: replace the `raise NotImplementedError` line."
    elif "FileNotFoundError" in e:
        tip = "Python can't find the data file. Use the relative path `data/iris.csv`, not a path from your own computer."
    elif "ModuleNotFoundError" in e:
        tip = "A package is missing. Run `fmc doctor` to see what is missing, or work inside `fmc start`."
    elif "AssertionError" in e:
        m = re.search(r"AssertionError: (.*)", e)
        tip = f"Your function runs but the result isn't right yet: {m.group(1) if m else 'check the expected output'}."
    else:
        tip = "Read the last line of the error first: it usually names the exact problem."
    return f"- {tip}\n- Hint from your instructor: {checkpoint.get('hint', '')}"


# --------------------------------------------------------------------------- #
# Instructor copilot                                                          #
# --------------------------------------------------------------------------- #
def draft_lab(description: str) -> dict:
    prompt = (
        "Draft an FMC Engine lab from the instructor's description below. Return ONLY JSON with keys "
        "`lab_yaml` (a YAML string following exactly this schema; pin every package with ==; 3-5 "
        "checkpoints; 3-5 grading tests whose points sum to 10) and `guide_md` (a numbered step-by-step "
        "student guide in Markdown, one step per checkpoint, no solutions).\n\nSchema:\n"
        f"{LAB_SCHEMA_EXAMPLE}\nInstructor description:\n{description}"
    )
    out = ask(prompt, INSTRUCTOR_SYSTEM, max_tokens=2000)
    if out:
        m = re.search(r"\{.*\}", out, flags=re.S)
        if m:
            try:
                data = json.loads(m.group(0))
                if "lab_yaml" in data:
                    data["source"] = "groq"
                    return data
            except json.JSONDecodeError:
                pass
    return {"lab_yaml": _template_lab(description), "guide_md": _template_guide(), "source": "offline-template"}


_KNOWN_PINS = {"numpy": "1.26.4", "pandas": "2.2.2", "scikit-learn": "1.5.1", "matplotlib": "3.9.2",
               "seaborn": "0.13.2", "scipy": "1.14.1", "torch": "2.4.1", "nltk": "3.9.1"}
_KEYWORDS = {"sklearn": "scikit-learn", "scikit": "scikit-learn", "regression": "scikit-learn",
             "classif": "scikit-learn", "plot": "matplotlib", "matplotlib": "matplotlib", "seaborn": "seaborn",
             "scipy": "scipy", "torch": "torch", "neural": "torch", "nltk": "nltk", "text": "nltk"}


def _template_lab(description: str) -> str:
    """Offline copilot: keyword-driven draft (Groq produces a richer one when configured)."""
    import yaml
    d = description.lower()
    pkgs = {"numpy", "pandas"} | {pkg for kw, pkg in _KEYWORDS.items() if kw in d}
    slug = "-".join(re.findall(r"[a-z0-9]+", d)[:4]) or "new-lab"
    steps = ["Load the dataset", "Clean missing values"]
    if "plot" in d or "visual" in d or "distribution" in d:
        steps.append("Visualise the distributions")
    if "regression" in d:
        steps.append("Fit a regression model")
    elif "classif" in d:
        steps.append("Train a classifier")
    else:
        steps.append("Summarise the results")
    lab = {
        "id": slug, "title": description.split(".")[0][:70], "course": "", "description": description,
        "entrypoint": "solution.py",
        "environment": {"python": "3.11", "packages": sorted(f"{p}=={_KNOWN_PINS[p]}" for p in pkgs), "jupyter": False},
        "datasets": [{"name": "data", "path": "data/data.csv", "version": "1.0", "sha256": None}],
        "checkpoints": [{"id": f"cp{i}", "title": t, "test": f"tests/checkpoints/test_cp{i}.py",
                         "hint": "Use paths relative to the lab folder."} for i, t in enumerate(steps, 1)],
        "grading": [{"test": f"tests/grading/test_grading.py::test_cp{i}", "points": round(10 / len(steps), 1),
                     "description": t} for i, t in enumerate(steps, 1)],
        "grading_timeout_seconds": 60,
    }
    return yaml.safe_dump(lab, sort_keys=False, allow_unicode=True)


def _template_guide(steps_yaml: str = "") -> str:
    return ("1. Run `fmc doctor` and fix anything red.\n2. Run `fmc start` to open the lab container.\n"
            "3. Complete each checkpoint in solution.py and run `fmc check` after each one.\n"
            "4. Run `fmc submit` when all checkpoints are green.")


def grading_feedback(lab_title: str, student: str, results: list[dict], issues: list[dict], log_tail: str) -> str:
    prompt = (
        f"Lab: {lab_title}\nStudent: {student}\nGrading test results: {json.dumps(results)}\n"
        f"Static issues found: {json.dumps(issues)}\nTest log tail:\n{log_tail[-2000:]}\n\n"
        "Write 2-3 sentences of constructive feedback for the student and, if points were lost, "
        "the single most important fix. Do not exceed 70 words."
    )
    out = ask(prompt, INSTRUCTOR_SYSTEM, max_tokens=250)
    if out:
        return out
    failed = [r for r in results if not r.get("passed")]
    if any(i.get("kind") == "hardcoded_path" for i in issues):
        p = next(i for i in issues if i.get("kind") == "hardcoded_path")
        return (f"Code depends on a file path that only exists on your laptop (`{p['path']}`), so it crashed in the "
                "grading environment and every test that loads data failed. Use `data/iris.csv` and resubmit.")
    if not failed:
        return "All grading tests pass in the reference environment. Clean, reproducible work."
    names = ", ".join(r["description"] or r["test"] for r in failed)
    return f"Lost points on: {names}. Re-run `fmc check` locally inside `fmc start` and compare with the checkpoint hints."


def adjust_lab(current_yaml: str, instruction: str) -> dict:
    """Instructor copilot: apply a plain-English change to the current lab.yaml."""
    prompt = (f"Current lab.yaml:\n```yaml\n{current_yaml}\n```\nInstructor request: {instruction}\n\n"
              "Apply the request. Keep the same schema and every unrelated field unchanged; pin packages with ==. "
              "Return ONLY the full updated YAML in one ```yaml block, then one line starting with 'NOTE:' "
              "explaining compatibility risks for students (e.g. API changes between versions).")
    out = ask(prompt, INSTRUCTOR_SYSTEM, max_tokens=1800)
    if out:
        m = re.search(r"```(?:yaml)?\n(.*?)```", out, flags=re.S)
        note = re.search(r"NOTE:(.*)", out)
        if m:
            return {"lab_yaml": m.group(1), "note": note.group(1).strip() if note else "", "source": "groq"}
    return _rule_adjust(current_yaml, instruction)


def _rule_adjust(current_yaml: str, instruction: str) -> dict:
    import yaml
    data = yaml.safe_load(current_yaml)
    env = data.setdefault("environment", {})
    pkgs = env.setdefault("packages", [])
    notes = []
    ins = instruction.lower()
    m = re.search(r"python\s*(3\.\d+)", ins)
    if m:
        env["python"] = m.group(1)
        notes.append(f"Python → {m.group(1)}")
    for name, ver in re.findall(r"([a-z][a-z0-9_\-]+)\s*(?:==|to|version)?\s*v?(\d+\.\d+(?:\.\d+)?)", ins):
        if name in ("python", "to", "version"):
            continue
        name = "scikit-learn" if name in ("sklearn", "scikit") else name
        pkgs[:] = [p for p in pkgs if p.split("==")[0].lower() != name]
        pkgs.append(f"{name}=={ver}")
        notes.append(f"{name} → {ver}")
    for name in re.findall(r"add\s+([a-z][a-z0-9_\-]+)", ins):
        if name in _KNOWN_PINS and not any(p.startswith(name + "==") for p in pkgs):
            pkgs.append(f"{name}=={_KNOWN_PINS[name]}")
            notes.append(f"added {name}")
    if "jupyter" in ins:
        env["jupyter"] = "no jupyter" not in ins and "disable" not in ins
        notes.append(f"jupyter {'on' if env['jupyter'] else 'off'}")
    pkgs.sort()
    return {"lab_yaml": yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
            "note": ("Changed: " + ", ".join(notes) + ". Rebuild the image so all students get it.") if notes
            else "No change recognised offline; set GROQ_API_KEY for free-form edits.",
            "source": "offline-rules"}


# Known-good pins per Python version (prebuilt wheels on Linux x86_64/aarch64).
_COMPAT_PINS = {
    "3.10": {"numpy": "1.26.4", "pandas": "2.2.2", "scikit-learn": "1.5.1", "matplotlib": "3.9.2", "scipy": "1.14.1"},
    "3.11": {"numpy": "1.26.4", "pandas": "2.2.2", "scikit-learn": "1.5.1", "matplotlib": "3.9.2", "scipy": "1.14.1"},
    "3.12": {"numpy": "1.26.4", "pandas": "2.2.2", "scikit-learn": "1.5.1", "matplotlib": "3.9.2", "scipy": "1.14.1"},
    "3.13": {"numpy": "2.1.3", "pandas": "2.2.3", "scikit-learn": "1.5.2", "matplotlib": "3.9.2", "scipy": "1.14.1"},
}


def fix_environment(current_yaml: str, error: str) -> dict:
    """Copilot: explain why the environment can't be built and propose compatible pins."""
    prompt = (f"This lab.yaml failed the pre-build check (every package must have a prebuilt wheel for the "
              f"chosen Python on Linux):\n```yaml\n{current_yaml}\n```\nResolver error:\n{error}\n\n"
              "Return the corrected full YAML in one ```yaml block changing ONLY package versions (keep the Python "
              "version the instructor chose), then a line starting 'NOTE:' explaining in 2 sentences what was wrong "
              "and what students' code may need to watch for after the upgrade.")
    out = ask(prompt, INSTRUCTOR_SYSTEM, max_tokens=1800)
    if out:
        m = re.search(r"```(?:yaml)?\n(.*?)```", out, flags=re.S)
        note = re.search(r"NOTE:(.*)", out, flags=re.S)
        if m:
            return {"lab_yaml": m.group(1), "note": note.group(1).strip() if note else "", "source": "groq"}
    import yaml
    data = yaml.safe_load(current_yaml)
    env = data.get("environment", {})
    py = str(env.get("python", "3.11"))
    table = _COMPAT_PINS.get(py)
    if not table:
        return {"lab_yaml": current_yaml, "note": f"No known-good pins for Python {py}; try 3.11-3.13.",
                "source": "offline-rules"}
    changed = []
    new = []
    for p in env.get("packages", []):
        name = p.split("==")[0].strip().lower()
        if name in table and p != f"{name}=={table[name]}":
            new.append(f"{name}=={table[name]}")
            changed.append(f"{p} → {name}=={table[name]}")
        else:
            new.append(p)
    env["packages"] = new
    m = re.search(r"numpy==1\.\d+", error)
    why = (f"Python {py} has no prebuilt wheels for some pinned versions"
           + (" (numpy 1.x supports Python ≤ 3.12)" if py == "3.13" else "")
           + ", so Docker would try to compile them from source and fail.")
    return {"lab_yaml": yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
            "note": why + " Suggested: " + ("; ".join(changed) or "no changes found") +
                    (". numpy 2 removed aliases like np.float; the AI compatibility agent fixes those in submissions."
                     if any("numpy==2" in c for c in changed) else ""),
            "source": "offline-rules"}
