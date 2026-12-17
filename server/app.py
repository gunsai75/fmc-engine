"""FMC Engine API (FastAPI, adapted from Phoenix's phoenix-api app layout).

Stores labs, students, checkpoint progress, doctor reports, submissions and
grades in SQLite; runs batch grading jobs in a background worker thread.
Run:  uvicorn server.app:app --port 8000   (FMC_LABS_DIR=examples)
"""
from __future__ import annotations

import csv
import io
import json
import os
import pathlib
import sqlite3
import threading
import time
from typing import Optional

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel

from fmc import envbuilder
from fmc.grader import grade_one
from fmc.labspec import Lab, parse_lab_text
from fmc.llm import assistant

BASE = pathlib.Path(__file__).resolve().parent
DATA = pathlib.Path(os.environ.get("FMC_DATA_DIR") or BASE.parent / ".fmc-server")
LABS_DIR = pathlib.Path(os.environ.get("FMC_LABS_DIR") or BASE.parent / "examples")
DATA.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA / "fmc.db"
_lock = threading.Lock()

app = FastAPI(title="FMC Engine API", version="0.1.0")


# --------------------------------------------------------------------------- #
# storage                                                                     #
# --------------------------------------------------------------------------- #
def db() -> sqlite3.Connection:
    fresh = not DB_PATH.exists()
    DATA.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    if fresh:  # demo reset while the server is running
        _schema(c)
        for f in sorted(LABS_DIR.glob("*/lab.yaml")):
            c.execute("INSERT OR REPLACE INTO labs(id, yaml, root, updated) VALUES(?,?,?,?)",
                      (parse_lab_text(f.read_text()).id, f.read_text(), str(f.parent), time.time()))
            for st in ROSTER:
                c.execute("INSERT OR IGNORE INTO students(lab_id, student, joined) VALUES(?,?,?)",
                          (parse_lab_text(f.read_text()).id, st, time.time()))
        c.commit()
    return c


def init_db():
    with db() as c:
        _schema(c)


def _schema(c):
        c.executescript("""
        CREATE TABLE IF NOT EXISTS labs(id TEXT PRIMARY KEY, yaml TEXT, root TEXT, updated REAL);
        CREATE TABLE IF NOT EXISTS students(lab_id TEXT, student TEXT, joined REAL, PRIMARY KEY(lab_id, student));
        CREATE TABLE IF NOT EXISTS progress(lab_id TEXT, student TEXT, data TEXT, updated REAL, PRIMARY KEY(lab_id, student));
        CREATE TABLE IF NOT EXISTS doctor(lab_id TEXT, student TEXT, data TEXT, updated REAL, PRIMARY KEY(lab_id, student));
        CREATE TABLE IF NOT EXISTS grades(lab_id TEXT, student TEXT, data TEXT, updated REAL, PRIMARY KEY(lab_id, student));
        CREATE TABLE IF NOT EXISTS compat(lab_id TEXT, student TEXT, data TEXT, updated REAL, PRIMARY KEY(lab_id, student));
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, lab_id TEXT, ts REAL, student TEXT, kind TEXT, text TEXT);
        """)


def event(lab_id: str, student: str, kind: str, text: str):
    with _lock, db() as c:
        c.execute("INSERT INTO events(lab_id, ts, student, kind, text) VALUES(?,?,?,?,?)",
                  (lab_id, time.time(), student, kind, text))


def upsert(table: str, lab_id: str, student: str, data: dict):
    with _lock, db() as c:
        c.execute(f"INSERT OR REPLACE INTO {table}(lab_id, student, data, updated) VALUES(?,?,?,?)",
                  (lab_id, student, json.dumps(data), time.time()))
        c.execute("INSERT OR IGNORE INTO students(lab_id, student, joined) VALUES(?,?,?)", (lab_id, student, time.time()))


def get_lab(lab_id: str) -> tuple[Lab, Optional[pathlib.Path], str]:
    with db() as c:
        row = c.execute("SELECT * FROM labs WHERE id=?", (lab_id,)).fetchone()
    if not row:
        raise HTTPException(404, f"lab {lab_id} not found")
    return parse_lab_text(row["yaml"]), (pathlib.Path(row["root"]) if row["root"] else None), row["yaml"]


