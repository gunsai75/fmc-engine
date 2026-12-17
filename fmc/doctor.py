"""fmc doctor: compare a student's machine against lab.yaml.

Checks Python version, pinned package versions, dataset presence / version /
SHA-256 / row count, and hardcoded OS-specific paths in student code.
"""
from __future__ import annotations

import json
import pathlib
import platform
import re
import subprocess
import sys

from .labspec import Lab, sha256_file

_PROBE = r"""
import json, sys, platform
from importlib import metadata
names = json.loads(sys.argv[1])
out = {"python": "%d.%d.%d" % sys.version_info[:3], "platform": platform.platform(), "packages": {}}
for n in names:
    try:
        out["packages"][n] = metadata.version(n)
    except metadata.PackageNotFoundError:
        out["packages"][n] = None
print(json.dumps(out))
"""

# Paths that only exist on one person's machine.
_PATH_PATTERNS = [
    re.compile(r"""['"]([A-Za-z]:[\\/]{1,2}[^'"\n]+)['"]"""),           # C:\Users\..., D:/data
    re.compile(r"""['"](/(?:Users|home|mnt/c|Volumes)/[^'"\n]+)['"]"""),  # /Users/x, /home/x
    re.compile(r"""['"](~[\\/][^'"\n]+)['"]"""),                         # ~/Downloads/...
]
_SKIP_DIRS = {".venv", "venv", "env", ".git", "tests", "__pycache__", ".fmc", "node_modules", ".ipynb_checkpoints"}


def probe_python(python: str, names: list[str], image: str | None = None) -> dict:
    cmd = ["docker", "run", "--rm", "--network", "none", image, "python"] if image else [python]
    r = subprocess.run([*cmd, "-c", _PROBE, json.dumps(names)], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(f"could not inspect {python}: {r.stderr.strip()}")
    return json.loads(r.stdout)


def scan_paths(workspace: pathlib.Path, lab: Lab) -> list[dict]:
    issues = []
    ds_by_file = {pathlib.PurePosixPath(d.path).name: d.path for d in lab.datasets}
    files = [p for p in workspace.rglob("*") if p.suffix in (".py", ".ipynb") and p.is_file()
             and not any(part in _SKIP_DIRS or part.startswith(".") or part == "site-packages"
                        for part in p.relative_to(workspace).parts[:-1])]
    for f in sorted(files):
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for pat in _PATH_PATTERNS:
                for m in pat.finditer(line):
                    raw = m.group(1)
                    fname = re.split(r"[\\/]+", raw)[-1]
                    issues.append({
                        "kind": "hardcoded_path", "file": str(f.relative_to(workspace)), "line": lineno,
                        "path": raw, "suggest": ds_by_file.get(fname, "data/" + fname),
                    })
    return issues


def run_doctor(lab: Lab, root: pathlib.Path, python: str | None = None, image: str | None = None) -> dict:
    checks: list[dict] = []

    def add(category, ok, message, issue=None, level="fail"):
        checks.append({"category": category, "status": "ok" if ok else level, "message": message,
                       "issue": None if ok else issue})

    # 1. interpreter + packages
    pins = lab.pinned()
    info = probe_python(python or sys.executable, list(pins), image)
    if image:
        info["platform"] = f"lab container {image}"
    want_py = lab.environment.python
    have_py = ".".join(info["python"].split(".")[:2])
    add("python", have_py == want_py, f"Python {info['python']} (lab: {want_py})",
        {"kind": "python_version", "found": info["python"], "expected": want_py}, level="warn")
    for name, want in pins.items():
        have = info["packages"].get(name)
        if have is None:
            add("packages", False, f"{name} not installed (lab: {want})",
                {"kind": "package_missing", "name": name, "expected": want})
        else:
            add("packages", not want or have == want, f"{name} {have} (lab: {want})",
                {"kind": "package_version", "name": name, "found": have, "expected": want})

    # 2. datasets
    for d in lab.datasets:
        p = root / d.path
        if not p.exists():
            add("datasets", False, f"{d.name} missing at {d.path}",
                {"kind": "dataset_missing", "name": d.name, "path": d.path})
            continue
        if d.sha256:
            h = sha256_file(p)
            add("datasets", h == d.sha256,
                f"{d.name} v{d.version} sha256 {h[:12]}… ({'matches' if h == d.sha256 else 'expected ' + d.sha256[:12] + '…'})",
                {"kind": "dataset_hash", "name": d.name, "path": d.path, "found": h, "expected": d.sha256,
                 "expected_version": d.version})
        if d.rows is not None and p.suffix == ".csv":
            with open(p, "rb") as fh:
                rows = sum(1 for _ in fh) - 1
            add("datasets", rows == d.rows, f"{d.name} has {rows} rows (lab: {d.rows})",
                {"kind": "dataset_rows", "name": d.name, "found": rows, "expected": d.rows})

    # 3. hardcoded paths
    path_issues = scan_paths(root, lab)
    if path_issues:
        for i in path_issues:
            add("paths", False, f"{i['file']}:{i['line']} hardcoded path {i['path']}", i)
    else:
        add("paths", True, "no machine-specific paths in your code")

    issues = [c["issue"] for c in checks if c["issue"]]
    return {
        "lab_id": lab.id, "env_hash": lab.env_hash(), "platform": info["platform"],
        "host": platform.node(), "checks": checks, "issues": issues,
        "ok": not any(c["status"] == "fail" for c in checks),
    }
