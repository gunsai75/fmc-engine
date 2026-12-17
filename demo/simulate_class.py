"""Simulate a class working through the lab (real fmc runs, in the real lab container).

Each student gets a workspace copy; we stage their code checkpoint by checkpoint,
run `fmc doctor` and `fmc check` (posting to the dashboard), then `fmc submit`.
Usage: python demo/simulate_class.py [--delay 2]
"""
import argparse
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
LAB = ROOT / "examples" / "iris-lab"
SUBS = ROOT / "demo" / "submissions"
FUNCS = ["load_data", "clean", "species_summary", "train_and_evaluate"]
STAGES = {"aarav": 4, "diya": 4, "meera": 4, "rohan": 3}
# kabir never uses fmc: his code "works on my laptop" (C:\\ path) and he submits directly.
# riya is the live broken-laptop demo (demo/make_broken_laptop.py).
FMC = [sys.executable, "-m", "fmc.cli"]


def staged(code: str, n: int) -> str:
    """Keep the first n functions implemented, stub the rest (as a student mid-lab)."""
    for fn in FUNCS[n:]:
        code = re.sub(rf"(def {fn}\(.*?\).*?:\n)(.*?)(?=\n\ndef |\Z)",
                      lambda m: m.group(1) + f'    raise NotImplementedError("{fn}")', code, flags=re.S)
    return code


def run(ws, *args, student):
    env = dict(os.environ, FMC_STUDENT=student, PYTHONPATH=str(ROOT))
    subprocess.run([*FMC, *args, "--lab", str(ws)], env=env, cwd=ws, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--delay", type=float, default=1.5)
    a = ap.parse_args()
    wss = {}
    for s in STAGES:
        ws = ROOT / "demo-ws" / s
        if ws.exists():
            shutil.rmtree(ws)
        shutil.copytree(LAB, ws, ignore=shutil.ignore_patterns(".fmc", "__pycache__"))
        wss[s] = ws
        run(ws, "join", "--student", s, student=s)
        run(ws, "doctor", "--container", "--no-explain", student=s)
        print(f"{s}: joined, environment checked")
    for step in range(1, 5):
        for s, final in STAGES.items():
            if step > final:
                continue
            code = (SUBS / s / "solution.py").read_text()
            (wss[s] / "solution.py").write_text(staged(code, step))
            run(wss[s], "check", "--no-hint", student=s)
            print(f"{s}: checkpoint run {step}")
            time.sleep(a.delay)
    for s in STAGES:
        run(wss[s], "submit", student=s)
        print(f"{s}: submitted")
    ws = ROOT / "demo-ws" / "kabir"
    if ws.exists():
        shutil.rmtree(ws)
    shutil.copytree(LAB, ws, ignore=shutil.ignore_patterns(".fmc", "__pycache__"))
    shutil.copy(SUBS / "kabir" / "solution.py", ws / "solution.py")
    run(ws, "submit", student="kabir")
    print("kabir: submitted (never ran fmc check)")


if __name__ == "__main__":
    main()
