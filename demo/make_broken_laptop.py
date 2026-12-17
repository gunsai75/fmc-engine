"""Create demo-ws/riya: a 'broken student laptop' for the fmc doctor demo.

- wrong numpy (2.x) + pandas, scikit-learn missing   (dependency drift)
- dataset re-saved by a spreadsheet tool: 2 rows lost + a value edited  (dataset drift)
- solution.py reads C:\\Users\\Kabir\\Downloads\\iris.csv              (non-portable path)
Usage: python demo/make_broken_laptop.py
"""
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
WS = ROOT / "demo-ws" / "riya"
if WS.exists():
    shutil.rmtree(WS)
shutil.copytree(ROOT / "examples" / "iris-lab", WS, ignore=shutil.ignore_patterns(".fmc", "__pycache__", "Dockerfile"))
code = (ROOT / "demo" / "submissions" / "kabir" / "solution.py").read_text()
(WS / "solution.py").write_text(code.replace("Kabir", "Riya"))

csv = WS / "data" / "iris.csv"
lines = csv.read_text().splitlines()
lines[5] = lines[5].replace("5.0", "5.00", 1)     # Excel-style reformatting
del lines[140:142]                               # two rows lost
csv.write_text("\r\n".join(lines) + "\r\n")      # Windows line endings

venv = WS / ".venv-laptop"
uv = shutil.which("uv")
if uv:
    subprocess.run([uv, "venv", "-q", "-p", "3.12", str(venv)], check=True)
    py = venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    subprocess.run([uv, "pip", "install", "-q", "--python", str(py), "numpy==2.1.3", "pandas==2.2.3"], check=True)
else:
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    py = venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    subprocess.run([str(py), "-m", "pip", "install", "-q", "numpy==2.1.3", "pandas==2.2.3"], check=True)
print(f"Broken laptop ready at {WS}\n  cd {WS}\n  fmc join --student riya\n  fmc doctor --python {py.relative_to(WS)}")