def save_lab(text: str, root: Optional[pathlib.Path] = None) -> Lab:
    try:
        lab = parse_lab_text(text)
    except Exception as e:
        raise HTTPException(422, f"invalid lab.yaml: {e}")
    with _lock, db() as c:
        prev = c.execute("SELECT root FROM labs WHERE id=?", (lab.id,)).fetchone()
        r = str(root) if root else (prev["root"] if prev else "")
        c.execute("INSERT OR REPLACE INTO labs(id, yaml, root, updated) VALUES(?,?,?,?)", (lab.id, text, r, time.time()))
    if r:
        (pathlib.Path(r) / "lab.yaml").write_text(text)
    return lab


@app.on_event("startup")
def startup():
    init_db()
    for f in sorted(LABS_DIR.glob("*/lab.yaml")):
        lab = save_lab(f.read_text(), f.parent)
        seed_roster(lab.id)
    _log_ai_mode()


def _log_ai_mode():
    """Print which AI backend is active and why, so 'AI: offline rules' is never a mystery."""
    import fmc
    env_files = ", ".join(fmc.ENV_FILES_LOADED) or "none found"
    if os.environ.get("FMC_OFFLINE") == "1":
        why = "FMC_OFFLINE=1 is set"
    elif not os.environ.get("GROQ_API_KEY"):
        why = "GROQ_API_KEY is not set (checked shell env and .env)"
    else:
        why = "GROQ_API_KEY found"
    print(f"[fmc] AI mode: {assistant.source_label()} ({why}); .env loaded: {env_files}", flush=True)


# --------------------------------------------------------------------------- #
# labs                                                                        #
# --------------------------------------------------------------------------- #
class LabIn(BaseModel):
    yaml: str


@app.get("/api/health")
def health():
    return {"ok": True, "docker": envbuilder.docker_available(), "ai": assistant.source_label()}


@app.get("/api/labs")
def list_labs():
    with db() as c:
        rows = c.execute("SELECT id, yaml FROM labs").fetchall()
    return [{"id": r["id"], "title": parse_lab_text(r["yaml"]).title} for r in rows]


@app.post("/api/labs")
def create_lab(body: LabIn):
    lab = save_lab(body.yaml)
    event(lab.id, "instructor", "config", f"Lab config published ({lab.env_hash()})")
    return {"id": lab.id, "env_hash": lab.env_hash()}


@app.put("/api/labs/{lab_id}")
def update_lab(lab_id: str, body: LabIn):
    lab = save_lab(body.yaml)
    if lab.id != lab_id:
        raise HTTPException(400, "lab id in yaml does not match")
    event(lab.id, "instructor", "config", f"Lab config updated: env hash now {lab.env_hash()}")
    return {"id": lab.id, "env_hash": lab.env_hash(), "image": lab.image_tag()}


@app.get("/api/labs/{lab_id}")
def lab_detail(lab_id: str):
    lab, root, text = get_lab(lab_id)
    img = lab.image_tag()
    return {"lab": lab.model_dump(), "yaml": text, "env_hash": lab.env_hash(), "image": img,
            "image_built": envbuilder.docker_available() and envbuilder.image_exists(img),
            "dockerfile": envbuilder.dockerfile(lab, root)}


@app.get("/api/labs/{lab_id}/datasets/{name}")
def dataset(lab_id: str, name: str):
    lab, root, _ = get_lab(lab_id)
    d = next((d for d in lab.datasets if d.name == name), None)
    if not d or not root or not (root / d.path).exists():
        raise HTTPException(404, "dataset not available")
    return FileResponse(root / d.path, filename=pathlib.Path(d.path).name)


# --------------------------------------------------------------------------- #
# student activity                                                            #
# --------------------------------------------------------------------------- #
class StudentIn(BaseModel):
    student: str


class ProgressIn(BaseModel):
    student: str
    checkpoints: list[dict]
    env_hash: str = ""
    mode: str = ""


class DoctorIn(BaseModel):
    student: str
    report: dict


@app.post("/api/labs/{lab_id}/students")
def join(lab_id: str, body: StudentIn):
    with _lock, db() as c:
        c.execute("INSERT OR IGNORE INTO students(lab_id, student, joined) VALUES(?,?,?)", (lab_id, body.student, time.time()))
    event(lab_id, body.student, "join", "joined the lab")
    return {"ok": True}


