"""Environment Builder: lab.yaml -> pinned lockfile (uv) -> Dockerfile -> image.

The Dockerfile generator follows the pattern of Phoenix's
`agent/worker/repository_analysis._generated_dockerfile()`, specialised for labs:
every package is pinned *with hashes*, so every student and the grader get a
byte-identical environment.
"""
from __future__ import annotations

import os
import re
import pathlib
import shutil
import subprocess
import sys
import tempfile

from .labspec import Lab
from .sandbox.docker_utils import _docker_available

LOCK_FILE = "requirements.lock"
BASE_PACKAGES = ["pytest==8.3.3"]  # always present: checkpoints + grading use pytest


def docker_available() -> bool:
    return _docker_available()  # Phoenix helper


def docker_problem() -> str:
    if not shutil.which("docker"):
        return "docker command not found on PATH (install Docker Desktop or add it to PATH)"
    if not _docker_available():
        return "Docker daemon not running (start Docker Desktop)"
    return ""


def image_exists(tag: str) -> bool:
    return subprocess.run(["docker", "image", "inspect", tag], capture_output=True).returncode == 0


def requirements_in(lab: Lab) -> str:
    pkgs = list(lab.environment.packages)
    names = {p.split("==")[0].lower() for p in pkgs}
    for b in BASE_PACKAGES:
        if b.split("==")[0] not in names:
            pkgs.append(b)
    if lab.environment.jupyter and "jupyterlab" not in names:
        pkgs.append("jupyterlab==4.3.5")
    return "\n".join(pkgs) + "\n"


def _uv() -> str | None:
    """uv on PATH, or the one installed next to this Python (venv not activated)."""
    return shutil.which("uv") or shutil.which("uv", path=os.path.dirname(sys.executable))


def lock(lab: Lab, root: pathlib.Path) -> tuple[pathlib.Path, str]:
    """Resolve the full dependency tree with uv and write requirements.lock.

    Returns (path, method). Falls back to the top-level pins when uv is missing.
    """
    out = root / LOCK_FILE
    req_in = requirements_in(lab)
    uv = _uv()
    if uv:
        with tempfile.TemporaryDirectory() as td:
            src = pathlib.Path(td) / "requirements.in"
            src.write_text(req_in)
            cmd = [uv, "pip", "compile", str(src), "--python-version", lab.environment.python,
                   "--universal", "--generate-hashes", "--no-annotate", "--quiet", "-o", str(out),
                   "--custom-compile-command", "fmc build"]
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if r.returncode == 0:
                return out, "uv (transitive pins + sha256 hashes)"
    if out.exists() and "--hash=" in out.read_text():
        # never downgrade a reproducible (hashed) lock to an unhashed one
        return out, "kept existing hashed lockfile (uv unavailable or failed)"
    out.write_text("# fallback lock (uv not installed): top-level pins only\n" + req_in)
    return out, "fallback (top-level pins)"


class BuildError(RuntimeError):
    def __init__(self, summary: str, log: str):
        super().__init__(summary)
        self.summary, self.log = summary, log


_KEY = re.compile(r"(ERROR|error:|Error:|×|╰─>|No matching distribution|Could not find a version|"
                  r"Unknown compiler|unsatisfiable|requires a different Python|failed to solve|exit code)", re.I)


def key_error_lines(log: str, limit: int = 14) -> str:
    """Pull the lines that explain a docker/pip failure out of a long build log."""
    out = []
    for line in log.splitlines():
        line = re.sub(r"^(#\d+ )?[\d.]+ +", "", line).strip()
        if _KEY.search(line) and line not in out and "WARNING" not in line:
            out.append(line[:220])
    head = []
    pkg = re.findall(r"╰─> ([A-Za-z0-9_.\-]+)\s*$", log, flags=re.M)
    if pkg:
        head.append(f"FAILING PACKAGE: {pkg[-1]}")
    if "Unknown compiler" in log or "gcc" in log and "No such file" in log:
        head.append("REASON: no prebuilt wheel for this Python version, so pip tried to compile from source "
                    "and the slim image has no C compiler")
    elif "No matching distribution" in log or "Could not find a version" in log:
        head.append("REASON: this version does not exist for the chosen Python / platform")
    return "\n".join(head + ["", *out[-limit:]]).strip() or log[-1500:]


