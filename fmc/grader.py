"""Batch grader: every submission runs in the SAME lab image, with the same
read-only dataset and the same hidden tests. Produces a gradebook (CSV + API)."""
from __future__ import annotations

import csv
import pathlib
import shutil
import tempfile
import time

from .doctor import scan_paths
from .labspec import Lab
from .llm import assistant
from .runner import failure_section, run_pytest


def grade_one(lab: Lab, root: pathlib.Path, sub_dir: pathlib.Path, image: str | None, ai: bool = True) -> dict:
    student = sub_dir.name
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix=f"fmc-grade-{student}-") as td:
        stage = pathlib.Path(td)
        # student files (code only; their own data copies are ignored on purpose)
        for f in sub_dir.rglob("*"):
            rel = f.relative_to(sub_dir)
            if f.is_file() and rel.parts[0] not in ("data", "tests", ".venv", "__pycache__"):
                (stage / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, stage / rel)
        # official tests + official datasets
        shutil.copytree(root / "tests", stage / "tests", dirs_exist_ok=True)
        for d in lab.datasets:
            (stage / d.path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / d.path, stage / d.path)
        for p in stage.rglob("*"):
            p.chmod(0o755 if p.is_dir() else 0o644)
        stage.chmod(0o755)
        targets = [g.test for g in lab.grading]
        run = run_pytest(stage, targets, image, timeout=lab.grading_timeout_seconds, read_only=True)
        issues = scan_paths(stage, lab)

    tests = []
    for g in lab.grading:
        status = run["results"].get(g.test, "ERROR")
        passed = status == "PASSED"
        tests.append({"test": g.test, "description": g.description, "points": g.points,
                      "earned": g.points if passed else 0, "passed": passed,
                      "error": "" if passed else failure_section(run["output"], g.test)[-800:]})
    score = sum(t["earned"] for t in tests)
    feedback = assistant.grading_feedback(lab.title, student, tests, issues, run["output"]) if ai else ""
    return {
        "student": student, "score": score, "total": lab.total_points, "tests": tests, "issues": issues,
        "feedback": feedback, "mode": run["mode"], "image": image or "local-python",
        "env_hash": lab.env_hash(), "seconds": round(time.time() - t0, 1),
    }


def grade_all(lab: Lab, root: pathlib.Path, submissions: pathlib.Path, image: str | None,
              ai: bool = True, on_result=None) -> list[dict]:
    results = []
    for sub in sorted(p for p in submissions.iterdir() if p.is_dir()):
        r = grade_one(lab, root, sub, image, ai=ai)
        results.append(r)
        if on_result:
            on_result(r)
    return results


def write_csv(results: list[dict], path: pathlib.Path) -> None:
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["student", "score", "total", "passed_tests", "issues", "feedback", "env_hash"])
        for r in results:
            w.writerow([r["student"], r["score"], r["total"],
                        sum(t["passed"] for t in r["tests"]), len(r["issues"]), r["feedback"], r["env_hash"]])