@app.post("/api/labs/{lab_id}/progress")
def progress(lab_id: str, body: ProgressIn):
    with db() as c:
        prev = c.execute("SELECT data FROM progress WHERE lab_id=? AND student=?", (lab_id, body.student)).fetchone()
    before = {cp["id"] for cp in json.loads(prev["data"])["checkpoints"] if cp["passed"]} if prev else set()
    upsert("progress", lab_id, body.student, body.model_dump())
    newly = [cp["title"] for cp in body.checkpoints if cp["passed"] and cp["id"] not in before]
    done = sum(cp["passed"] for cp in body.checkpoints)
    for t in newly:
        event(lab_id, body.student, "checkpoint", f"completed “{t}”")
    if not newly:
        event(lab_id, body.student, "check", f"ran fmc check ({done}/{len(body.checkpoints)})")
    return {"ok": True, "done": done}


@app.post("/api/labs/{lab_id}/doctor")
def doctor(lab_id: str, body: DoctorIn):
    upsert("doctor", lab_id, body.student, body.report)
    n = len(body.report.get("issues", []))
    event(lab_id, body.student, "doctor", "environment ALL GREEN" if body.report.get("ok") else f"fmc doctor found {n} problem(s)")
    return {"ok": True}


@app.post("/api/labs/{lab_id}/submissions/{student}")
async def submission(lab_id: str, student: str, file: UploadFile = File(...)):
    d = DATA / "submissions" / lab_id / student
    d.mkdir(parents=True, exist_ok=True)
    (d / pathlib.Path(file.filename or "solution.py").name).write_bytes(await file.read())
    with _lock, db() as c:
        c.execute("INSERT OR IGNORE INTO students(lab_id, student, joined) VALUES(?,?,?)", (lab_id, student, time.time()))
    event(lab_id, student, "submit", "submitted for grading")
    return {"ok": True}


@app.get("/api/labs/{lab_id}/dashboard")
def dashboard(lab_id: str):
    lab, _, _ = get_lab(lab_id)
    with db() as c:
        studs = [r["student"] for r in c.execute("SELECT student FROM students WHERE lab_id=? ORDER BY student", (lab_id,))]
        prog = {r["student"]: (json.loads(r["data"]), r["updated"]) for r in c.execute("SELECT * FROM progress WHERE lab_id=?", (lab_id,))}
        doc = {r["student"]: (json.loads(r["data"]), r["updated"]) for r in c.execute("SELECT * FROM doctor WHERE lab_id=?", (lab_id,))}
        grades = {r["student"]: json.loads(r["data"]) for r in c.execute("SELECT * FROM grades WHERE lab_id=?", (lab_id,))}
        evs = [dict(r) for r in c.execute("SELECT * FROM events WHERE lab_id=? ORDER BY id DESC LIMIT 40", (lab_id,))]
        compat = {r["student"]: json.loads(r["data"]) for r in c.execute("SELECT * FROM compat WHERE lab_id=?", (lab_id,))}
    subs_dir = DATA / "submissions" / lab_id
    rows = []
    for s in studs:
        p, pt = prog.get(s, ({"checkpoints": []}, None))
        dr, dt = doc.get(s, (None, None))
        cps = {cp["id"]: cp for cp in p["checkpoints"]}
        rows.append({
            "student": s,
            "checkpoints": {c.id: {"passed": bool(cps.get(c.id, {}).get("passed")), "error": cps.get(c.id, {}).get("error", "")}
                            for c in lab.checkpoints},
            "done": sum(bool(cps.get(c.id, {}).get("passed")) for c in lab.checkpoints),
            "env_hash": p.get("env_hash", ""), "mode": p.get("mode", ""),
            "doctor": None if dr is None else {"ok": dr.get("ok"), "issues": dr.get("issues", []),
                                               "platform": dr.get("platform"), "explanation": dr.get("explanation")},
            "last_seen": max([t for t in (pt, dt) if t] or [0]),
            "submitted": (subs_dir / s).exists(),
            "grade": grades.get(s),
            "compat": None if s not in compat else {k: compat[s][k] for k in ("summary", "ai_applied", "diff", "source")},
        })
    return {"lab": lab.model_dump(), "env_hash": lab.env_hash(), "students": rows, "events": evs,
            "grading": _job.get(lab_id, {"state": "idle"}), "ai": assistant.source_label(),
            "build": _build.get(lab_id, {"state": "idle"}), "class": CLASS_NAME, "image": lab.image_tag()}


