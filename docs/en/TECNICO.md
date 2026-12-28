# How it works inside

For anyone who wants to understand, change or contribute to the code. Every file starts by explaining what it does and why: this guide tells you where to begin. The code and its comments are in Spanish.

## Contents

1. [The pieces](#1-the-pieces)
2. [The code](#2-the-code)
3. [A message, end to end](#3-a-message-end-to-end)
4. [A task, end to end](#4-a-task-end-to-end)
5. [Data on disk](#5-data-on-disk)
6. [Security](#6-security)
7. [Settings](#7-settings)
8. [The interface](#8-the-interface)
9. [Languages](#9-languages)
10. [Development and tests](#10-development-and-tests)
11. [Design decisions](#11-design-decisions)

---

## 1. The pieces

Everything runs in containers (`deploy/compose.yaml`). The models are separate.

```
 Phone / computer
   │  HTTPS + WebSocket · 8443
   ▼
 ┌─ hmi-app ──────────┐ internal network ┌─ hmi-hermes ────────────┐
 │ FastAPI: chat,     │ ───────────────► │ Hermes Agent: the main  │
 │ voice, projects,   │ ◄─── MCP 8790 ── │ agent, its memory and   │
 │ tasks, accounts    │                  │ the task board          │
 └───┬────────────────┘                  └─────────────────────────┘
     │ filtered Docker API
     ▼
 ┌─ hmi-guard ─┐  creates ┌─ work containers ─────────┐      ┌─ hmi-proxy ─┐
 │ the only one│ ───────► │ hmi-w-…  OpenCode, tests, │ ───► │ the only way│ ──► internet and your
 │ with Docker │          │ browser, previews         │      │ out (squid) │     model servers
 └─────────────┘          └────────────┬──────────────┘      └─────────────┘
                                       ▼
                                hmi-postgres (if a project asks for it)
```

| Service | Networks | Notes |
|---|---|---|
| `hmi-app` | internal, outgoing, work | the only one with open ports: 8443, and 8450 to 8469 for previews |
| `hmi-hermes` | internal, outgoing | never exposed: it has a terminal and files |
| `hmi-guard` | none | takes requests through a socket shared with the app |
| `hmi-proxy` | work, outgoing | lets the internet and the model servers through; blocks the rest of the local network |
| `hmi-postgres` | work | one database and one user per project |

The work network is internal: it has no way out of its own.

---

## 2. The code

```
server.py            startup, changing a password and two-factor
hmi/                 the server (Python, FastAPI)
public/              the app (HTML, CSS and JavaScript, no build step)
sandbox/             the work image, the proxy and the firewall rule
deploy/              image, compose, updates, backups and nginx
hermes/skills/       what the main agent is taught
scripts/             certificates, licenses and the team's terminal command
tests/               pytest
docs/                guides in English, screenshots and the PDF manual
instalar · hmictl    installer and everyday commands
```

The modules in `hmi/`, by topic:

| Topic | Files |
|---|---|
| **Entry** | `app.py` (routes, WebSocket and its messages), `auth.py`, `users.py` (accounts and permissions), `runtime.py` (shared state), `config.py` |
| **Chat** | `turn.py`, `hermes.py`, `conversations.py`, `mood.py`, `monitor.py`, `summarize.py`, `context_meter.py`, `media.py` |
| **Voice and images** | `voice.py`, `voices.py`, `voice_services.py`, `hearing.py`, `speech.py`, `vision.py`, `eyes.py`, `photo.py` |
| **Tasks** | `worker.py` (runs them), `opencode_bridge.py` (checks them), `crew.py`, `team.py`, `team_actions.py`, `planning.py`, `asked.py` (request against result), `live.py`, `flows.py`, `eta.py` (how long is left), `plain.py` (errors in plain words), `team_stats.py` |
| **Projects** | `projects.py`, `project_import.py`, `preview.py`, `capture.py`, `deliverables.py`, `house*.py` (plans), `rumbo.py`, `gitsafe.py` |
| **Meetings** | `meeting.py`, `meeting_live.py`, `meeting_schedule.py`, `proposals.py`, `minutes.py`, `ideas.py` (proposes projects and starts the approved ones) |
| **Models** | `nodes.py` (kinds of server), `bench.py`, `model_down.py`, `model_log.py`, `main_model.py`, `effort.py`, `context_limits.py`, `services.py`, `usage.py`, `sharing.py` (sharing out the servers) |
| **Isolation** | `docker_guard.py`, `sandbox.py`, `terminal.py`, `disk_guard.py`, `skill_check.py` |
| **Other assistants** | `mcp_server.py` |
| **System** | `system.py`, `pulse.py` (Status), `doctor.py`, `versions.py`, `app_update.py`, `cleanup.py`, `tidy.py`, `stack_init.py`, `installer.py` |

---

## 3. A message, end to end

1. The browser sends it over the WebSocket (`/ws`): JSON with a `type`. Photos go in a binary message: 4 bytes with the header's length, the header as JSON, and the image.
2. `app.py` checks the session and whether that `type` is allowed, in `users.py`. This happens with **every** message.
3. If it's audio, `speech.py` transcribes it. If it has a photo, `vision.py` describes it and discards it: the agent only gets the text.
4. `turn.py` passes it to Hermes with the context it needs: who is talking, with what role, and how the team is doing (`brief.py`).
5. The answer arrives in pieces. `mood.py` separates the mood marks (`[alegria]`, `[saludar]`), which move the little robot, and the text goes to the screen.
6. Each complete sentence is turned into speech and sent. The first one goes as soon as it ends, so it starts talking right away.
7. If the agent uses a tool, `monitor.py` shows it in the Terminal with secrets hidden.

The main agent manages the team with the tools in `mcp_server.py`, and acts **with the role of the person talking to it**.

---

## 4. A task, end to end

The board is Hermes's (`hermes/kanban.db`). `worker.py` looks at it every 5 seconds:

1. **Picks** ready tasks whose model has room, one per agent.
2. **Prepares** the folder. If another task is working on the same project, it uses a copy (`git worktree`) that's merged at the end.
3. **Runs** OpenCode in a new container, with a key that's only valid for that task. With it the agent can ask for screenshots, look at images or create a database.
4. **Watches** the steps: stops it if it repeats the same action 5 times or goes 10 minutes without a sign.
5. **Checks** according to the kind of project: syntax, tests, the app opening in Chromium without errors, the size of the parts or the rules for floor plans. If it fails, the errors go back to the agent, up to 3 rounds.
6. **Compares** the result with what the person asked for (`asked.py`), in two passes: the second drops doubts that don't hold up.
7. **Closes** the task and saves to git, or blocks it with the reason.

If the model stops answering, `model_down.py` recognizes the cause in OpenCode's log and picks another. The task carries on from what was already done.

**To add a kind of project**: an entry in `KINDS` (`projects.py`) with its name, the rules for the agent and how it's previewed; the check in `opencode_bridge.py`; and, if it delivers special files, `deliverables.py`.

**To add a kind of model server**: an adapter in `nodes.py` that reports context, slots and how to count tokens.

---

## 5. Data on disk

Everything is in `HMI_HOME` (`~/hmi` by default):

| Folder | What it holds |
|---|---|
| `hermes/` | the main agent: chats, memory and board. Never the Hermes you may have for yourself |
| `equipo/proyectos/` | the projects, each with its git |
| `data/` | accounts, sessions, agents (`crew/`), skills, usage (`usage.db`), minutes and settings |
| `certs/` | its own certificate authority and the certificate |
| `voices/` · `sandbox/` | downloaded voices; OpenCode sessions and caches |
| `importar/` | where projects are imported from, unless you choose another folder |

`deploy/.env` holds the installation's settings. HMI has no database server of its own: it uses JSON files and SQLite.

---

## 6. Security

**What it protects against**: malicious code inside a project, a web page trying to talk an agent into something, an account trying to go beyond its role, and someone on your network without an account. **It isn't meant** to be open to the internet, nor for people who don't trust each other.

| Barrier | Where |
|---|---|
| **The Docker guard** accepts a short list of requests: containers with the work image, on the isolated network, without privileges and with allowed folders. It resolves symbolic links before deciding. | `docker_guard.py` |
| **Containers** run without privileges, with memory, processor and process limits. Docker can't limit the disk on every system: it's watched, and whatever goes over is stopped. Data kept in Postgres isn't counted. | `sandbox.py`, `disk_guard.py` |
| **The proxy** blocks local addresses; the firewall blocks the way to the machine. | `sandbox/proxy/`, `sandbox/install-firewall.sh` |
| **Permissions** are checked on the server. Anything not in the table is for the Owner only. | `users.py` |
| **Passwords** with scrypt; only a fingerprint of each session is stored; failed attempts are slowed down. | `auth.py` |
| **Two-factor** (TOTP), optional per account. Each code works once, and attempts are slowed down per account. MCP keys get in without it. | `twofactor.py`, `users.py` |
| **Strict CSP**: no inline scripts or styles. Requests and the WebSocket check their origin. | `app.py` |
| **Git on the machine** without running anything the project brings: no hooks, no configuration. | `gitsafe.py` |
| **Previews** at another address, so a project can't see your session. | `preview.py` |
| **MCP keys**: from outside, only account keys work; a task's key dies with it. | `mcp_server.py` |

If you find a security flaw, tell whoever maintains the repository privately before publishing it.

---

## 7. Settings

Almost everything is changed from the app. The following goes in `deploy/.env` and is applied with `./hmictl start`:

| Variable | What for | Default |
|---|---|---|
| `HMI_HOME` | the data folder | `~/hmi` |
| `HMI_PORT` · `HMI_BIND` | port and address it listens on | `8443` · `0.0.0.0` |
| `HMI_LANG` · `HMI_TZ` | the installation's language and time zone | `es` · `UTC` |
| `HMI_PREVIEW_PORTS` | ports for previews | `8450-8469` |
| `HMI_PREVIEW_DOMAIN` · `HMI_PREVIEW_PREFIX` | previews by name, with nginx | empty · `p-` |
| `HMI_TLS` · `HMI_BEHIND_PROXY` | `0` and `1` behind nginx | `1` · `0` |
| `HMI_IMPORT_DIR` | where projects are imported from | `HMI_HOME/importar` |
| `HMI_SANDBOX_SUBNET` | the work containers' network | `172.31.250.0/24` |
| `HMI_DISK_CAP` | GB a work container can take up; `0`: no limit | `5` |
| `HMI_RESPALDOS` | where backups go | `HMI_HOME-respaldos` |

The other `HMI_*` variables are in `hmi/config.py`.

---

## 8. The interface

JavaScript modules served as they are, with no build step or dependencies. The only library is three.js, copied into `public/vendor/`.

- `main.js` handles the connection, the chat and navigation; `team.js` and the modules that extend it (`settings.js`, `voices.js`, `skills.js`…), the panels.
- **Status** has three views: `pulse-net.js` (simple), `pulse.js` with `pulse-fx.js` (space) and `pulse-dash.js` (dashboard).
- **The little robot** is in `avatar-robot.js`; the light styles, in `avatar-lite.js`.
- **Nothing inline**: the CSP blocks `style=""` and `onclick=""`. Changing colors go through classes or CSS variables.
- **The server decides**: the app hides what a role can't do, but the server has the last word.

---

## 9. Languages

The Spanish text in the code is the key: `T("Listo.")`, or `` T`Faltan ${n}` `` in JavaScript and `T("faltan {0}", n)` in Python. Translations are in `public/js/lang/en.js` and `hmi/lang/en.json`. The tests fail if one is missing.

The Spanish guides are in the root folder, with the same sections and numbering as these.

---

## 10. Development and tests

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m pyflakes hmi tests
```

The tests simulate Hermes, Docker and the models: they never touch a real installation. A few need `node`, and are skipped without it.

To try a change on your installation: `deploy/actualizar.sh`, which builds the images with the code in your folder and makes a backup first.

- Code and comments are in Spanish; commit messages, in English.
- Every change in behavior comes with its test and its translation.
- Nothing personal in the code: names, addresses and keys go in the settings.
- If dependencies change, run `scripts/licencias.py`.
- The PDF manual is built with `python docs/manual/build.py`, from the guides.

---

## 11. Design decisions

- **Check with programs.** A model says "done" even when it isn't. The rules that matter are code, not instructions.
- **Hermes to talk, OpenCode to program.** Each agent used to be a Hermes giving orders to OpenCode: two models in a chain, twice as many places to get stuck.
- **The model describes, the program calculates.** A model knows which rooms a house needs, but can't make the measurements add up. That's why placing and drawing them is the program's job.
- **No models are installed.** Every machine is different, and there are programs that already do it well.
- **Never from your network to the internet without asking.** If a model of yours fails, the task waits or uses another of yours.
- **No build step for the interface.** Any editor will do, and what you read is what runs.
- **The guard, instead of giving Docker to the app.** Having access to Docker is having the whole machine.
