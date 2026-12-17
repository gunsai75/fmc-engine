"""lab.yaml: the single source of truth for an FMC Engine experiment."""
from __future__ import annotations

import hashlib
import json
import pathlib
from typing import Optional

import yaml
from pydantic import BaseModel, Field

LAB_FILE = "lab.yaml"


class Dataset(BaseModel):
    name: str
    path: str  # always relative to the lab root, POSIX style
    version: str = "1.0"
    sha256: Optional[str] = None
    rows: Optional[int] = None


class Checkpoint(BaseModel):
    id: str
    title: str
    test: str  # pytest node id relative to the lab root
    hint: str = ""


class GradingTest(BaseModel):
    test: str
    points: float = 1.0
    description: str = ""


class Environment(BaseModel):
    python: str = "3.11"
    packages: list[str] = Field(default_factory=list)  # "name==version"
    system_packages: list[str] = Field(default_factory=list)
    jupyter: bool = False


class Lab(BaseModel):
    id: str
    title: str
    course: str = ""
    description: str = ""
    entrypoint: str = "solution.py"
    environment: Environment = Field(default_factory=Environment)
    datasets: list[Dataset] = Field(default_factory=list)
    checkpoints: list[Checkpoint] = Field(default_factory=list)
    grading: list[GradingTest] = Field(default_factory=list)
    grading_timeout_seconds: int = 60

    # ---- derived ---------------------------------------------------------
    def pinned(self) -> dict[str, str]:
        out = {}
        for spec in self.environment.packages:
            if "==" in spec:
                name, ver = spec.split("==", 1)
                out[name.strip().lower()] = ver.strip()
            else:
                out[spec.strip().lower()] = ""
        return out

    def env_hash(self) -> str:
        """Hash of everything that defines the runtime. Same hash => same image."""
        payload = json.dumps(
            {"env": self.environment.model_dump(), "datasets": [d.model_dump() for d in self.datasets]},
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()[:12]

    def image_tag(self) -> str:
        return f"fmc/{self.id}:{self.env_hash()}"

    @property
    def total_points(self) -> float:
        return sum(g.points for g in self.grading)


def find_lab_root(start: pathlib.Path | None = None) -> pathlib.Path:
    p = (start or pathlib.Path.cwd()).resolve()
    for cand in [p, *p.parents]:
        if (cand / LAB_FILE).exists():
            return cand
    raise FileNotFoundError(f"No {LAB_FILE} found in {p} or any parent directory")


def load_lab(root: pathlib.Path | str | None = None) -> tuple[Lab, pathlib.Path]:
    root = find_lab_root(pathlib.Path(root) if root else None)
    data = yaml.safe_load((root / LAB_FILE).read_text(encoding="utf-8"))
    return Lab.model_validate(data), root


def parse_lab_text(text: str) -> Lab:
    return Lab.model_validate(yaml.safe_load(text))


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()