# --------------------------------------------------------------------------- #
# grading (background worker, pattern from Phoenix agent/worker/poller.py)    #
# --------------------------------------------------------------------------- #
_job: dict[str, dict] = {}


class GradeIn(BaseModel):
    student: str
    score: float
    total: float
    tests: list[dict]
    issues: list[dict] = []
    feedback: str = ""
    mode: str = ""
    image: str = ""
    env_hash: str = ""
    seconds: float = 0


@app.post("/api/labs/{lab_id}/grades")
def post_grade(lab_id: str, body: GradeIn):
    upsert("grades", lab_id, body.student, body.model_dump())
    event(lab_id, body.student, "grade", f"graded {body.score:g}/{body.total:g} in {body.image}")
    return {"ok": True}


@app.post("/api/labs/{lab_id}/grade-run")
def grade_run(lab_id: str):
    lab, root, _ = get_lab(lab_id)
    if _job.get(lab_id, {}).get("state") == "running":
        return _job[lab_id]
    subs = DATA / "submissions" / lab_id
    students = sorted(p for p in subs.iterdir() if p.is_dir()) if subs.exists() else []
    if not students:
        raise HTTPException(400, "no submissions yet")
    if not root:
        raise HTTPException(400, "lab folder not available on the server")
    image = lab.image_tag() if envbuilder.docker_available() and envbuilder.image_exists(lab.image_tag()) else None
    _job[lab_id] = {"state": "running", "done": 0, "total": len(students), "image": image or "local-python", "started": time.time()}
    event(lab_id, "instructor", "grade", f"batch grading {len(students)} submissions in {image or 'local python'}")

    def work():
        try:
            for sdir in students:
                _job[lab_id]["current"] = sdir.name
                r = grade_one(lab, root, sdir, image)
                post_grade(lab_id, GradeIn(**r))
                _job[lab_id]["done"] += 1
            _job[lab_id]["state"] = "done"
        except Exception as e:  # surface failures on the dashboard
            _job[lab_id].update(state="error", error=str(e))
        _job[lab_id]["finished"] = time.time()

    threading.Thread(target=work, daemon=True).start()
    return _job[lab_id]


@app.get("/api/labs/{lab_id}/gradebook.csv")
def gradebook_csv(lab_id: str):
    with db() as c:
        rows = [json.loads(r["data"]) for r in c.execute("SELECT data FROM grades WHERE lab_id=? ORDER BY student", (lab_id,))]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["student", "score", "total", "issues", "feedback", "image", "env_hash"])
    for r in rows:
        w.writerow([r["student"], r["score"], r["total"], len(r["issues"]), r["feedback"], r["image"], r["env_hash"]])
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={lab_id}-gradebook.csv"})


# --------------------------------------------------------------------------- #
# AI assistant                                                                #
# --------------------------------------------------------------------------- #
class HintIn(BaseModel):
    lab_id: str
    checkpoint: str
    student: str = ""
    error: str = ""
    code: str = ""


class DoctorExplainIn(BaseModel):
    lab_id: str
    issues: list[dict]


class DraftIn(BaseModel):
    description: str


@app.post("/api/assist/hint")
def hint(body: HintIn):
    lab, _, _ = get_lab(body.lab_id)
    cp = next((c for c in lab.checkpoints if c.id == body.checkpoint), None)
    if not cp:
        raise HTTPException(404, "checkpoint not found")
    error = body.error
    if not error and body.student:
        with db() as c:
            row = c.execute("SELECT data FROM progress WHERE lab_id=? AND student=?", (body.lab_id, body.student)).fetchone()
        if row:
            error = next((x.get("error", "") for x in json.loads(row["data"])["checkpoints"] if x["id"] == cp.id), "")
    text = assistant.checkpoint_hint(lab.title, cp.model_dump(), error, body.code)
    if body.student:
        event(body.lab_id, body.student, "hint", f"asked FMC Guide for help on “{cp.title}”")
    return {"text": text, "source": assistant.source_label()}


