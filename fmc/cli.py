"""fmc: the FMC Engine command line (students + instructors)."""
from __future__ import annotations

import json
import os
import pathlib
import platform
import subprocess
import sys
from typing import Optional

import httpx
import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from . import envbuilder
from .doctor import run_doctor
from .grader import grade_all, write_csv
from .labspec import load_lab, sha256_file
from .llm import assistant
from .runner import failure_section, run_pytest

if sys.platform == "win32":  # ✔/✘ and emoji in legacy Windows consoles
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8")
        except Exception:
            pass

app = typer.Typer(add_completion=False, no_args_is_help=True,
                  help="FMC Engine: Frictionless Modular & Containerized labs.")
con = Console()
ICON = {"ok": "[green]✔[/]", "warn": "[yellow]▲[/]", "fail": "[red]✘[/]"}


# --------------------------------------------------------------------------- #
# config + API helpers                                                        #
# --------------------------------------------------------------------------- #
def _cfg(root: pathlib.Path) -> dict:
    p = root / ".fmc" / "config.json"
    cfg = json.loads(p.read_text()) if p.exists() else {}
    cfg["server"] = (os.environ.get("FMC_SERVER") or cfg.get("server") or "http://localhost:8000").rstrip("/")
    cfg["student"] = os.environ.get("FMC_STUDENT") or cfg.get("student") or platform.node()
    return cfg


def _api(method: str, cfg: dict, path: str, **kw):
    try:
        r = httpx.request(method, cfg["server"] + path, timeout=kw.pop("timeout", 60), **kw)
        r.raise_for_status()
        return r.json() if "json" in r.headers.get("content-type", "") else r
    except Exception as e:  # offline-friendly: never crash the student's workflow
        con.print(f"[dim]  (server unreachable at {cfg['server']}: {type(e).__name__})[/]")
        return None


def _image(lab, local: bool) -> Optional[str]:
    if local:
        return None
    if envbuilder.docker_available() and envbuilder.image_exists(lab.image_tag()):
        return lab.image_tag()
    con.print("[yellow]Lab image not available (run `fmc build`); running with local Python instead.[/]")
    return None


# --------------------------------------------------------------------------- #
# commands                                                                    #
# --------------------------------------------------------------------------- #
@app.command()
def join(student: str = typer.Option(..., help="Your student id / name"),
         server: str = typer.Option("http://localhost:8000", help="FMC server URL"),
         lab_dir: str = typer.Option(".", "--lab", help="Lab folder")):
    """Register this lab folder to a student and a server."""
    lab, root = load_lab(lab_dir)
    (root / ".fmc").mkdir(exist_ok=True)
    (root / ".fmc" / "config.json").write_text(json.dumps({"student": student, "server": server}, indent=2))
    cfg = _cfg(root)
    _api("POST", cfg, f"/api/labs/{lab.id}/students", json={"student": student})
    con.print(f"[green]Joined[/] {lab.title} as [bold]{student}[/] ({server})")


@app.command()
def build(lab_dir: str = typer.Option(".", "--lab"), force: bool = typer.Option(False, help="Re-lock and rebuild")):
    """Instructor: lab.yaml -> requirements.lock (uv) -> Dockerfile -> image."""
    lab, root = load_lab(lab_dir)
    con.rule(f"[bold]FMC build[/] {lab.id}")
    problem = envbuilder.docker_problem()
    if problem:
        if force or not (root / envbuilder.LOCK_FILE).exists():
            _, method = envbuilder.lock(lab, root)
            con.print(f"  lockfile: {method}")
        (root / "Dockerfile").write_text(envbuilder.dockerfile(lab, root))
        con.print(f"[yellow]{problem}: wrote Dockerfile only, image not built.[/]")
        raise typer.Exit(1)
    tag = envbuilder.build(lab, root, force=force, log=lambda m: con.print(f"  {m}"))
    con.print(Panel(f"Image [bold]{tag}[/]\nenv hash [bold]{lab.env_hash()}[/] (same hash = identical environment)",
                    title="Reproducible environment ready", border_style="green"))


@app.command()
def publish(lab_dir: str = typer.Option(".", "--lab"), server: Optional[str] = None):
    """Instructor: upload lab.yaml and official datasets to the FMC server."""
    lab, root = load_lab(lab_dir)
    cfg = _cfg(root)
    if server:
        cfg["server"] = server.rstrip("/")
    r = _api("POST", cfg, "/api/labs", json={"yaml": (root / "lab.yaml").read_text()})
    if r is None:
        raise typer.Exit(1)
    for d in lab.datasets:
        with open(root / d.path, "rb") as f:
            _api("POST", cfg, f"/api/labs/{lab.id}/datasets/{d.name}", files={"file": (pathlib.Path(d.path).name, f)})
    con.print(f"[green]Published[/] {lab.id} ({len(lab.checkpoints)} checkpoints, {len(lab.datasets)} datasets) to {cfg['server']}")


