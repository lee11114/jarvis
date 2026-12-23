#!/usr/bin/env bash
# Installs claude-tele-connect (MIT, https://github.com/CyberTron957/claude-tele-connect) so Jarvis can call from YOUR Android phone.
set -e
if command -v claude-tele-connect >/dev/null 2>&1; then echo "Already installed: $(claude-tele-connect --version)"
elif command -v uv >/dev/null 2>&1; then uv tool install git+https://github.com/CyberTron957/claude-tele-connect
elif command -v pipx >/dev/null 2>&1; then pipx install git+https://github.com/CyberTron957/claude-tele-connect
else echo "Install uv first (https://docs.astral.sh/uv/getting-started/installation/), then run this again."; exit 1; fi
cat <<'MSG'

Next (once): claude-tele-connect setup
  - pick the AI voice (Gemini has a free tier), connect your phone over USB or Wi-Fi debugging, run the phone check
  - then claude-tele-connect status   ->  should say ready
Restart Jarvis. The header will say "Calls: your phone, two-way", and every call still waits for your approval.
MSG