@app.post("/api/assist/doctor")
def explain_doctor(body: DoctorExplainIn):
    lab, _, _ = get_lab(body.lab_id)
    return {"text": assistant.explain_doctor(lab.title, body.issues), "source": assistant.source_label()}


@app.post("/api/copilot/draft")
def draft(body: DraftIn):
    return assistant.draft_lab(body.description)


# --------------------------------------------------------------------------- #
# dashboard                                                                   #
# --------------------------------------------------------------------------- #
from fastapi import Request  # noqa: E402
from fastapi.responses import RedirectResponse  # noqa: E402
import difflib  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402

from fmc.compat import check_and_fix  # noqa: E402

# --------------------------------------------------------------------------- #
# demo accounts + class roster (no real auth: roadmap)                        #
# --------------------------------------------------------------------------- #
CLASS_NAME = "CS305 · Section A"
DEMO_STUDENTS = ["aarav", "diya", "kabir", "meera", "riya", "rohan"]
_OTHERS = ("aditi arjun ananya bhavya chirag deepak esha farhan gauri harsh ishaan jaya karan lavanya manav "
           "neha nikhil ojas pooja pranav priya rahul ritika sahil sameer sana shreya siddharth sneha tanvi "
           "tanya uday varun vedant vihaan yash zara akash anjali dev isha kavya mohit naina").split()
ROSTER = sorted(DEMO_STUDENTS + _OTHERS[:50 - len(DEMO_STUDENTS)])
USERS = {"prof": {"password": "prof", "role": "professor", "name": "Dr. Rao"}}
USERS.update({s: {"password": s, "role": "student", "name": s.title()} for s in ROSTER})


def current_user(request: Request) -> Optional[dict]:
    u = request.cookies.get("fmc_user")
    return {"id": u, **{k: v for k, v in USERS[u].items() if k != "password"}} if u in USERS else None


def seed_roster(lab_id: str):
    with _lock, db() as c:
        for s in ROSTER:
            c.execute("INSERT OR IGNORE INTO students(lab_id, student, joined) VALUES(?,?,?)", (lab_id, s, time.time()))


class LoginIn(BaseModel):
    user: str
    password: str


@app.post("/api/login")
def login(body: LoginIn):
    u = USERS.get(body.user.strip().lower())
    if not u or u["password"] != body.password:
        raise HTTPException(401, "wrong user or password")
    r = Response(json.dumps({"ok": True, "role": u["role"]}), media_type="application/json")
    r.set_cookie("fmc_user", body.user.strip().lower(), httponly=True, samesite="lax")
    return r


@app.post("/api/logout")
def logout():
    r = Response("{}", media_type="application/json")
    r.delete_cookie("fmc_user")
    return r


@app.get("/api/me")
def me(request: Request):
    u = current_user(request)
    if not u:
        raise HTTPException(401, "not logged in")
    return {**u, "class": CLASS_NAME, "class_size": len(ROSTER)}


# --------------------------------------------------------------------------- #
# professor: rebuild environment after a config change                        #
# --------------------------------------------------------------------------- #
_build: dict[str, dict] = {}


@app.post("/api/labs/{lab_id}/rebuild")
def rebuild(lab_id: str):
    lab, root, _ = get_lab(lab_id)
    if _build.get(lab_id, {}).get("state") == "running":
        return _build[lab_id]
    _build[lab_id] = {"state": "running", "started": time.time(), "image": lab.image_tag()}
    event(lab_id, "instructor", "config", f"rebuilding environment {lab.image_tag()}")

    def work():
        try:
            tag = envbuilder.build(lab, root, force=True, log=lambda m: _build[lab_id].update(log=m))
            _build[lab_id].update(state="done", image=tag)
            event(lab_id, "instructor", "config", f"environment ready: {tag} (all 50 students now use it)")
        except Exception as e:
            _build[lab_id].update(state="error", error=str(e))
        _build[lab_id]["finished"] = time.time()

    threading.Thread(target=work, daemon=True).start()
    return _build[lab_id]


