#!/usr/bin/env bash
# Mac / Linux launcher: sets everything up on first run, then starts Jarvis.
set -e
cd "$(dirname "$0")"

PY=""
for c in python3 python; do command -v "$c" >/dev/null 2>&1 && PY="$c" && break; done
if [ -z "$PY" ]; then
  echo "Python was not found. Install Python 3.10 or newer from https://python.org/downloads (on the first install screen, tick \"Add Python to PATH\"), then run this again."
  read -p "Press Enter to close..." _
  exit 1
fi
if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo "Jarvis needs Python 3.10 or newer. You have: $("$PY" --version 2>&1)"
  echo "Install a newer Python from https://python.org/downloads, then run this again."
  read -p "Press Enter to close..." _
  exit 1
fi

[ -d .venv ] || "$PY" -m venv .venv
. .venv/bin/activate
echo "Setting up (first run only; this can take a minute)..."
pip install -q --upgrade pip
if ! pip install -q -r requirements.txt; then
  echo "Setup failed while installing the required packages (see above). Check your internet connection and try again."
  read -p "Press Enter to close..." _
  exit 1
fi
pip install -q -r requirements-optional.txt 2>/dev/null || echo "(Jarvis's own window needs GTK or Qt, which this computer doesn't have; Jarvis will open in your browser instead. Jarvis still works the same either way.)"

if [ ! -f .env ]; then
  cp .env.example .env
  echo
  echo "This is Jarvis's first run, so it created a .env file next to this script."
  echo "Open .env in any text editor, add a free AI key (Groq and Gemini each take about a minute"
  echo "to sign up for, links are in that file), and run this script again."
  echo "(You can also skip this and paste a key into Jarvis's own Settings window once it opens.)"
  read -p "Press Enter to close..." _
  exit 0
fi
python -m jarvis
