#!/usr/bin/env bash
# Reset the demo: fresh server DB, fresh class simulation, fresh broken laptop.
set -e
cd "$(dirname "$0")/.."
rm -rf .fmc-server demo-ws
echo "Start the server in another terminal first:  FMC_LABS_DIR=examples uvicorn server.app:app --port 8000"
python demo/simulate_class.py --delay "${DELAY:-1}"
python demo/make_broken_laptop.py