def validate(lab: Lab) -> tuple[bool, str]:
    """Pre-flight: every pin must resolve to a prebuilt wheel for the chosen Python on Linux.

    Catches e.g. numpy==1.26.4 on Python 3.13 (no wheel -> source build -> fails in a slim image)
    BEFORE touching the working image or config.
    """
    uv = _uv()
    if not uv:
        return True, "skipped (uv not installed)"
    with tempfile.TemporaryDirectory() as td:
        src = pathlib.Path(td) / "requirements.in"
        src.write_text(requirements_in(lab))
        r = subprocess.run([uv, "pip", "compile", str(src), "--python-version", lab.environment.python,
                            "--python-platform", "x86_64-manylinux_2_28", "--only-binary", ":all:",
                            "--quiet", "-o", str(pathlib.Path(td) / "out.txt")], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode == 0:
        return True, f"all packages have prebuilt wheels for Python {lab.environment.python}"
    msg = (r.stderr or r.stdout).strip()
    msg = "\n".join(l for l in msg.splitlines() if l.strip() and not l.startswith("hint:"))
    return False, msg[-1500:]


def dockerfile(lab: Lab, root: pathlib.Path | None = None) -> str:
    base = os.environ.get("FMC_BASE_IMAGE") or f"python:{lab.environment.python}-slim"
    lock_path = (root / LOCK_FILE) if root else None
    # --require-hashes only when the lockfile actually carries hashes (fallback locks don't)
    hashed = bool(lock_path and lock_path.exists() and "--hash=" in lock_path.read_text())
    lines = [
        "# Generated by FMC Engine from lab.yaml. Do not edit: run `fmc build`.",
        f"FROM {base}",
        "ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \\",
        f"    PIP_DISABLE_PIP_VERSION_CHECK=1 FMC_LAB_ID={lab.id} FMC_ENV_HASH={lab.env_hash()} \\",
        "    FMC_IN_CONTAINER=1 TZ=UTC LANG=C.UTF-8 PYTHONHASHSEED=0",
    ]
    if lab.environment.system_packages:
        lines.append("RUN apt-get update && apt-get install -y --no-install-recommends "
                     + " ".join(lab.environment.system_packages)
                     + " && rm -rf /var/lib/apt/lists/*")
    pip_env = ""
    if os.environ.get("FMC_PIP_CERT"):  # campus/corporate TLS proxy CA (build-time only)
        lines.append("COPY extra-ca.crt /opt/fmc/extra-ca.crt")
        pip_env = "PIP_CERT=/opt/fmc/extra-ca.crt "
    lines += [
        f"COPY {LOCK_FILE} /opt/fmc/{LOCK_FILE}",
        f"RUN {pip_env}pip install {'--require-hashes ' if hashed else ''}-r /opt/fmc/{LOCK_FILE}",
        "COPY lab.yaml /opt/fmc/lab.yaml",
        "RUN useradd -m -u 1000 student",
        "USER student",
        "WORKDIR /workspace",
        f'LABEL org.fmc.lab="{lab.id}" org.fmc.env_hash="{lab.env_hash()}"',
    ]
    if lab.environment.jupyter:
        lines += ["EXPOSE 8888",
                  'CMD ["jupyter", "lab", "--ip=0.0.0.0", "--no-browser", "--ServerApp.token=fmc"]']
    else:
        lines.append('CMD ["bash"]')
    return "\n".join(lines) + "\n"


def build(lab: Lab, root: pathlib.Path, force: bool = False, log=print) -> str:
    tag = lab.image_tag()
    lock_path = root / LOCK_FILE
    if not lock_path.exists() or force:
        _, method = lock(lab, root)
        log(f"lockfile: {lock_path.name} via {method}")
    (root / "Dockerfile").write_text(dockerfile(lab, root))
    log(f"Dockerfile written ({root / 'Dockerfile'})")
    if not force and image_exists(tag):
        log(f"image {tag} already built (cached)")
        return tag
    with tempfile.TemporaryDirectory() as ctx:
        ctxp = pathlib.Path(ctx)
        shutil.copy(lock_path, ctxp / LOCK_FILE)
        shutil.copy(root / "lab.yaml", ctxp / "lab.yaml")
        (ctxp / "Dockerfile").write_text(dockerfile(lab, root))
        if os.environ.get("FMC_PIP_CERT"):
            shutil.copy(os.environ["FMC_PIP_CERT"], ctxp / "extra-ca.crt")
        r = subprocess.run(["docker", "build", "--progress=plain", "-t", tag, "-t", f"fmc/{lab.id}:latest", str(ctxp)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise BuildError(key_error_lines(r.stdout + r.stderr), r.stdout + r.stderr)
    return tag
