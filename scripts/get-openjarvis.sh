#!/usr/bin/env bash
# Fetches OpenJarvis (Apache-2.0, https://github.com/open-jarvis/OpenJarvis) next to Jarvis. Nothing is copied into Jarvis itself.
set -e
cd "$(dirname "$0")/.."
mkdir -p vendor
[ -d vendor/OpenJarvis ] || git clone --depth 1 https://github.com/open-jarvis/OpenJarvis.git vendor/OpenJarvis
cat <<'MSG'

OpenJarvis is now in ./vendor/OpenJarvis. Next:
  1. Install it (their installer sets up Ollama and a starter model; read it first if you like):
       see vendor/OpenJarvis/README.md  ->  "Installation"
  2. Start its server on a different port than Jarvis:
       jarvis serve --port 8222
  3. In Jarvis's .env set:
       JARVIS_BRAIN=openjarvis
       OPENJARVIS_URL=http://127.0.0.1:8222/v1
  4. Restart Jarvis. The header will show "Brain: OpenJarvis (local)".
MSG
