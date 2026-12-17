"""Docker helpers lifted from Phoenix (agent/sandbox/docker_runner.py).

Copied unchanged except for this header: daemon detection, safe command
execution, unique container naming, and guaranteed container/image cleanup.
"""
from __future__ import annotations

import hashlib
import logging
import subprocess

logger = logging.getLogger(__name__)


def _docker_available() -> bool:
    """Return True if the Docker daemon responds to `docker info`."""
    try:
        proc = subprocess.run(
            ["docker", "info"],
            capture_output=True,
            timeout=5,
        )
        return proc.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return False



def _slug(incident_id: str) -> str:
    """Produce a short unique slug safe for Docker names."""
    uid = hashlib.md5(incident_id.encode()).hexdigest()[:8]
    safe = "".join(c for c in incident_id.lower() if c.isalnum() or c == "-")
    return f"{safe}-{uid}"


def _run_cmd(
    cmd: list[str],
    timeout: int = 120,
) -> subprocess.CompletedProcess:
    """Run a shell command, capturing stdout/stderr, never raising on non-zero."""
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        logger.warning("DockerRunner: command timed out after %ds: %s", timeout, cmd)
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=1,
            stdout="",
            stderr=f"Command timed out after {timeout}s.",
        )
    except (FileNotFoundError, OSError) as exc:
        logger.error("DockerRunner: command not found: %s — %s", cmd[0], exc)
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=127,
            stdout="",
            stderr=str(exc),
        )




def _stop_and_remove_container(container_name: str) -> None:
    """Stop and remove the sandbox container. Errors are logged but not raised."""
    for cmd in (
        ["docker", "stop", "--time", "5", container_name],
        ["docker", "rm", "--force", container_name],
    ):
        proc = _run_cmd(cmd, timeout=15)
        if proc.returncode != 0:
            logger.debug(
                "DockerRunner: cleanup cmd %s returned %d — %s",
                cmd,
                proc.returncode,
                proc.stderr.strip(),
            )


def _remove_image(image_tag: str) -> None:
    """Remove the sandbox image. Errors are logged but not raised."""
    proc = _run_cmd(
        ["docker", "rmi", "--force", image_tag],
        timeout=15,
    )
    if proc.returncode != 0:
        logger.debug(
            "DockerRunner: image removal %s returned %d",
            image_tag,
            proc.returncode,
        )