@app.post("/api/labs/{lab_id}/apply")
def apply_config(lab_id: str, body: LabIn):
    """Professor 'Save & rebuild': validate -> build in a staging dir -> only then swap config + image.

    A failed check or build never touches the working lab.yaml / lockfile / image.
    """
    import tempfile
    try:
        new = parse_lab_text(body.yaml)
    except Exception as e:
        return {"ok": False, "stage": "yaml", "error": f"invalid lab.yaml: {e}"}
    if new.id != lab_id:
        return {"ok": False, "stage": "yaml", "error": "lab id in yaml does not match this lab"}
    _, root, _ = get_lab(lab_id)
    ok, msg = envbuilder.validate(new)
    if not ok:
        event(lab_id, "instructor", "config", f"environment check failed for Python {new.environment.python}: config NOT applied")
        return {"ok": False, "stage": "validate", "error": msg, "suggestion": assistant.fix_environment(body.yaml, msg)}
    if _build.get(lab_id, {}).get("state") == "running":
        return {"ok": False, "stage": "busy", "error": "a build is already running"}
    _build[lab_id] = {"state": "running", "started": time.time(), "image": new.image_tag(), "check": msg}
    event(lab_id, "instructor", "config", f"pre-check passed ({msg}); building {new.image_tag()}")

    def work():
        try:
            with tempfile.TemporaryDirectory(prefix="fmc-stage-") as td:
                stage = pathlib.Path(td)
                (stage / "lab.yaml").write_text(body.yaml)
                tag = envbuilder.build(new, stage, force=True, log=lambda m: _build[lab_id].update(log=m))
                for f in ("requirements.lock", "Dockerfile"):
                    shutil.copy(stage / f, root / f)
            save_lab(body.yaml, root)
            _build[lab_id].update(state="done", image=tag)
            event(lab_id, "instructor", "config", f"environment ready: {tag} (all {len(ROSTER)} students now use it)")
        except Exception as e:
            key = getattr(e, "summary", str(e))
            _build[lab_id].update(state="error", error=key,
                                  suggestion=assistant.fix_environment(body.yaml, key))
            event(lab_id, "instructor", "config", "build failed: config NOT applied, previous environment kept")
        _build[lab_id]["finished"] = time.time()

    threading.Thread(target=work, daemon=True).start()
    return {"ok": True, "stage": "building", "check": msg, "image": new.image_tag()}


@app.get("/api/labs/{lab_id}/build")
def build_status(lab_id: str):
    return _build.get(lab_id, {"state": "idle"})


class AdjustIn(BaseModel):
    yaml: str
    instruction: str


@app.post("/api/copilot/adjust")
def adjust(body: AdjustIn):
    return assistant.adjust_lab(body.yaml, body.instruction)


# --------------------------------------------------------------------------- #
# student portal: workspace, sandbox, check & submit                          #
# --------------------------------------------------------------------------- #
def _workspace(lab: Lab, root: pathlib.Path, student: str) -> pathlib.Path:
    ws = DATA / "workspaces" / lab.id / student
    if not ws.exists():
        shutil.copytree(root, ws, ignore=shutil.ignore_patterns("grading", ".fmc", "__pycache__", "Dockerfile",
                                                                 "requirements.lock", ".pytest_cache"))
        demo = BASE.parent / "demo" / "submissions" / student / "solution.py"
        if os.environ.get("FMC_DEMO", "1") == "1":
            if demo.exists():
                shutil.copy(demo, ws / lab.entrypoint)
            elif student == "riya":
                kab = BASE.parent / "demo" / "submissions" / "kabir" / "solution.py"
                (ws / lab.entrypoint).write_text(kab.read_text().replace("Kabir", "Riya"))
        for p in [ws, *ws.rglob("*")]:
            try:
                p.chmod(0o777 if p.is_dir() else 0o666)
            except OSError:
                pass
    return ws


def _student(request: Request) -> str:
    u = current_user(request)
    if not u or u["role"] != "student":
        raise HTTPException(401, "student login required")
    return u["id"]


@app.get("/api/labs/{lab_id}/my")
def my_assignment(lab_id: str, request: Request):
    s = _student(request)
    lab, root, _ = get_lab(lab_id)
    ws = _workspace(lab, root, s)
    with db() as c:
        row = c.execute("SELECT data FROM compat WHERE lab_id=? AND student=?", (lab_id, s)).fetchone()
    return {"student": s, "lab": lab.model_dump(), "env_hash": lab.env_hash(), "image": lab.image_tag(),
            "code": (ws / lab.entrypoint).read_text(encoding="utf-8"), "sandbox": _sandboxes.get((lab_id, s)),
            "last_submission": json.loads(row["data"]) if row else None}


