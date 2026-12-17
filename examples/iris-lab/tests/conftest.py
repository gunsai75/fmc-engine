import pathlib, sys
# Student code lives in the workspace root (lab root locally, /workspace in the container).
ROOT = pathlib.Path(__file__).resolve().parents[1]
WS = pathlib.Path.cwd()
for p in (str(WS), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)
