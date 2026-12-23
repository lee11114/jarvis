# Jarvis (Milestones 1-2)

A personal AI agent that learns how you work and acts for you, **only with your approval**.

## What works now
- Chat with Jarvis; it saves lasting facts about you (style, habits, rules) and uses them next time.
- Contact book (just tell Jarvis: "Kofi's email is ...").
- Jarvis drafts emails in your voice and puts them in the **Outbox**. Nothing is sent until you approve.
- Scheduled sending: approved emails go out at their time, even after a restart.
- Without SMTP settings, email runs in **dry-run** mode (safe to try; nothing is delivered).

- **Texts and calls (Twilio):** same approval gate. A call plays a short one-way spoken message in an AI voice that first says it is an automated assistant calling for you, then repeats the message once. It cannot listen or hold a conversation yet.
- **No daily limit** by default. Set `JARVIS_DAILY_LIMIT` to a number if you ever want a cap. Every message still needs your approval.
- Phone numbers must include the country code (e.g. +231...).

Coming next: standing approval rules, a nightly learning pass, two-way voice conversations.

## Free AI brains (no dependence on Claude's limits)
Jarvis can think with free services and falls back automatically when one is rate-limited or down. It tries them in the order of `JARVIS_BRAIN_ORDER` (default: Groq, Cerebras, Gemini, OpenRouter's free models, Ollama, a custom endpoint, OpenJarvis, then Claude last). Add any free key to `.env` and it is used; you do not need all of them.
| Brain | Key | Notes |
|---|---|---|
| Groq | `GROQ_API_KEY` (console.groq.com/keys) | very fast |
| Cerebras | `CEREBRAS_API_KEY` (cloud.cerebras.ai) | very fast |
| Gemini | `GEMINI_API_KEY` (aistudio.google.com/apikey) | generous free tier |
| OpenRouter | `OPENROUTER_API_KEY` | only its `:free` models that support tools |
| Ollama | `OLLAMA_MODEL=llama3.1` | runs on your own machine, no limits at all |
| Custom | `CUSTOM_AI_URL` | any OpenAI-compatible endpoint, for example a freellmpool proxy that pools many free tiers |
You never need to know model names: Jarvis asks each service what is available and picks a suitable one (set `GROQ_MODEL` etc. only to force one). Free tiers change without notice and have their own per-minute and daily limits; that is why the fallback exists. Smaller free models are weaker at using tools than Claude, but they can only draft: nothing is sent without your approval. If a brain fails after Jarvis has already acted, it stops instead of retrying, so you never get a duplicate draft.

## The control center (one screen, three views)
- **Command:** the Endurance-style ring of eight modules (Brain, Memory, Web, Voice, Mail, Text, Lock, Learn) that glow gold when that subsystem is working and pulse when something waits for you. Audio bars circle the core as Jarvis works, and your contacts orbit the ring with a gold halo when a draft is waiting for them. Beside it: the big status word, live gauges, and your brains in order of use.
- **Hologram:** type any place and Jarvis builds a 3D model of the area from OpenStreetMap (buildings with real heights, streets, parks, shops, transit). **Outside** shows what surrounds it; **Inside** explodes the target building floor by floor and shows what is mapped there (tenants per level, indoor rooms, opening hours). Drag to rotate, wheel to zoom, slider to pick a floor. The **Place** tab lists the intel and a button that makes Jarvis research the inside on the web. You can also just ask: "show me ... on the map". Map data is made by volunteers, so Jarvis says plainly when something is not mapped instead of guessing.
- **Live chat:** press Start and just talk. Jarvis answers in a few spoken sentences, within `JARVIS_VOICE_SECONDS` (default 25), using at most one web search and one page read, and tells you how long each reply took. Free Groq makes it quick.

## Voice that works on older computers
The **Speak** button and Live chat use the browser's own recognition when it works, and automatically fall back to Jarvis recognising your voice itself (free Groq Whisper) when it does not. If anything is wrong, click **Sound check**: it tests the page's security, the microphone permission, the level meter, the speakers and the recognition, and tells you in plain words what to fix (wrong default microphone, muted input, no voice installed, a blocked permission). It also lets you choose the microphone and Jarvis's voice. On a slow computer the hologram simplifies itself automatically.

## Installing Jarvis (about two minutes, no coding)
Jarvis is a real program that runs on your own computer: it is not a website and nothing about it runs inside Claude. Unzip the folder, then:
- **Windows:** double-click `run.bat`.
- **Mac:** double-click `run.command`. The first time, right-click it, choose Open, then confirm, because it was downloaded from the internet.
- **Linux:** run `./run.sh` in a terminal.

The first run needs Python 3.10 or newer ([python.org/downloads](https://python.org/downloads); on Windows, tick "Add Python to PATH"), checks for it, and explains clearly if something is missing. It then sets itself up, which can take a minute, and creates a `.env` file for your settings.

**On Windows, if it asks you to install Python:** that's expected on a computer that doesn't have it yet, and the easy fix is to just say yes. Click Start, search "Python 3.12", install it from the Microsoft Store (one click, no settings to configure), then run `run.bat` again. If the Store is blocked on that computer, install Python from [python.org/downloads](https://python.org/downloads) instead, ticking "Add Python to PATH" on the first screen.

**Opens in its own window.** Jarvis tries to open as its own window, like an installed app, rather than a browser tab. If your computer can't do that (it needs GTK or Qt, already present on most systems), Jarvis opens in your default browser instead and works exactly the same either way; nothing is lost. If the usual port is busy, it quietly picks the next free one.

Run the same file again any time you want to start Jarvis. A **Settings** window opens by itself the first time: paste your free Groq and Gemini keys (links are inside it), press Save, then Test. Then say or type `20411 online` to unlock Jarvis. Keys are saved only in the `.env` file on your computer; never share that file or post keys in a chat.

## Run on your laptop or desktop
1. Install Python 3.10+.
2. Mac/Linux: `./run.sh`   Windows: double-click `run.bat`
3. First run creates `.env`. Put your `ANTHROPIC_API_KEY` and name in it, run again.
Your browser opens at http://127.0.0.1:8100. All data stays in `./data/jarvis.db`.

## Run always-on (sends while your laptop is off)
Any small server or VPS with Docker:
```
cp .env.example .env     # fill in key, JARVIS_ACCESS_TOKEN, and SMTP settings
docker compose up -d
```
Put it behind HTTPS (Caddy or a Cloudflare Tunnel are the easiest) and **always set JARVIS_ACCESS_TOKEN**.

## Local-first brain with OpenJarvis (optional)
Jarvis can think with [OpenJarvis](https://github.com/open-jarvis/OpenJarvis) (Apache-2.0), a framework for running personal AI on your own device, so your memory and messages never leave your machine. Jarvis keeps its own memory, voice-lock and approval gate; OpenJarvis only supplies the thinking.
1. `./scripts/get-openjarvis.sh` fetches it into `vendor/` and prints the install steps.
2. Start it on its own port: `jarvis serve --port 8222` (this is OpenJarvis's `jarvis` command, not Jarvis).
3. In `.env`: `JARVIS_BRAIN=openjarvis` and `OPENJARVIS_URL=http://127.0.0.1:8222/v1`.
4. In Docker, use `http://host.docker.internal:8222/v1` as the URL.
Tool use (drafting emails, texts and calls) depends on the local model you pick, and small models can be unreliable at it. Nothing is ever sent without your approval, so a mistake shows up as a bad draft, not a sent message. If drafts are poor, switch back with `JARVIS_BRAIN=claude`.

## Calls in session
When Jarvis calls someone, a live panel appears under the header: who is being called, Dialing / Ringing / Connected, a running timer, and the lines Jarvis is speaking as they play. **End call** hangs up at any time, even while locked. Status comes from Twilio every 2 seconds. In dry-run mode a simulated call plays out the same way. Jarvis speaks one-way and cannot hear the other person, so there is no transcript of theirs.

## Web access and learning together
Jarvis can search the web and read pages (read-only: it never logs in, fills in forms or buys anything). Ask it to "learn about ..." and it researches, then proposes short lessons with their source in the **Learning** tab. Nothing becomes part of its memory until you press **Keep this**; kept lessons show up in Memory as 'knowledge' with the source.
Safety: web pages are treated as untrusted information and can never give Jarvis orders; it opens only links you give it or that a search returns; after reading the web it cannot change memory or contacts directly (only propose lessons) and any draft it writes is flagged for extra care; internal and private network addresses are blocked, including through redirects; there is an optional daily cap (`JARVIS_WEB_LIMIT`), and every search and page opened is listed in the Activity tab. Turn it all off with `JARVIS_WEB=off`.

## Two-way calls from your own phone (claude-tele-connect)
Jarvis can place real conversations from your own Android phone and SIM, through [claude-tele-connect](https://github.com/CyberTron957/claude-tele-connect) (MIT licence). The voice announces that it is your AI assistant, listens, answers, and works toward a goal you approve. Run `./scripts/get-tele-connect.sh`, then `claude-tele-connect setup` once (it connects your phone and picks a voice; Gemini has a free tier). When `claude-tele-connect status` says ready, the header shows "Calls: your phone, two-way" and `JARVIS_CALL_BACKEND=auto` uses it.
Every call still waits for your approval in the Outbox, where the card shows the goal, the facts it may share, and the time limit. During the call the panel shows the live transcript (Jarvis and the other person), and **End call** hangs up at once, even while locked. When it ends, Jarvis reports the outcome in the chat and keeps the transcript. Privacy: with a cloud voice, the other person's speech goes to that voice service, and calling people has legal rules about recording and consent in many places. You are responsible for who you call. I could test this only against a stand-in for the tool, not a real phone.

## Real texts and calls
Create a Twilio account, buy a number, and set TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM. Trial accounts can only reach numbers you have verified in Twilio. Keep calls to people who expect to hear from you.

## Real email
Set SMTP_HOST, SMTP_USER, SMTP_PASSWORD (Gmail: use an App Password). Every email ends with a line saying it was sent by your AI assistant.

## Tests
`pip install -r requirements.txt && pip install -r requirements-optional.txt && python -m pytest`
