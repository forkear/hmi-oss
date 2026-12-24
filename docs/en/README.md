# HMI — a human-machine interface for Hermes Agent

[Español](../../README.md) · **English**

A web app (PWA) to talk to an AI agent that runs **on your own network**: text and voice chat, an animated avatar, photos from the camera, a team of subagents that works on projects, and a live 3D map of what's going on. The models, the voice and the data stay on your machines.

HMI is one more channel of [Hermes Agent](https://github.com/NousResearch/hermes-agent): Hermes provides the brain (sessions, tools, memory, tasks, Telegram) and HMI provides the face, the voice and the panels. The main agent's name comes from its Hermes profile (`display_name`); if it has none, the agent agrees on one with you in the chat.

> Longer documentation: [GUIA.md](GUIA.md) (step-by-step guide), [EQUIPO.md](EQUIPO.md) (how the subagents work, OpenCode, working memory and the isolated environment), [INSTALAR-CON-IA.md](INSTALAR-CON-IA.md) (guided installation for an AI agent to carry out), [TECNICO.md](TECNICO.md) (specification to rebuild it) and [HOJA-DE-RUTA.md](HOJA-DE-RUTA.md) (what's next: testing the installer on more machines, an appliance, other technologies). There is also an illustrated technical document in PDF: [HMI-technical-document.pdf](../manual/HMI-technical-document.pdf). The guides keep the same file names in both languages.

---

## What it has

| Section | What it does |
|---|---|
| **Chat** | Text and voice (voice notes or hands-free conversation mode), markdown replies, an avatar with moods and lip sync, photos from the camera or the gallery. Several devices see the same chat live. |
| **Terminal** | Every tool the agent uses (commands, searches, files) as a collapsible line, live. |
| **Team** | Subagents coordinated by the main one through the board: create agents, assign tasks, watch live what each one does, stop, pause and resume the queue. Each task is done by OpenCode with the agent's personality, and HMI verifies it with tests. |
| **Projects** | The team's work folders (static, Django, Flask, FastAPI) with a preview on its own subdomain, automatic flows (review → fix → retry) and a Git repository per project (deploy key or token). |
| **Tasks** | The kanban queue with its status, each task's conversation and its history. |
| **Status** | A 3D map (Three.js) of the main agent, the subagents, their tasks and the services. It shows who is working, on which task and at which step, how long since they last moved, and whether they are quiet, stuck or in a loop. You can navigate freely or automatically follow those who are working. |
| **Memory** | What the main agent remembers (how the company works, decisions, notes per person), in a searchable list. A memory can be forgotten, with a 30-day trash. |
| **System / Voice** | Whether everything works, scheduled tasks, a speed test, and versions: update OpenCode and Hermes, with a way back. Piper voices in more than 50 languages, a voice server of your own or ElevenLabs, and one voice per agent. |

### Keeping the team under control

Local models sometimes get lost. HMI watches every subagent:

- **Loops:** the same action repeated (warning at 5, stop at 8) or the same sequence of 2 to 6 commands going in circles (warning at 3 laps, stop at 5). If the work was already done, the task goes back to the queue once with the instruction to close it.
- **Stuck:** tasks with no activity for several minutes, or whose process no longer exists.
- **Coding with OpenCode, verified:** the subagents work with OpenCode directly; HMI runs each task in an isolated container and verifies it with code (syntax, tests, and that the app loads in the browser without errors), handing the errors back to the agent until it's right. Audits run read-only. (Older agents can stay on Hermes + OpenCode.)
- **MCP server:** the factory as tools for the main agent, for your other assistants (with one key per account and the permissions of its role) and for the agents inside (screenshots, looking at images, database).
- **Meetings you can listen to later** and decide by voice, and **notifications on your phone** (Web Push) even with the app closed.
- **Working memory and powers:** sliders per model for the context of the subagents and of OpenCode, with statistics on how the tasks went; and, on each agent's page, which skills and tools it has and how much room they take.
- **Usage and model comparison:** how many tokens each agent, project and model spends, with charts; which model solves tasks best; and how much each agent thinks before answering.
- **Any model server:** llama.cpp, Ollama, LM Studio, MLX or any OpenAI-compatible API (in the cloud too), several at once; each with its own context and sessions.
- **In English and Spanish:** the app, the installer and these guides. The language is chosen when installing, and afterwards each person chooses their own.
- **Isolated environment:** the projects' code (OpenCode, the subagents' terminal, the previews) runs in Docker containers with no access to the machine or to the local network.

All of this, explained in detail: [EQUIPO.md](EQUIPO.md).

---

## Architecture

Everything runs in containers (`deploy/compose.yaml`) except the models: those are yours, and HMI connects to them.

```
 Phone / PC (PWA)
   │  HTTPS + WebSocket (port 8443)
   ▼
 ┌──────────────────────────────── HMI stack (Docker) ──────────────────────────────┐
 │ hmi      the app (FastAPI): chat, team, projects, meetings, accounts             │
 │ hermes   its own Hermes Agent (pinned version): the main agent and the           │
 │          subagents. Never the Hermes you may have for yourself.                  │
 │ equipo   serves the agents' `equipo` command                                     │
 │ guard    the only one with the machine's Docker: it only allows creating         │
 │          isolated work containers (hmi/docker_guard.py)                          │
 │ proxy    the work containers' only way out to the internet                       │
 │ postgres databases for the projects that ask for one                             │
 └──────────────────────────────────────────────────────────────────────────────────┘
   │  work containers (one per agent): terminal, OpenCode, tests, previews
   │
   ▼  OpenAI-compatible API (http://IP:port/v1)
 Your model servers: llama.cpp, Ollama, LM Studio, MLX, the cloud… (one or several)
```

- **HMI neither installs nor configures model servers**: you use the one you already have (on the same machine, on
  another one in the network, or in the cloud) and give it the address. You can add several: each agent works on the one
  you assign, and as many work at once as the servers have sessions (see [EQUIPO.md](EQUIPO.md#14-models-servers-free-ones-and-accounts)).
- **Several people, one main agent**: each with their account, role (Owner, Lead, Developer, Viewer) and chat; there is
  a single agent, with a shared memory. The system enforces the permissions.
- **Hermes is not exposed to the network**: HMI is the only door, with username and password.
- **Everything of yours stays in one folder** (`~/hmi` by default): Hermes, projects, data, certificates.

---

## Requirements

- **Linux** (Debian, Ubuntu, Fedora, Arch…) or **macOS** (Apple Silicon or Intel). On Windows: WSL2 with Ubuntu.
- **Docker with Compose.** If you don't have it, the installer installs it (it shows you each command and asks): on
  Linux with your distribution's package manager; on a Mac it uses whatever is there (Docker Desktop, OrbStack, Colima,
  Podman, Rancher Desktop) or, if there is none, installs **Colima** (free software) with Homebrew.
- **A model server with an OpenAI-compatible API**, which you run yourself (see above).
- About 10 GB of disk for the images, plus whatever your projects take.

---

## Installation

```bash
git clone https://github.com/forkear/hmi-oss.git hmi && cd hmi
./instalar --idioma en
```

Without `--idioma en`, the first thing it asks is the language. The installer goes step by step: it gets Docker ready,
builds the images (the first time takes a few minutes) and opens an assistant with menus:

1. the main agent's name (Aurora by default);
2. your model server's address (it tests it and lets you choose the model);
3. which names or IPs you will use to get in (for the HTTPS certificate);
4. your Owner account (username and password).

At the end it starts everything, runs `./hmictl doctor` and tells you the address to open on your phone or computer.
You can run it again whenever you like: it deletes nothing.

**Day to day** (the commands are in Spanish; what they print is in the language of the installation):

```bash
./hmictl               # all the commands and how HMI is doing
./hmictl estado        # what's running
./hmictl doctor        # checks everything and says how to fix what fails
./hmictl logs hermes   # a service's messages (hmi, hermes, equipo, guard, proxy, postgres)
./hmictl reiniciar     # restarts the stack
./hmictl actualizar    # fetches the new version and reinstalls (your data stays)
./hmictl actualizar hermes   # tests and installs the latest Hermes (./hmictl volver hermes undoes it)
./hmictl limpiar       # deletes HMI's old images
```

**Notes per platform:**

- **Linux**: the installer offers a firewall rule (it asks for `sudo` once) so the agents' containers can't see your
  machine's services. `./hmictl doctor` checks that it's there.
- **Mac**: keep HMI's folder inside your home folder (that's the one shared with the containers). If your model server
  runs on the same Mac (Ollama, LM Studio, oMLX), its address for HMI is `http://host.docker.internal:<port>/v1`. No
  container engine on a Mac can use Apple's GPU: that's why the model runs outside, directly on the Mac.
- **Model server on another machine**: it has to listen on the network (not only on `127.0.0.1`).

**Were you using an earlier version that ran directly on the machine?** You can bring over your projects and subagents
(copy only, it never touches the source; the main agent's memory isn't brought over because it's usually personal):

```bash
docker exec -it hmi-app python -m hmi.importer --desde <old-folder> --hermes <its-hermes> --a ~/hmi
```

---

## HTTPS certificates

The browser only allows the microphone and the camera over HTTPS, so HMI brings its own local certificate authority. **The keys never go to git** (`.gitignore` excludes `certs/*.key` and `data/`). In a new installation they are generated with:

```bash
scripts/make-certs.sh <name> DNS:<host>.lan,IP:<private-ip>
```

1. **The first time it creates a CA of its own** (`certs/ca.crt` + `certs/ca.key`). It is restricted by *name constraints* to `.lan` / `.local` / `localhost` names and private IPs, so even if its key leaked it couldn't be used to impersonate other sites.
2. **It signs the server's certificate** (`certs/<name>.crt` + `.key`) for 800 days (iOS doesn't accept more than 825).
3. **You install the CA once on each device.** HMI offers it at `/ca.crt`, with instructions at `/ca.html`. On iOS you also have to enable it under *Settings → General → About → Certificate Trust Settings*.

With the installer, all this is done for you (in `~/hmi/certs`). To renew the server's certificate just run the script again where `ca.key` is; the devices need nothing new. If `ca.key` is lost, the script creates a new CA and it has to be installed again on every device.

Behind a proxy (nginx) HMI can use plain local HTTP: `HMI_TLS=0`, `HMI_HOST=127.0.0.1`, `HMI_TRUSTED_PROXIES=127.0.0.1`.

---

## Configuration

Everything is configured with `HMI_*` environment variables (see `hmi/config.py`). What Hermes already knows (vision, embeddings, its API key) is read from its configuration unless you say otherwise.

| Variable | What for | Default |
|---|---|---|
| `HMI_HOST` / `HMI_PORT` | Where it listens | `0.0.0.0` / `8200` |
| `HMI_LANG` | Language of the installation: `es` or `en` (each account can choose another one for the app) | `es` |
| `HMI_TLS`, `HMI_CERT`, `HMI_KEY` | Its own HTTPS and its files | `1`, `certs/server.crt`, `certs/server.key` |
| `HMI_TRUSTED_PROXIES` | IPs of trusted proxies (`X-Forwarded-*`) | empty |
| `HMI_DATA` | Data folder (password, sessions, state) | `data/` |
| `HERMES_URL` | Hermes API | `http://127.0.0.1:8642` |
| `HMI_HERMES_HOME` | HMI's Hermes (profiles, kanban, memory). By default it is never the machine's personal `~/.hermes` | `~/.local/share/hmi/hermes` |
| `HMI_HERMES_BIN` | The `hermes` executable to use | the one in `PATH` |
| `HMI_STT_URL`, `HMI_STT_LANGUAGE` | Transcription service (also chosen in More → Voice) and language | — , `es` |
| `HMI_PIPER_VOICE`, `HMI_VOICES`, `HMI_VOICE_LANGS` | Piper voice, voices folder and, to trim the catalog, its languages (`es,en`; empty: all) | `voices/` |
| `HMI_VISION_URL` / `_MODEL` / `_KEY` | Vision model | Hermes's |
| `HMI_EMBEDDINGS_URL` / `_MODEL` / `_KEY` | Embeddings to search the memory | Hermes's |
| `HMI_PREVIEW_PORTS` (stack) / `HMI_PREVIEW_PUBLIC` | Previews when you get in by IP: one port per open preview | `8450-8469` |
| `HMI_PREVIEW_DOMAIN`, `HMI_PREVIEW_PORT`, `HMI_PREVIEW_APP_PORTS` | Previews on subdomains (with your own domain and nginx) | — |
| `HMI_SESSION_DAYS`, `HMI_MAX_TEXT`, `HMI_CONTEXT_WINDOW` | Session length, message length, model context | `30`, `12000`, … |
| `HMI_SANDBOX` | The team's isolated environment: `docker` or `off` (only for tests: without it, the code runs on the machine) | `docker` |
| `HMI_SANDBOX_IMAGE`, `HMI_SANDBOX_NETWORK`, `HMI_SANDBOX_STATE` | Image, internal network and state folder of the isolated environment | `hmi-sandbox:1`, `hmi-sandbox`, `~/.local/share/hmi-sandbox` |

---

## The team from the terminal

`scripts/equipo` is the CLI the main agent uses (through Hermes's `equipo` skill), and you can use it too. Its commands are in Spanish:

```bash
scripts/equipo parte                         # what each one is up to
scripts/equipo tarea dev --titulo "…" --pedido "…"   # assign
scripts/equipo detener t_xxxx --motivo "…"   # stop an agent
scripts/equipo memoria                       # working memory (context) and statistics
scripts/equipo poderes dev                   # a subagent's skills and tools
scripts/equipo pausar --todas                # pause the queue (resume with `reanudar`)
scripts/equipo nombre "Name"                 # the main agent's name
scripts/equipo --help
```

---

## Development

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q          # tests with a simulated Hermes
.venv/bin/python -m pyflakes hmi tests
```

- The code and its comments are in Spanish; the commits, in English. Every text a person sees goes inside `T(…)` with its translation in `public/js/lang/en.js` or `hmi/lang/en.json`: if one is missing, the tests fail. The Spanish guides are in the root folder; the English ones, in `docs/en/`.
- Frontend with no build dependencies: Three.js is copied into `public/vendor/three/` (`scripts/build-three.sh` updates and verifies it).
- Nothing personal in the code: names, hosts and credentials go in environment variables or in Hermes's configuration.

### Structure

```
server.py            startup (serve | set-password)
hmi/                 backend: app.py (HTTP + WebSocket), hermes.py, turn.py, voice.py, vision.py,
                     team*.py (team and kanban), projects.py, flows.py, pulse.py (Status map),
                     live.py (live view and loops), opencode_bridge.py, sandbox.py (containers),
                     context_limits.py + context_stats.py (working memory), powers.py (powers), memory.py…
public/              index.html, css/, js/ (one module per screen), vendor/three/
hermes/skills/       skills installed into Hermes (scripts/install-skills.sh)
scripts/             certificates, safe restart, the team's CLI, systemd
deploy/              Docker stack (compose), nginx with your domain (instalar-nginx.sh)
sandbox/             isolated environment: image, proxy, firewall, setup.sh
tests/               pytest
docs/en/             these guides
docs/manual/         technical document in PDF, in both languages, and its HTML sources (build.sh)
```

---

## Security

- **Access:** hashed password, `HttpOnly` + `Secure` session cookies stored as a hash, and a limit on login attempts.
- **Exposure:** Hermes only on `127.0.0.1`; HMI is the only door.
- **Browser:** strict CSP, with no inline scripts or styles.
- **Photos:** the vision model describes them and they are discarded; Hermes only receives the text.
- **Live screens:** secrets (tokens, keys) are masked before being shown.
- **Isolated team:** the projects' code runs in unprivileged Docker containers, with a way out only through a proxy and no way to connect to the machine (firewall). Subagents are created without the main agent's private skills. See [EQUIPO.md](EQUIPO.md#10-isolated-environment-docker-and-firewall).
- **Out of git:** `data/`, the keys in `certs/` and the downloaded voices.

---

## License

HMI is free software under the **MIT** license (see [LICENSE](../../LICENSE)). It uses third-party software, each with its
own license: the full list, with the texts, is in [THIRD-PARTY-LICENSES.md](../../THIRD-PARTY-LICENSES.md) and inside the
app under More → Licenses. Almost everything is permissive (MIT, BSD, Apache, MPL); the exception is Piper (the voice),
GPL-3.0. The list is regenerated with `.venv/bin/python scripts/licencias.py` when the dependencies change.