@app.command()
def doctor(lab_dir: str = typer.Option(".", "--lab"),
           python: Optional[str] = typer.Option(None, help="Interpreter to inspect (default: this one)"),
           fix: bool = typer.Option(False, help="Restore official datasets from the server"),
           container: bool = typer.Option(False, "--container", help="Check the lab container instead of this laptop"),
           explain: bool = typer.Option(True, help="Ask the AI guide to explain problems")):
    """Student: check this machine against lab.yaml (packages, datasets, paths)."""
    lab, root = load_lab(lab_dir)
    cfg = _cfg(root)
    if fix:
        _fix_datasets(lab, root, cfg)
    image = None
    if container:
        if not envbuilder.image_exists(lab.image_tag()):
            envbuilder.build(lab, root, log=lambda m: con.print(f"  {m}"))
        image = lab.image_tag()
    rep = run_doctor(lab, root, python, image)
    con.rule(f"[bold]FMC doctor[/] {lab.title}")
    t = Table(show_header=True, header_style="bold", box=None, padding=(0, 1))
    t.add_column(""), t.add_column("Check"), t.add_column("Result")
    for c in rep["checks"]:
        t.add_row(ICON[c["status"]], c["category"], c["message"])
    con.print(t)
    fails = sum(c["status"] == "fail" for c in rep["checks"])
    warns = sum(c["status"] == "warn" for c in rep["checks"])
    con.print(f"\n[bold]{'[green]ALL GREEN[/]' if rep['ok'] else f'[red]{fails} problem(s)[/]'}[/]"
              f"{f', {warns} warning(s)' if warns else ''}  env hash {rep['env_hash']}  ({rep['platform']})")
    expl = None
    if rep["issues"] and explain:
        con.print("[dim]Asking FMC Guide…[/]")
        r = _api("POST", cfg, "/api/assist/doctor", json={"lab_id": lab.id, "issues": rep["issues"]})
        expl = (r or {}).get("text") or assistant.explain_doctor(lab.title, rep["issues"])
        con.print(Panel(Markdown(expl), title="🤖 FMC Guide: how to fix this", border_style="cyan"))
    rep["explanation"] = expl
    _api("POST", cfg, f"/api/labs/{lab.id}/doctor", json={"student": cfg["student"], "report": rep})
    raise typer.Exit(0 if rep["ok"] else 1)


def _fix_datasets(lab, root, cfg):
    for d in lab.datasets:
        p = root / d.path
        if p.exists() and d.sha256 and sha256_file(p) == d.sha256:
            continue
        r = _api("GET", cfg, f"/api/labs/{lab.id}/datasets/{d.name}")
        if r is None:
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(r.content)
        ok = not d.sha256 or sha256_file(p) == d.sha256
        con.print(f"  {'[green]restored[/]' if ok else '[red]download hash mismatch[/]'} {d.path} (v{d.version})")


@app.command()
def start(lab_dir: str = typer.Option(".", "--lab"), port: int = 8888,
          jupyter: bool = typer.Option(False, help="Launch JupyterLab (if enabled in lab.yaml)")):
    """Student: open the lab inside the identical container (workspace mounted)."""
    lab, root = load_lab(lab_dir)
    tag = lab.image_tag()
    if not envbuilder.image_exists(tag):
        con.print("Image not built yet, building once (cached afterwards)…")
        envbuilder.build(lab, root, log=lambda m: con.print(f"  {m}"))
    tty = ["-it"] if sys.stdin.isatty() else []
    cmd = ["docker", "run", "--rm", *tty, "--name", f"fmc-{lab.id}-sandbox", "-v", f"{root}:/workspace",
           "-w", "/workspace", "-e", "FMC_IN_CONTAINER=1", "-e", "HOME=/tmp"]
    if hasattr(os, "getuid") and os.getuid() != 0:
        cmd += ["--user", f"{os.getuid()}:{os.getgid()}"]
    if jupyter:
        if not lab.environment.jupyter:
            con.print("[red]JupyterLab is not enabled for this lab (set environment.jupyter: true in lab.yaml).[/]")
            raise typer.Exit(1)
        cmd += ["-p", f"{port}:8888", tag]
        con.print(Panel(f"Open [bold]http://localhost:{port}/lab?token=fmc[/]\nEdit solution.py there, then run "
                        "[bold]fmc check[/] in another terminal. Ctrl+C to stop.", title="Lab sandbox (JupyterLab)",
                        border_style="green"))
    else:
        cmd += [tag, "bash"]
    con.print(f"[green]Entering[/] {tag} (env {lab.env_hash()}). Your files are in /workspace.")
    raise typer.Exit(subprocess.call(cmd))