class CodeIn(BaseModel):
    code: str


@app.put("/api/labs/{lab_id}/my/code")
def save_code(lab_id: str, body: CodeIn, request: Request):
    s = _student(request)
    lab, root, _ = get_lab(lab_id)
    (_workspace(lab, root, s) / lab.entrypoint).write_text(body.code, encoding="utf-8")
    return {"ok": True}


_sandboxes: dict[tuple, dict] = {}


@app.post("/api/labs/{lab_id}/my/sandbox")
def open_sandbox(lab_id: str, request: Request):
    s = _student(request)
    lab, root, _ = get_lab(lab_id)
    if (lab_id, s) in _sandboxes:
        return _sandboxes[(lab_id, s)]
    if not lab.environment.jupyter:
        raise HTTPException(400, "JupyterLab is not enabled for this lab (environment.jupyter: true)")
    if not (envbuilder.docker_available() and envbuilder.image_exists(lab.image_tag())):
        raise HTTPException(400, "lab image not built yet: professor must build the environment")
    ws = _workspace(lab, root, s)
    port = 8890 + ROSTER.index(s) if s in ROSTER else 8889
    name = f"fmc-sbx-{lab_id}-{s}"
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    r = subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "-p", f"{port}:8888",
                        "--memory", "1g", "--cpus", "1", "-e", "HOME=/tmp",
                        "-v", f"{ws.resolve()}:/workspace", lab.image_tag()], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise HTTPException(500, r.stderr[-400:])
    info = {"url": f"http://localhost:{port}/lab/tree/{lab.entrypoint}?token=fmc", "container": name, "image": lab.image_tag()}
    _sandboxes[(lab_id, s)] = info
    event(lab_id, s, "sandbox", f"opened the lab sandbox ({lab.image_tag()})")
    return info


@app.post("/api/labs/{lab_id}/my/submit")
def check_and_submit(lab_id: str, request: Request):
    s = _student(request)
    lab, root, _ = get_lab(lab_id)
    ws = _workspace(lab, root, s)
    code = (ws / lab.entrypoint).read_text(encoding="utf-8")
    image = lab.image_tag() if envbuilder.docker_available() and envbuilder.image_exists(lab.image_tag()) else None
    res = check_and_fix(lab, root, code, image)
    final = res["after"] or res["before"]
    report = {"summary": res["summary"], "ai_applied": res["ai_applied"], "diff": res["diff"], "source": res["source"],
              "before": res["before"], "after": res["after"], "image": image or "local-python", "ts": time.time()}
    # submission = what the professor grades (AI-fixed code if a fix was applied)
    d = DATA / "submissions" / lab_id / s
    d.mkdir(parents=True, exist_ok=True)
    (d / lab.entrypoint).write_text(res["final_code"], encoding="utf-8")
    upsert("compat", lab_id, s, report)
    upsert("progress", lab_id, s, {"student": s, "checkpoints": final["checkpoints"], "env_hash": lab.env_hash(),
                                    "mode": final["mode"]})
    event(lab_id, s, "submit", ("submitted · 🤖 AI-fixed environment issues" if res["ai_applied"] else "submitted")
          + f" ({final['passed']}/{len(final['checkpoints'])} checkpoints)")
    return report


@app.get("/api/labs/{lab_id}/compat/{student}")
def compat_report(lab_id: str, student: str):
    with db() as c:
        row = c.execute("SELECT data FROM compat WHERE lab_id=? AND student=?", (lab_id, student)).fetchone()
    if not row:
        raise HTTPException(404, "no submission report")
    return json.loads(row["data"])


# --------------------------------------------------------------------------- #
# pages                                                                       #
# --------------------------------------------------------------------------- #
@app.get("/login", response_class=HTMLResponse)
def login_page():
    return (BASE / "static" / "login.html").read_text(encoding="utf-8")


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    if not current_user(request):
        return RedirectResponse("/login")
    return (BASE / "static" / "index.html").read_text(encoding="utf-8")
