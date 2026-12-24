# A local AI assistant with a face and a voice: complete guide

A web app (PWA) to talk to an AI agent and its team of subagents, **on your own hardware**: text and voice chat, an animated avatar that reacts, photos from the phone's camera, a team that codes your projects, and several people each with their own account and role. The models, the voice and the data stay on your machines.

> The examples use generic names: `myserver.lan` for the machine where everything runs, `192.168.1.20` for the GPU machine running the LLM, `192.168.1.30` for the vision one. Replace them with yours.

---

## Contents

1. [What it is and what it looks like](#1-what-it-is-and-what-it-looks-like)
2. [Architecture](#2-architecture)
3. [Requirements](#3-requirements)
4. [The models (your part)](#4-the-models-your-part)
5. [Installation](#5-installation)
6. [Accounts and roles](#6-accounts-and-roles)
7. [How to get in: addresses, HTTPS and certificates](#7-how-to-get-in-addresses-https-and-certificates)
8. [The team of agents, isolated](#8-the-team-of-agents-isolated)
9. [Last step: installing it on your phone](#9-last-step-installing-it-on-your-phone)
10. [How it works inside](#10-how-it-works-inside)
11. [Features, one by one](#11-features-one-by-one)
12. [Security](#12-security)
13. [Day-to-day operation](#13-day-to-day-operation)
14. [Common problems and solutions](#14-common-problems-and-solutions)
15. [Where to go from here](#15-where-to-go-from-here)

---

## 1. What it is and what it looks like

A web app you open on your phone or computer and install like any other app (an icon on the home screen). It has:

- **At the top**: the assistant's name, the conversation's title, the status (online / Hermes isn't responding), voice on/off and the menu.
- **The stage**: the avatar. It can be a **photo animated with WebGL** (it blinks, looks around, moves its mouth in sync with the voice, changes mood) or a **saver mode** with little eyes and/or a voice wave drawn on a 2D canvas.
- **Chat / Terminal tabs**: the chat with markdown replies, and a "terminal" that shows live the tools the agent uses (commands, searches, files).
- **The dock**: a text field, a button for a photo from the gallery, a microphone (voice note) and **conversation mode** (hands-free: you talk, it answers out loud, it listens again).

The agent behind it is **Hermes Agent**, which already brings memory, tools, scheduled tasks and a Telegram connection. HMI is "just" one more Hermes channel, with a face and a voice.

---

## 2. Architecture

```
 Phone / PC (PWA)
   │  HTTPS + WebSocket (wss), port 8443
   ▼
 HMI stack (Docker)                           ← on myserver.lan (Linux or Mac)
   ├─ hmi      the app (FastAPI): chat, voice, photos, team, projects, accounts; it runs and verifies the
   │           agents' tasks (direct OpenCode) and offers its MCP server (/mcp)
   ├─ hermes   its own Hermes Agent, only for the main agent (pinned version; never the one you have for yourself)
   ├─ equipo   the agents' `equipo` command
   ├─ guard    the only one with the machine's Docker: it only creates isolated work containers
   ├─ proxy    those containers' only way out to the internet
   └─ postgres databases for the projects
        │
        ▼  OpenAI-compatible API
 Your model servers (one or several)          ← the same machine, another one in the network, the cloud
   main LLM · vision (optional) · transcription (optional; without it, local Whisper is used)
```

Design principles:

- **The models are yours.** HMI neither installs nor configures model servers: you give it the address of one that already
  works and it uses it. With several, each agent works on the one you assign.
- **Hermes is not exposed to the network.** It lives in the stack's internal network; HMI is the only door, with username and
  password.
- **HMI doesn't store conversations.** The history lives in Hermes (sessions). HMI stores accounts (password hash), browser
  sessions and the app's state.
- **One chat per person, one single agent**: each person sees their chat live on all their devices (the audio only goes to
  whoever spoke); there is one main agent, with a shared memory.
- **No frontend frameworks**: HTML + CSS + JavaScript with ES modules, no build. Easy to change.

---

## 3. Requirements

| Piece | Reasonable minimum | Comment |
|---|---|---|
| HMI's machine | Linux (Debian, Ubuntu, Fedora, Arch) or macOS; 4 cores, 8 GB RAM, ~10 GB of disk | The voice (Piper) and the backup local Whisper run on the CPU. On Windows: WSL2 with Ubuntu. |
| Main LLM server | Whichever you have | An NVIDIA GPU with 16–24 GB (llama.cpp, Ollama, LM Studio…), a Mac with Apple Silicon (MLX, LM Studio, Ollama) or a cloud API. It should handle *tool calling* well and have a wide context (≥ 64K). |
| Vision, transcription | Optional | Any server with an OpenAI-compatible API. |
| Phone | iPhone with iOS 16.4+ or Android with Chrome | The certificate has to be installed once (section 9). |

The installer installs Docker with Compose if it's missing.

---

## 4. The models (your part)

Start whichever server you like and note its address (`http://IP:port/v1`) and its key, if it has one. Test it first:

```bash
curl http://192.168.1.20:8080/v1/models -H "Authorization: Bearer YOUR_KEY"
```

- **On the same machine as HMI**: for HMI the address is `http://host.docker.internal:<port>/v1`. On Linux, the server has to
  listen on the network (`--host 0.0.0.0` or the machine's IP), not only on `127.0.0.1`.
- **On a Mac**: no container engine uses Apple's GPU, so the model runs directly on the Mac and HMI connects to it.
- **Context and sessions**: HMI reads them from the server when it reports them (llama.cpp, Ollama, LM Studio); otherwise you
  write them down in More → Models. That's also where you add more servers.

---

## 5. Installation

```bash
git clone https://github.com/forkear/hmi-oss.git hmi && cd hmi
./instalar --idioma en
```

Step by step, asking before any command that needs permissions:

1. **System and Docker**: on Linux it installs it with your distribution's package manager; on a Mac it uses the engine you
   have (Docker Desktop, OrbStack, Colima, Podman, Rancher Desktop) or installs Colima with Homebrew.
2. **Images**: the app's, with its own Hermes, and the agents' work image (with OpenCode).
3. **The assistant** (menus with arrow keys): the main agent's name, the model server's address (it tests it and lets you
   choose the model), names or IPs for the certificate, and your Owner account.
4. **Startup**: it starts the stack; on Linux it offers the firewall rule that closes the machine to the agents' containers.
5. **Nginx (optional)**: if the machine has nginx, it asks whether you want HMI on your own domain with your certificate (for
   example `https://hmi.home.lan`); Enter skips it and HMI keeps its own certificate on port 8443.
   See [§7](#behind-nginx-with-your-domain-and-your-certificate).
6. **`./hmictl doctor`**: checks everything and says how to fix whatever fails.

You can run it again whenever you like (for example, after `git pull`): it rebuilds the images and keeps your settings, your
accounts and your projects.

Everything of yours stays in `~/hmi`: `hermes/` (HMI's Hermes), `equipo/proyectos/`, `data/`, `certs/`, `voices/`.

**Language**: the first thing it asks is Spanish or English (or use `./instalar --idioma en`). That becomes the language of the
installation: the installer, `./hmictl`, and the app for anyone who doesn't choose another. Change it with `HMI_LANG` in
`deploy/.env` and `./hmictl arrancar`.

**Without questions** (for example, for an AI agent to install it): `./instalar --respuestas file.yaml`
(see [INSTALAR-CON-IA.md](INSTALAR-CON-IA.md)).

**Voices**: they are downloaded from the app (Menu → Voice).

---

## 6. Accounts and roles

The Owner adds people under **More → Accounts and permissions**, each with their role:

| Role | Can |
|---|---|
| **Owner** | everything: settings, model servers, agents, accounts, the system |
| **Lead** | create projects, set the direction, hold meetings, approve, pause, stop or delete tasks, assign tasks, answer the main agent's requests |
| **Developer** | talk to the main agent, comment on tasks and request changes, see projects and previews |
| **Viewer** | only look |

The system enforces the permissions: every request from the app is checked before anything happens, so persuading the agent
doesn't get around them. Also, **the app doesn't show the buttons a role can't use** (the server sends it the permissions table
at login). Everyone talks to the same main agent (which knows who is speaking and with which role), each in their own chat.

**What the main agent knows about each person belongs to that person.** How they like to be addressed and answered, their
tastes and their role: when someone mentions it in the chat, HMI writes it down in their notes (and the agent can also do so
with `equipo persona`). The agent receives them when that person is speaking, never with someone else. Each person sees and
deletes their own in Accounts and permissions. Hermes's single profile of "the user" (USER.md) is turned off; in older
installations, its content moves to the notes of the only account, or is kept aside if there were several (there's no way to know
whose it was).

**Changing someone's role takes effect right away**: their open screens rearrange themselves and they get a notice, without
being logged out. Changing their password or removing them does close their sessions; in that case the app reloads and shows a
clean login.

---

### Each person's language

Under **More → Accounts and permissions → App language** each person chooses their own; it applies on all their devices and
doesn't change anyone else's. It's separate from the language you speak into the microphone (**More → Voice**). The app,
its notices and these guides are in both languages. The main agent replies in each person's language; meetings, tasks and reports,
which everyone shares, come out in the language of the installation. What was already written isn't translated.

## 7. How to get in: addresses, HTTPS and certificates

**You don't need a domain, DNS or nginx.** Once installed, you get in through the machine's IP:

| | By IP (default) | With your own domain (optional) |
|---|---|---|
| The app | `https://IP:8443` | `https://hmi.home.lan` |
| A project's preview | `https://IP:8450` to `8469` (one port for each open one) | `https://hp-<project>.home.lan` |
| Certificate | created by the installer; installed once per device | yours, covering `*.home.lan` |
| DNS | nothing | a wildcard `*.home.lan` pointing to the machine |

If the machine has a firewall, open 8443 and 8450 to 8469 to your network.

**The IP has to be fixed** (a reservation in the router's DHCP is enough): the certificate is valid for the IPs and names you chose
when installing. If it changes, make it again with the new ones; devices that already have the CA need nothing:

```bash
docker exec hmi-app python -c 'import os, pathlib; from hmi.stack_init import certs; certs(pathlib.Path(os.environ["HMI_HOME"]), ["192.168.1.50", "hmi.local"])'
./hmictl reiniciar hmi
```

**In a virtual machine**, the network has to be **bridged**, so it gets an IP from your network. With NAT, the default in VirtualBox
and KVM (libvirt), the phone can't reach it.

**From outside your home**, with a VPN to your network (WireGuard, Tailscale or another). Don't publish HMI on the internet.

### HTTPS and certificates

The browser only allows the microphone and the camera over trusted HTTPS. The installer creates a **certificate authority of its
own**, limited to local names and networks (even if its key leaked, it couldn't be used to impersonate other sites), and the
server's certificate for the names and IPs you chose. The only thing you do is install the CA once on each device (section 9).

### Behind nginx, with your domain and your certificate

If you already have nginx with a certificate (for example `*.home.lan` from your own CA, or a public one), HMI can live at
`https://hmi.home.lan` without a certificate of its own: nginx handles the HTTPS and HMI listens only on `127.0.0.1`. Once, as
administrator:

```bash
sudo deploy/instalar-nginx.sh --dominio hmi.home.lan \
     --cert /path/to/certificate.crt --key /path/to/key.key \
     --vistas home.lan --prefijo hp-        # previews: https://hp-<project>.home.lan
./hmictl arrancar
```

The **wildcard DNS** goes in whatever resolves names on your network, with the machine's IP:

| | |
|---|---|
| MikroTik (RouterOS 7) | `/ip dns static add name=home.lan match-subdomain=yes type=A address=192.168.1.50` |
| dnsmasq | `address=/home.lan/192.168.1.50` |
| Others (Pi-hole, AdGuard Home, Unbound…) | a record or rewrite for `*.home.lan` |

Many home routers don't allow wildcards. If yours can't, stay with the IP: everything works the same.

The script writes the configuration (`/etc/nginx/sites-available/hmi.conf`), tests it with `nginx -t` before applying it (if it
fails, nothing is touched), redirects http → https and sets `HMI_BIND=127.0.0.1`, `HMI_TLS=0`, `HMI_BEHIND_PROXY=1`,
`HMI_PREVIEW_DOMAIN` and `HMI_PREVIEW_PREFIX` in `deploy/.env`. The name (and `*.home.lan`, for the previews) has to resolve to
the machine, and the certificate has to cover them. Each person's real IP is taken from nginx, but only if the request comes from
it (through the stack's outgoing network); a work container can't fake it. If you already have another HMI on the same domain, use
a different prefix for the previews.

---

## 8. The team of agents, isolated

Each subagent works in its own container (terminal, OpenCode, tests, previews), with only the projects' folders and its own, and
no access to your machine or your network (it reaches the internet through the proxy). They are created by the **guard**, which
rejects any container with privileges, devices or folders outside HMI. Details in [EQUIPO.md](EQUIPO.md).

---

## 9. Last step: installing it on your phone

**iPhone:**
1. Open `https://myserver.lan:8443/ca.html` in Safari, download the certificate and install the profile (Settings → General → VPN & Device Management).
2. **Important:** Settings → General → About → Certificate Trust Settings → turn on the CA. Without this, the microphone and the WebSocket fail.
3. Go to HMI, log in, Share → **Add to Home Screen**.

**Android:** install the CA under Settings → Security → Credentials → Install a CA certificate, and in Chrome "Install app".

For it to take up the iPhone's whole screen like an app:

```html
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
```

and respect `env(safe-area-inset-top/bottom)` in the CSS (see common problems).

---

## 10. How it works inside

### Login and session
- One account per person: username and password with **scrypt** (n=2¹⁵) in `data/users.json`, with their role.
- An `HttpOnly`, `Secure`, `SameSite=Strict` cookie, 30 sliding days. Only the token's **SHA-256** is stored on disk.
- 5 failed attempts per IP → a 60 s block that doubles up to 1 h.

### The WebSocket (`/ws`)
A single socket per device, with exponential reconnection (12 s at most) and a ping every 25 s. When you return to the app (the iPhone freezes it in the background) the audio resumes and, if the socket doesn't answer within 3 s, it's replaced.

Main messages:

| Client → server | Server → client |
|---|---|
| `hello`, `chat {text}`, `audio {data}`, `voice {data, spoken, during}`, `stop`, `approve`, `speak`, `sessions`, `open_session`, `delete_session`, `delete_inactive`, `system`, `speedtest`, `job`, `restart_gateway` | `ready`, `turn_start`, `delta` (live text), `cue` (mood/gesture), `audio` (spoken sentence), `tool` / `tool_detail` (terminal), `approval`, `turn_end` (with metrics), `transcript`, `voice_result`, `health`, `sessions`, `switched`, `error` |

Photos travel in a **binary frame**: `[4 bytes header length][JSON][image bytes]`. No base64: 33 % less data.

### A turn, step by step
1. Your message arrives (text, transcribed audio, or photo + text).
2. If there's a photo: HMI sends it to the vision model, gets a summary and **discards the image** (see below).
3. It goes to Hermes by streaming (`/v1/chat/completions`, `stream: true`, `X-Hermes-Session-Id` header), with a **channel prompt** explaining that it's in an app with a voice and an avatar: short replies, mood and gesture tags allowed, and special blocks to show things in the terminal.
4. The text arrives in little pieces (SSE). A streaming parser takes out the tags (`[alegria]`, `[saludar]`, even if they come split between two pieces) and turns them into `cue`s for the avatar.
5. The clean text is cut into sentences. The **first sentence** is synthesized with Piper as soon as it ends (≥ 4 characters) so it starts speaking right away. The following ones are grouped (≥ 24 characters). Each audio carries marks so the gestures match the voice.
6. If Hermes uses tools, `tool.progress` events arrive → the Terminal tab shows the command and its output (with secrets hidden).
7. If Hermes asks for approval for a dangerous command, a dialog appears (once / this session / always / no).
8. At the end, `turn_end` with the full text, the final mood and metrics: time to first token and tokens/second.

### Text for speech
Before going to Piper: markdown, URLs, emojis, code blocks and tags are removed. Numbers and common symbols are left in a pronounceable form.

### Lip sync
Piper doesn't provide phonemes, so the shape of the mouth is **estimated from the audio's spectrum** while it plays: energy in bands (200–600, 600–1100, 1100–1700, 1700–3400, 4000–9000 Hz) → open (A), wide (E/I), round (O/U), teeth (S/CH). Plus the volume for how far it opens.

---

## 11. Features, one by one

### Conversation mode (hands-free)
- The microphone opens **once** and stays open until "End", hiding the app, or 3 minutes of silence.
- A continuous voice detector in the browser: 300–3400 Hz band, adaptive noise floor, a higher threshold while the assistant speaks (so its voice isn't mistaken for yours).
- It records in stretches so the start of the sentence isn't lost.
- If you speak while the assistant is speaking, its volume instantly drops to 20 %. The server transcribes and decides:
  - `ignore`: it was an echo or noise → the volume comes back.
  - `stop`: you said "stop", "wait" → it goes quiet.
  - `reply`: you were talking to it → it goes quiet and answers the new thing.
- It uses `navigator.audioSession` on iPhone (Safari 17+) to play through the speaker even with the phone on silent.
- Wake Lock, so the screen doesn't turn off.

### Avatar and styles (battery saving)
In the menu, "Avatar style":
- **Full**: a real photo animated in WebGL. Everything happens in the *fragment shader* by warping the photo: blinking, gaze, mouth with lips and teeth, eyebrows, head turns, mood color in the eyes/cores, scanning, glitch. The coordinates of the eyes/mouth are measured by hand on the image.
- **Little eyes + wave / Little eyes / Wave / Core**: a light 2D canvas. ~30 frames/s only when there's movement (speaking, listening, blinking, a gesture); still, ~6–8 frames/s. This mode also turns off the background's CSS animations.
- 7 moods (neutral, joy, affection, sadness, tiredness, anger, surprise) and ~16 gestures (wave, jump, nod, wink…), which the LLM chooses with tags such as `[alegria]` or `[saludar]`.
- Stored per device (localStorage).

### Photos: the assistant looks once and keeps the summary
- Camera button: the rear camera sits in a little window over the avatar (you can drag it to any corner). With the camera open, each message carries a snapshot.
- Gallery button in the text field: you choose a photo, the phone shrinks it, and it goes with the next message.
- The phone reduces it to **1280 px JPEG, quality 0.85** before sending (going down to 768 barely speeds it up: what takes time is writing the description).
- The server sends the photo to the vision model with a prompt: "describe in ≤ 120 words, in running text, everything relevant; this is all that will remain of the photo", plus your question.
- Hermes **only receives text**:
  ```
  [Camera photo: automatic description, the image is not stored]
  …summary…
  [/Photo]

  what is this?
  ```
- The image only lives in memory and is discarded. Nothing on disk, nothing in Hermes's cache. The assistant can remember *what the photo was about* (the summary stays in the conversation), but it can't look at it again.
- In the chat, below the message, a collapsible "What it saw" shows the summary.

Why this way instead of sending the image to Hermes? If the main model has no vision, Hermes describes the latest images again **on every turn** (slow) and keeps them 24 h in its cache, with the retention fixed in its code.

### Voice: languages, voices and services
More → **Voice**:
- **What language you speak**: this is how the app listens to you through the microphone. It's per account: in the same house one person can speak Spanish and another English. It can also detect it by itself (it fails more with short sentences).
- **Each agent's voice**: one for each, from any source, the same for everyone. Also from the agent's page.
- **Piper voices**: the ones that come included and run here, without internet. The official catalog has more than 180, in 56 languages; ▶ plays a sample before downloading it.
- **What listens to you** (Owner only): HMI's Whisper or a transcription server of yours, with a test before saving it.
- **Voice services** (Owner only): a server of yours with the OpenAI format, an OpenAI account or an ElevenLabs one. How they work, the spending cap and what leaves your network: [EQUIPO.md, section 21](EQUIPO.md#21-voices-languages-and-services).

The language of the menus is chosen separately (see [Each person's language](#each-persons-language)). The main agent replies in that language; meetings, tasks and reports, which everyone shares, come out in the language of the installation.

### Conversations
The thin line above the text field shows how much of the model's window the conversation takes up (measured with what Hermes has stored; a turn's `usage` is no good because it adds up all its calls). Hermes only summarizes it near the limit. **Summarize and continue** (in the drawer, or tapping the line twice) opens a new conversation with a summary of the current one as context.
- A side drawer with the conversations you had in the app.
- Search, rename and delete.
- **"Delete the N that aren't in use"**: clears all but the current one. The server decides, not the client's list, and it asks for a second tap to confirm.
- Hermes gives each conversation a title by itself after the first exchange.

### Terminal (tool monitor)
It shows, turn by turn, what the agent does: commands and output, web searches, pages visited, files read/written, images. Secrets (keys, tokens) are masked before being shown. It can be opened full screen. The agent can also send ```` ```monitor ```` blocks with markdown to "show" you something there.

### Memory
Menu → "Memory". What the main agent keeps in mind, in a list:
- **Core**: the entries of `MEMORY.md` (how the company works: technologies, ways of working, decisions that repeat). What each person told about themselves stays in their **notes per person**, apart, so that nobody gets mixed up with anybody else.
- **Memories**: Hermes's long-term memory (the LanceDB plugin), if it's active.
- **Search** filters by text (accents don't matter).
- **Forget** deletes a memory from wherever it is. It asks for confirmation, leaves "Undo" for a few seconds, and everything stays 30 days in the **trash** to be restored. The entries in the .md files are removed with the same lock Hermes uses, and only if they are identical to what you saw.
- **Live**: when the agent uses its memory in the middle of a chat, "✦ Remembered «…»" appears.

### Files the agent attaches
When the agent produces a file (a screenshot, an audio, a PDF…) Hermes announces it with a `MEDIA:/path` line. The app doesn't show that path: it shows the file below the message (an image that enlarges when tapped, an audio or video player, "Open PDF", "View text" or "Download"), and the voice doesn't read it. Only files the agent attached are served, from under the home folder or /tmp, up to 50 MB, with a link of its own that expires; never keys, credentials, `.env`, wallets or the app's private data, even if the agent attaches them.

### Team (subagents)
Menu → "Aurora's team". Aurora can have subagents, each with their role, personality, voice and folder (`~/equipo/<name>`), who work on the board's tasks. With the **direct OpenCode** engine (the one new agents have) each task is done by OpenCode with the agent's personality and HMI verifies it with tests; older ones can stay on Hermes + OpenCode or be switched all at once from the Team's front page. Details in [EQUIPO.md, section 19](EQUIPO.md#19-architecture-3-direct-opencode-verification-mcp-episodes-and-notifications).
- **View**: each subagent with their role, model and what they're on; the recent tasks with what was asked, what they delivered, errors and comments.
- **Adding one**: name + role (developer with OpenCode, researcher, writer or custom); the description and personality can be edited. It starts with no memory of its own (it doesn't inherit Aurora's).
- **Importing a project that already exists** (Projects → *Import an existing one*): from a folder on the machine or by cloning a repository. The team works on a copy, on the `hmi` branch, and your original isn't touched. How it works, how to take the work with you and its limits: [EQUIPO.md, section 20](EQUIPO.md#20-importing-a-project-that-already-exists).
- **Assigning a task**: a title, what has to be done and, optionally, with which OpenCode model. It's picked up in under a minute.
- **Reviewing**: approve or request changes (tasks under review), unblock, comment, archive; on a finished task, "Request changes" creates a follow-up task.
- **Reassigning**: a task that isn't being worked on (queued, paused, stopped or blocked) can be handed to another agent with **⇄ Reassign** on its page. It keeps the folder, the work done and the comments (with a note saying from whom to whom), and the new agent works with their own model. If it's being worked on, it's stopped first. Only between agents with the same engine and, if it belongs to a project, from the project's team. Also by chat: "give task X to María".
- **Removing one**: their memory and conversations are deleted; first, a full copy is kept for 30 days in the team's trash (and their folder, if you choose so), from where it can be restored.
- **Models** (More → Models): the default model and the model test, plus three sources to choose from on each agent's page: **your servers** on the network (llama.cpp, Ollama, LM Studio…), the **free ones from OpenCode** (nothing to configure; they run on the internet, so the task's code goes through their servers) and **your accounts** with internet providers (OpenRouter, DeepSeek, Anthropic, OpenAI, Google, Groq, Mistral, xAI, OpenCode Zen): you paste the key once and all its models appear. The key is kept in the team's OpenCode `auth.json` (only the file's owner can read it), the screen never shows it again, and OpenCode uses it inside the tasks' isolated environment: as with any agent that codes with a key, a malicious task could read it, so use keys with a spending limit. Only the Owner adds or removes accounts.
- You can also ask Aurora for all of this by chat: she uses HMI's MCP tools.
- **From another assistant** (your Hermes, Claude, OpenCode): Accounts and permissions → *Connect an assistant (MCP)* creates a key; the assistant uses `https://<your HMI>/mcp` with your role's permissions.
- **Notifications on your phone**: More → Task notices → *Turn on notifications here* (on iPhone, with the app installed on the home screen).
- **Listening to a meeting again**: when preparing a meeting, under Previous meetings → *Listen to this meeting*. Pending proposals can be decided by voice.
- **How they work inside** (OpenCode with `equipo programar` and `equipo revisar`, taking turns, working memory, each agent's powers, loops, the isolated Docker environment and the firewall): [EQUIPO.md](EQUIPO.md).
- **Team meeting**: Team → "Hold a meeting" (or "Meeting about this project" inside a project). The main agent opens it, each subagent tells what they did and where they got stuck, proposes up to 2 ideas (without repeating the others') and then everyone scores the others' proposals from 1 to 5. You can listen to it: each one speaks with their own voice, and the sentences appear as they are heard. At the end the proposals are sorted by score, with everyone's votes and reasons: **Approve** creates the task (you can change who does it) and **Discard** removes it. It has three tabs: **Room** (one tile per agent, like a video call: whoever is speaking lights up, with subtitles below), **Transcript** and **Proposals**. The agents don't use tools or Hermes sessions in the meeting: they talk directly with the main model. From each meeting **minutes** are kept: what each one said, which tasks were reviewed and what you decided on each proposal. The next meeting on the same topic continues from there: each agent only tells what's new, what was discarded isn't proposed again, and what was left undecided appears under Proposals to be settled. The minutes are shown when preparing the meeting, and can be forgotten.
- **The project's direction** (project Settings): goal, priorities, what not to do, and when it's finished. It lives in the project's `AGENTS.md`, which the agents read and can't touch: it guides every task and every meeting. You can write it, or tell Aurora in your own words (or by voice) so she sorts it out. The easiest is to talk it over: when creating a project Aurora asks you about the limits, and if you tell her "the limits are now…" or "I want meetings Monday to Friday at 9", she saves it (ask her and she undoes it); she never changes it on her own. Every change stays in the history, with its reason. Automatic meetings require the direction to have at least "Out of scope" or "Done when".
- **Automatic meetings**: on the project's page, the **Automatic** button, next to "Meeting about this project", says how they are set and configures them (also in Settings; Lead and Owner). They have two modes. **At set times**: at that time and on those days, if no task is being worked on, the team meets by itself, without voice; if it's busy it waits until it's free. If nothing changed since the last one, it's skipped, and after two meetings in a row with nothing new the project rests until something changes. **When there's no work**: as soon as the project runs out of tasks (and nobody is working), they meet, vote, the best ones become tasks and they work, and so on until the project is finished; if a meeting proposes nothing, the project is marked as finished, and if it proposes things that don't reach the score, it rests waiting for your decision (it never repeats in a loop). In both, the best proposals (by default the top 3 with a score of 3.5 or more) become tasks, with no daily cap; the rest are left for you to decide.

### Help inside the app
More → **Help and guides**: these same guides (what it is, how to use it, the team of agents, the roadmap and the licenses), with their contents, a search that takes you to the exact paragraph, and the illustrated manual in PDF. They are in the language each person chose for the app, and they are the project's files as they are, so they are always up to date with the installed version. **How it works inside** (the technical guide) is only for the Owner. Some screens (Models, Working memory, Accounts and permissions, Automatic meetings) have a **?** that opens the help right at the part that explains them.

### System panel
- **At the top, whether everything works**: Hermes, its connections (the app, Telegram) and the disk space. If something fails, it says what. It refreshes every 15 s.
- **Models**: "Measure speed" sends a fixed text straight to the model and shows the tokens per second and how long it takes to start.
- **Versions**: which OpenCode and which Hermes are installed, whether something new is out, and how to update or go back (see "Updating OpenCode and Hermes").
- **Scheduled tasks**: Hermes's, with their next and last run, and buttons to run now, pause or resume.
- **Maintenance** (Owner): restart Hermes (it asks for confirmation, never in the middle of a reply) and view its configuration, read only, with the keys hidden.
- Below each reply: "0.9 s · 90 tok/s" (or the total time if tools were used, because then tok/s means nothing).

### A menu that doesn't cover the avatar
On the phone the menu is a **half-height** sheet that starts right below the avatar, so you see the mood/style changes as you tap. A handle to enlarge it, ✕ to close; dragging down closes it. On desktop it's a side panel.

### Zen mode and the text field
- **Zen mode** (the speech bubble icon at the top): hides the avatar and leaves the conversation, the terminal (TERMINAL tab on the phone, on the left on desktop) and the controls to talk or write. It's remembered on each device; meanwhile the avatar stops animating (saves battery). The same button brings it back.
- **Writing**: Enter makes a new line; you send with the button (on a physical keyboard, Ctrl/⌘ + Enter). The field grows with the text up to ~40% of the screen and, with long texts, ⤢ enlarges it so you can comfortably read and edit what you pasted.
- Up to 12,000 characters per message (`HMI_MAX_TEXT`); near the limit a counter appears and, if you paste something longer, it tells you it was cut.
- What you're writing is saved as a draft: it isn't lost if the page reloads or the app closes.

### Desktop
≥ 900 px: avatar and terminal on the left, chat on the right, no tabs. A "full screen" mode for the avatar (Fullscreen API where available).

---

## 12. Security

- **Hermes only on 127.0.0.1.** Never expose it: it has a terminal and access to files.
- **Strict CSP**: no inline scripts or styles (everything in files). Any `style=""` or `onclick=""` is blocked, on purpose.
- **CSRF**: every POST requires an `Origin` equal to `https://<Host>`. The WebSocket validates the Origin and the cookie (and revalidates it on every message; it closes with 4401/4403).
- `Permissions-Policy`: `camera=(self)`, `microphone=(self)` (with `camera=()` the browser denies the camera without asking).
- Behind a proxy, trust `X-Forwarded-For` **only** if it comes from the proxy's IP; in nginx, *replace it* (don't append) so the client can't fake it.
- `data/` and `certs/*.key` with 600 permissions and **out of git** (`.gitignore` from the first commit).
- The configuration panel hides secrets; `${VAR}` references are shown as they are (they aren't secrets).
- The agent's dangerous commands go through explicit approval.
- For access from outside the house: a **VPN** (Tailscale/WireGuard), not open ports.

---

## 13. Day-to-day operation

The commands are in Spanish; what they print is in the language of the installation.

```bash
./hmictl                 # all the commands and how HMI is doing
./hmictl estado          # what's running
./hmictl arrancar        # start, and ./hmictl parar to stop
./hmictl doctor          # checks everything (Hermes, models, guard, isolation, certificate)
./hmictl logs hmi        # a service's messages: hmi, hermes, equipo, guard, proxy, postgres
./hmictl reiniciar       # restart everything; or one service: ./hmictl reiniciar hermes
./hmictl actualizar      # fetches HMI's new version and reinstalls (your data in ~/hmi stays)
./hmictl versiones       # which OpenCode and Hermes versions are installed, and which are out
./hmictl limpiar         # deletes HMI's old images (with --cache, Docker's cache too)
./hmictl importar-desde ~/code   # the folder projects are imported from (the app sees it read only)
```

- **Restarting cuts off the replies in progress** and, if it's Hermes, the tasks being worked on: do it with the team idle.
  When the number of agents working at once changes, the app offers to restart Hermes.
- **Backup**: copying `~/hmi` with the stack stopped (`./hmictl parar`) is enough.
- **Disk space**: every update leaves old images behind. `./hmictl limpiar` only deletes HMI's, and never something in use.
  With `--cache` it also empties Docker's build cache, which is machine-wide: it doesn't touch data, it only makes the next
  build slower.

### Updating OpenCode and Hermes, and going back

HMI comes with the versions it was tested with, and **nothing updates by itself**. Under **More → System → Versions** you see what's
installed, whether something new is out and what it brings.

- **OpenCode**: the Owner taps **Update**. The new version is downloaded, its signature is checked, and it's tested with a tiny
  task on a copy of its data. If it passes, it becomes active; if not, you stay on the one you had and it tells you why. To go
  back, there's the **Go back to…** button. It can't be changed while an agent is coding.
- **Hermes**: it holds the chats, the memory and the board, and it's inside the image, so it's changed on the machine:

```bash
./hmictl actualizar hermes           # the latest version (or a specific one: … hermes v1.0.8)
./hmictl volver hermes               # the previous one, with its data from that moment
```

  It builds the new version while HMI keeps running and tests it with a copy of your data, without network. Only then does it
  ask, stop for about a minute, save a copy and switch; if it doesn't start, it goes back by itself. It needs 6 GB free.
  **Going back loses the chats, the memory and the tasks from after the switch** (they are kept in
  `~/hmi/respaldos/hermes-descartado`); your projects aren't touched.

- **Development**: `python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt` and
  `.venv/bin/python -m pytest -q` (simulated Hermes, it touches nothing real).

---

## 14. Common problems and solutions

| Symptom | Cause | Solution |
|---|---|---|
| The microphone or camera don't ask for permission | It isn't trusted HTTPS | Install the CA and, on iPhone, turn it on under "Certificate Trust Settings" |
| iPhone: the certificate isn't accepted | Validity > 825 days, or `serverAuth`/SAN missing | Make the server's again (section 7) |
| iPhone: an empty strip at the bottom in the installed app | `visualViewport.height` is smaller than the screen in app mode | Without the keyboard, `.app` with `position: fixed; top: 0; bottom: 0`. Measure with `visualViewport` only when the keyboard is open |
| iPhone: the text field hides when the keyboard is open | iOS doesn't shrink the page with the keyboard | Set the app's height to `visualViewport.height` + `offsetTop` while a field is focused, and `scrollTo(0,0)` when it closes |
| iPhone: no sound | The AudioContext was created before a tap | Create it on the first `pointerdown`; `navigator.audioSession.type = "playback"` |
| iPhone: it doesn't respond after returning to the app | iOS froze the WebSocket | On `visibilitychange`/`pageshow`: ping; if there's no answer in 3 s, reconnect |
| "Transcribing…" forever | The local STT threw an uncaught exception | Every STT failure must send the client an error, never hang |
| A slow remote STT delays everything | A long timeout before the fallback | 15 s timeout, 3 s to connect, then local Whisper |
| "not_found" when chatting with Hermes | Hermes ≥ 0.23 requires the session to exist | `POST /api/sessions` first; if it was deleted, create one with a new id |
| Photos: "I couldn't see the photo" | The vision model isn't loaded (LM Studio without VRAM) | Free the GPU / "keep loaded"; try "Measure speed" under More → System |
| Slow photos, and Hermes stores images | Hermes re-describes images every turn | Describe them in HMI and send only text (section 11) |
| The camera leaves a black hole over the WebGL avatar | A `<video>` on top of a WebGL canvas | Draw the video on a `<canvas>` with `requestVideoFrameCallback`, with the `<video>` invisible |
| Glow with dark spots on the little eyes | `destination-out` cuts the glow too | Draw the eyes on a separate canvas and apply the glow when copying them |
| LM Studio returns 400 when streaming | It doesn't accept `stream_options` | Retry without `stream_options` |
| I deleted the conversation but it remembers things | The memory is separate | Ask it to forget, or edit `~/hmi/hermes/memories/MEMORY.md` / `USER.md` |

---

## 15. Where to go from here

What's next (the installer tested on clean machines, a ready-to-use virtual machine image, .NET and other technologies) is in
[HOJA-DE-RUTA.md](HOJA-DE-RUTA.md).

---

*Made with Hermes Agent, FastAPI, Piper, Whisper and open models running at home.*