@app.command()
def check(lab_dir: str = typer.Option(".", "--lab"),
          local: bool = typer.Option(False, help="Run with local Python instead of the lab image"),
          hint: bool = typer.Option(True, help="Ask the AI guide for a hint on the first failing checkpoint")):
    """Student: run checkpoint tests and report progress to the instructor dashboard."""
    lab, root = load_lab(lab_dir)
    cfg = _cfg(root)
    image = _image(lab, local or os.environ.get("FMC_IN_CONTAINER") == "1")
    con.rule(f"[bold]FMC check[/] {lab.title}  ·  {cfg['student']}  ·  {'container ' + image if image else 'local'}")
    run = run_pytest(root, [c.test for c in lab.checkpoints], image, timeout=180)
    results = []
    for c in lab.checkpoints:
        statuses = [s for n, s in run["results"].items() if n.startswith(c.test)]
        passed = bool(statuses) and all(s == "PASSED" for s in statuses)
        err = "" if passed else failure_section(run["output"], next((n for n in run["results"] if n.startswith(c.test)), c.test))
        results.append({"id": c.id, "title": c.title, "passed": passed, "error": err[-1500:]})
        con.print(f"  {ICON['ok' if passed else 'fail']} {c.id}  {c.title}")
    done = sum(r["passed"] for r in results)
    con.print(f"\n[bold]{done}/{len(results)} checkpoints complete[/]")
    _api("POST", cfg, f"/api/labs/{lab.id}/progress",
         json={"student": cfg["student"], "checkpoints": results, "env_hash": lab.env_hash(), "mode": run["mode"]})
    first_fail = next((r for r in results if not r["passed"]), None)
    if first_fail and hint:
        code = (root / lab.entrypoint).read_text() if (root / lab.entrypoint).exists() else ""
        r = _api("POST", cfg, "/api/assist/hint", json={"lab_id": lab.id, "student": cfg["student"],
                                                         "checkpoint": first_fail["id"], "error": first_fail["error"], "code": code})
        cp = next(c for c in lab.checkpoints if c.id == first_fail["id"]).model_dump()
        text = (r or {}).get("text") or assistant.checkpoint_hint(lab.title, cp, first_fail["error"], code)
        con.print(Panel(Markdown(text), title=f"🤖 FMC Guide: hint for {first_fail['id']}", border_style="cyan"))
    elif not first_fail:
        con.print(Panel("All checkpoints done. Run [bold]fmc submit[/] to hand in.", border_style="green"))


@app.command()
def submit(lab_dir: str = typer.Option(".", "--lab")):
    """Student: upload your solution for grading."""
    lab, root = load_lab(lab_dir)
    cfg = _cfg(root)
    with open(root / lab.entrypoint, "rb") as f:
        r = _api("POST", cfg, f"/api/labs/{lab.id}/submissions/{cfg['student']}", files={"file": (lab.entrypoint, f)})
    con.print("[green]Submitted.[/]" if r else "[red]Submission failed (server unreachable).[/]")


@app.command()
def grade(submissions: str = typer.Argument(..., help="Folder with one sub-folder per student"),
          lab_dir: str = typer.Option(".", "--lab"),
          csv_out: str = typer.Option("gradebook.csv", "--csv"),
          local: bool = typer.Option(False, help="Grade with local Python (NOT identical; debugging only)"),
          ai: bool = typer.Option(True, help="AI feedback suggestions")):
    """Instructor: grade every submission in the identical lab container."""
    lab, root = load_lab(lab_dir)
    cfg = _cfg(root)
    image = _image(lab, local)
    con.rule(f"[bold]FMC grade[/] {lab.id} in {image or 'local python'}")
    t = Table(header_style="bold")
    for col in ("student", "score", "tests", "issues", "AI feedback"):
        t.add_column(col, overflow="fold")

    def on_result(r):
        con.print(f"  graded {r['student']}: {r['score']:g}/{r['total']:g} ({r['seconds']}s)")
        _api("POST", cfg, f"/api/labs/{lab.id}/grades", json=r)

    results = grade_all(lab, root, pathlib.Path(submissions), image, ai=ai, on_result=on_result)
    for r in results:
        col = "green" if r["score"] == r["total"] else ("yellow" if r["score"] > 0 else "red")
        t.add_row(r["student"], f"[{col}]{r['score']:g}/{r['total']:g}[/]",
                  "".join("✔" if x["passed"] else "✘" for x in r["tests"]),
                  str(len(r["issues"])), r["feedback"])
    con.print(t)
    write_csv(results, pathlib.Path(csv_out))
    con.print(f"Gradebook written to [bold]{csv_out}[/]")


@app.command()
def draft(description: str = typer.Argument(..., help="Plain-English description of the experiment"),
          out: str = typer.Option("drafted-lab.yaml", "--out")):
    """Instructor copilot: draft lab.yaml + a student guide from a description."""
    d = assistant.draft_lab(description)
    pathlib.Path(out).write_text(d["lab_yaml"])
    con.print(Panel(d["lab_yaml"], title=f"lab.yaml draft ({d['source']})"))
    con.print(Panel(Markdown(d.get("guide_md", "")), title="Student guide"))
    con.print(f"Saved to {out}")


if __name__ == "__main__":
    app()
