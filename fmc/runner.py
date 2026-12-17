"""Run pytest targets inside the lab image (identical environment), or locally as a fallback.

Container hardening follows Phoenix's sandbox/docker_runner.py: non-privileged,
no network, CPU/memory limits, always removed after the run.
"""
from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys

_RESULT = re.compile(r"^(\S+::\S+)\s+(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)", re.M)
_RESULT_ALT = re.compile(r"^(PASSED|FAILED|ERROR)\s+(\S+::\S+)", re.M)


def parse(output: str) -> dict[str, str]:
    res = {}
    for node, status in _RESULT.findall(output):
        res[node] = status
    for status, node in _RESULT_ALT.findall(output):
        res.setdefault(node, status)
    return res


def run_pytest(workspace: pathlib.Path, targets: list[str], image: str | None, timeout: int = 120,
               mounts: list[tuple[pathlib.Path, str]] | None = None, read_only: bool = False) -> dict:
    args = ["-v", "-rA", "-p", "no:cacheprovider", "--tb=short", "--color=no", *targets]
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    if image:
        cmd = ["docker", "run", "--rm", "--network", "none", "--memory", "1g", "--cpus", "1",
               "--security-opt", "no-new-privileges", "-e", "PYTHONDONTWRITEBYTECODE=1",
               "-v", f"{workspace.resolve()}:/workspace{':ro' if read_only else ''}", "-w", "/workspace"]
        for host, target in mounts or []:
            cmd += ["-v", f"{host.resolve()}:{target}:ro"]
        if hasattr(os, "getuid"):
            cmd += ["--user", f"{os.getuid()}:{os.getgid()}"]
        cmd += [image, "python", "-m", "pytest", *args]
        cwd = None
    else:
        cmd = [sys.executable, "-m", "pytest", *args]
        cwd = str(workspace)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd, env=env)
        out = r.stdout + r.stderr
        code = r.returncode
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
        out += f"\n[fmc] TIMEOUT after {timeout}s"
        code = -1
    return {"returncode": code, "output": out, "results": parse(out), "mode": "container" if image else "local"}


def failure_section(output: str, node: str) -> str:
    """Extract the traceback block pytest printed for one test."""
    name = node.split("::")[-1]
    m = re.search(rf"_{{3,}} {re.escape(name)} _{{3,}}\n(.*?)(?=\n_{{3,}} |\n={{3,}})", output, flags=re.S)
    return m.group(1).strip() if m else output[-1500:]
