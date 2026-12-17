"""AI compatibility agent.

On submit: run the student's code against the professor's configuration (same
image, official datasets, checkpoint tests) and scan for machine-specific
paths. If it fails for ENVIRONMENT reasons (paths, removed/renamed APIs in the
pinned versions, imports), the agent proposes a fix limited to compatibility,
shows a diff, re-runs it in the container and submits it marked "AI-applied".
Solution logic is never changed: logic failures are reported, not fixed.
"""
from __future__ import annotations

import difflib
import pathlib
import re
import shutil
import tempfile

from .doctor import scan_paths
from .labspec import Lab
from .llm import assistant
from .runner import failure_section, run_pytest

ENV_ERRORS = ("FileNotFoundError", "ModuleNotFoundError", "ImportError", "has no attribute",
              "No such file or directory", "cannot import name")

# Deterministic compatibility rewrites (used offline and as a safety net).
_RULES = [
    (re.compile(r"\bnp\.float\b(?!\d|_)"), "float"),
    (re.compile(r"\bnp\.int\b(?!\d|_|c|e)"), "int"),
    (re.compile(r"\bnp\.bool\b(?!_)"), "bool"),
    (re.compile(r"\bnp\.object\b(?!_)"), "object"),
    (re.compile(r"from sklearn\.externals import joblib"), "import joblib"),
]

FIX_SYSTEM = (
    "You are FMC Compatibility Agent. You make a student's Python file run in the instructor's exact environment. "
    "Change ONLY environment-compatibility problems: machine-specific file paths (replace with the lab's relative "
    "dataset path), imports or APIs that do not exist in the pinned package versions, OS-specific code. "
    "NEVER change the algorithm, results, model choice, parameters or any logic. Keep everything else byte-identical. "
    "Return ONLY the complete corrected file inside one ```python code block."
)


def _stage(lab: Lab, root: pathlib.Path, code: str, entry: str, dest: pathlib.Path) -> None:
    (dest / entry).write_text(code, encoding="utf-8")
    shutil.copytree(root / "tests", dest / "tests", dirs_exist_ok=True)
    for d in lab.datasets:
        (dest / d.path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / d.path, dest / d.path)
    for p in [dest, *dest.rglob("*")]:
        p.chmod(0o755 if p.is_dir() else 0o644)


def evaluate(lab: Lab, root: pathlib.Path, code: str, image: str | None) -> dict:
    with tempfile.TemporaryDirectory(prefix="fmc-compat-") as td:
        stage = pathlib.Path(td)
        _stage(lab, root, code, lab.entrypoint, stage)
        run = run_pytest(stage, [c.test for c in lab.checkpoints], image, timeout=lab.grading_timeout_seconds, read_only=True)
        issues = [i for i in scan_paths(stage, lab) if i["file"] == lab.entrypoint]
    cps = []
    for c in lab.checkpoints:
        sts = [s for n, s in run["results"].items() if n.startswith(c.test)]
        ok = bool(sts) and all(s == "PASSED" for s in sts)
        err = "" if ok else failure_section(run["output"], next((n for n in run["results"] if n.startswith(c.test)), c.test))
        kind = "ok" if ok else ("environment" if any(e in err for e in ENV_ERRORS) else "logic")
        cps.append({"id": c.id, "title": c.title, "passed": ok, "kind": kind, "error": err[-1200:]})
    env_problems = bool(issues) or any(c["kind"] == "environment" for c in cps)
    return {"checkpoints": cps, "issues": issues, "env_compatible": not env_problems,
            "passed": sum(c["passed"] for c in cps), "mode": run["mode"]}


def _rule_fix(code: str, issues: list[dict]) -> str:
    out = code
    for i in issues:
        for q in ('"', "'"):
            out = out.replace(f"{q}{i['path']}{q}", f"{q}{i['suggest']}{q}")
            out = out.replace(f"r{q}{i['path']}{q}", f"{q}{i['suggest']}{q}")
    for pat, rep in _RULES:
        out = pat.sub(rep, out)
    return out


def _llm_fix(lab: Lab, code: str, report: dict) -> str | None:
    errs = "\n".join(f"[{c['id']}] {c['error'][-600:]}" for c in report["checkpoints"] if c["kind"] == "environment")
    prompt = (
        f"Instructor environment: python {lab.environment.python}, packages {lab.environment.packages}, "
        f"datasets {[d.path for d in lab.datasets]} (relative to the working directory).\n"
        f"Machine-specific paths found: {report['issues']}\nEnvironment errors:\n{errs}\n\n"
        f"Student file {lab.entrypoint}:\n```python\n{code}\n```"
    )
    out = assistant.ask(prompt, FIX_SYSTEM, max_tokens=2500)
    if not out:
        return None
    m = re.search(r"```(?:python)?\n(.*?)```", out, flags=re.S)
    return m.group(1) if m else None


def _logic_guard(before: str, after: str) -> bool:
    """Reject fixes that rewrite too much: compatibility fixes are small, local edits."""
    diff = [l for l in difflib.ndiff(before.splitlines(), after.splitlines()) if l[:1] in "+-"]
    return len(diff) <= max(8, len(before.splitlines()) // 5)


def check_and_fix(lab: Lab, root: pathlib.Path, code: str, image: str | None) -> dict:
    before = evaluate(lab, root, code, image)
    result = {"before": before, "ai_applied": False, "diff": "", "final_code": code, "after": None, "source": None,
              "summary": ""}
    if before["env_compatible"]:
        result["summary"] = (f"Compatible with the professor's environment. {before['passed']}/{len(before['checkpoints'])} "
                             "checkpoints pass" + ("" if before["passed"] == len(before["checkpoints"])
                                                    else "; remaining failures are logic, not environment (not modified)") + ".")
        return result
    candidates = []
    llm = _llm_fix(lab, code, before)
    if llm and llm.strip() != code.strip() and _logic_guard(code, llm):
        candidates.append((llm, "groq"))
    rule = _rule_fix(code, before["issues"])
    if rule != code:
        candidates.append((rule, "rules"))
    for fixed, src in candidates:
        after = evaluate(lab, root, fixed, image)
        if after["env_compatible"] and after["passed"] >= before["passed"]:
            diff = "".join(difflib.unified_diff(code.splitlines(True), fixed.splitlines(True),
                                                f"{lab.entrypoint} (student)", f"{lab.entrypoint} (AI-fixed)"))
            result.update(ai_applied=True, diff=diff, final_code=fixed, after=after, source=src,
                          summary=f"AI fixed environment incompatibilities ({src}); checkpoints "
                                  f"{before['passed']} → {after['passed']}/{len(after['checkpoints'])}. Logic untouched.")
            return result
    result["summary"] = "Environment problems found that could not be fixed automatically; submitted as-is for review."
    return result
