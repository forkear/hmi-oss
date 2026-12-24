# Technical specification: HMI with avatar and voice for Hermes Agent

A document to **rebuild the project from scratch** without having the code. It's written for a developer or an AI agent: it includes the architecture, network contracts, algorithms, exact constants, prompts, the avatar's full shader and the design decisions with their reasons.

Conventions:
- `{ASISTENTE}`: the character's name (in the UI, logs and prompts). `{USUARIO}`: the owner's name.
- Hosts and IPs are examples: `myserver.lan` (runs HMI + Hermes), `192.168.1.20` (LLM + STT), `192.168.1.30` (vision).
- Language of the code, logs, prompts and comments: **Rioplatense Spanish**. That's why prompts, mood tags and message keys appear in Spanish here. The interface is translated (§24, *Languages*). Commit messages in English.
- Hard frontend restriction: **CSP without `unsafe-inline`**. No inline `<script>`, `style=""` or `onclick=""`; no `style` attributes in generated SVG either. Dynamic colors through CSS variables or classes.

Sections 0 to 24 describe the original core (one app talking to one agent), with the later additions noted; the team, the stack and the installer are in sections 26 and 30.

---

## 0. Summary on one screen

- **Backend**: Python 3.11+, FastAPI + Uvicorn. The core has no database: small JSON files in `data/`.
- **Frontend**: HTML + CSS + JS with ES modules, **no build and no dependencies**.
- **Brain**: Hermes Agent (OpenAI-compatible API on `127.0.0.1:8642`, with sessions, tools, memory, cron and Telegram). HMI is one more channel; it doesn't store conversations.
- **Voice**: Piper TTS in process (CPU, ONNX). STT: remote Whisper (OpenAI API) with a local Whisper "base" as backup.
- **Vision**: HMI describes the photo with a VL model (OpenAI API) and **discards the image**; Hermes only receives text.
- **Transport**: one WebSocket per device (`/ws`), JSON in text frames; photos in binary frames.
- **Concurrency model**: one turn per person at a time (`hub.turn`); all of that person's devices see the same chat live; the audio only goes to the device that started the turn.

---

## 1. Project tree

```
server.py                     CLI: serve | set-password
requirements.txt              the app's dependencies
requirements-dev.txt          pytest, pytest-asyncio, pyflakes (websockets for the CDP test scripts)
pytest.ini                    asyncio_mode = strict, testpaths = tests (async tests with @pytest.mark.asyncio)
hmi/__init__.py
hmi/config.py                 Settings (frozen dataclass) from environment variables
hmi/auth.py                   PasswordStore, SessionStore, LoginLimiter
hmi/hermes.py                 Hermes client + CHANNEL_PROMPT
hmi/mood.py                   mood/gesture tags + streaming TagParser
hmi/voice.py                  TTS (Piper), STT (remote→local), speakable(), SentenceSplitter
hmi/vision.py                 Vision.describe(), photo_message(), split_photo()
hmi/monitor.py                describe() for tools, redact(), find_call()
hmi/memory.py                 Memory panel: list of MEMORY.md/USER.md + LanceDB, search
hmi/runtime.py                shared instances, State, Client, Turn, Hub, health()
hmi/conversations.py          sessions: list, history, switch, delete, resume
hmi/turn.py                   run_turn(), start_turn(), turn_stats(), parse_image()
hmi/speech.py                 handle_audio(), handle_voice(), decide()
hmi/system.py                 System panel: status, jobs, config, speed_test, restart_gateway
hmi/versions.py               OpenCode and Hermes versions; update OpenCode and go back
hmi/hermes_check.py           trial of a new Hermes version before switching
hmi/usage.py                  usage: token ledger (data/usage.db), reports and model comparison
hmi/effort.py                 how much each agent thinks: levels each model accepts
hmi/voices.py                 Piper voices: installed, official catalog, samples, download, choice
hmi/hearing.py                transcription server: choose, test, save
hmi/voice_services.py         voice servers and ElevenLabs
hmi/i18n.py + lang/           the server's languages
hmi/help.py                   the guides inside the app
hmi/app.py                    FastAPI: middleware, HTTP routes, WebSocket
public/index.html             a single page; <script type="module" src="/js/main.js">
public/manifest.webmanifest   PWA (display: standalone, theme #05060b)
public/ca.html + css/page.css instructions to install the CA (page.css: loose pages)
public/css/app.css
public/fonts/cinzel-latin.woff2
public/img/avatar.jpg         the character's portrait (see §22.3) + PWA icons
public/js/main.js             the app
public/js/audio.js            VoicePlayer, Recorder, unlockAudio, audioSession
public/js/conversation.js     VoiceLoop (continuous VAD)
public/js/avatar.js           PhotoAvatar (WebGL) + Avatar host with styles
public/js/avatar-lite.js      LiteAvatar (canvas 2D: eyes/wave/core)
public/js/avatar-svg.js       backup vector avatar + MOODS/ACTIVITY/GESTURES tables
public/js/camera.js           Camera (getUserMedia + capture)
public/js/monitor.js          Terminal tab
public/js/memory.js           Memory panel (loaded on demand)
public/js/i18n.js + lang/     the app's languages
public/vendor/three/          local Three.js (ES modules + OrbitControls, MIT)
public/js/markdown.js         minimal, safe markdown
public/js/gallery.js          floating image/video windows
scripts/make-certs.sh         own CA + server certificate
scripts/restart.sh            lint + tests + restart + health
scripts/build-three.sh        updates public/vendor/three/ (downloads from npm and verifies the signature)
scripts/asistente-hmi.service user systemd unit
tests/                        pytest with a simulated Hermes (httpx.MockTransport / monkeypatch)
data/                         auth.json, sessions.json, state.json (0600, out of git)
certs/                        ca.crt, ca.key, server.crt, server.key (0600, out of git)
voices/                       Piper voice .onnx + .onnx.json
```

`.gitignore` from the first commit: `data/`, `certs/*.key`, `certs/*.crt` (unless you want to version ca.crt), `__pycache__/`, `.venv/`, `voices/`.

---

## 2. Configuration (`hmi/config.py`)

`Settings` is a `@dataclass(frozen=True)`; each field is read from an environment variable with a default. Global instance `settings = Settings()`.

| Field | Env | Default |
|---|---|---|
| host | `HMI_HOST` | `0.0.0.0` |
| port | `HMI_PORT` | `8200` |
| lang | `HMI_LANG` | `es` |
| tls | `HMI_TLS` (≠"0") | `True` |
| trusted_proxies | `HMI_TRUSTED_PROXIES` | `""` |
| cert_file / key_file | `HMI_CERT` / `HMI_KEY` | `certs/server.crt` / `certs/server.key` |
| public_dir | — | `ROOT/public` |
| data_dir | `HMI_DATA` | `ROOT/data` |
| hermes_url | `HERMES_URL` | `http://127.0.0.1:8642` |
| hermes_key | `HERMES_API_KEY`, otherwise `API_SERVER_KEY=` from `$HERMES_HOME/.env` | — |
| context_window | `HMI_CONTEXT_WINDOW` | `120064` |
| vision | `HMI_VISION_URL/_MODEL/_KEY`, otherwise `auxiliary.vision` from `$HERMES_HOME/config.yaml` | dict `{url, model, key}` |
| stt_url | `HMI_STT_URL` | `http://192.168.1.20:8001/v1/audio/transcriptions` |
| stt_language | `HMI_STT_LANGUAGE` | `es` |
| piper_voice | `HMI_PIPER_VOICE` | `voices/<voice>.onnx` (default voice) |
| voices_dir | `HMI_VOICES` | `ROOT/voices` (downloaded voices) |
| voice_langs | `HMI_VOICE_LANGS` | empty: all (or the catalog's languages, separated by commas) |
| screenshots_dir | `HMI_SCREENSHOTS` | `$HERMES_HOME/cache/screenshots` |
| hermes_home | `HMI_HERMES_HOME` | `~/.local/share/hmi/hermes`; in the stack `$HMI_HOME/hermes` (never the user's `~/.hermes`) |
| embeddings | `HMI_EMBEDDINGS_URL/_MODEL/_KEY`, otherwise `plugins.lancedb.embedding` from `$HERMES_HOME/config.yaml` (the key comes from the `api_key_env` variable) | dict `{url, model, key}`; `http://127.0.0.1:8300/v1` by default |
| session_days | `HMI_SESSION_DAYS` | `30` |
| max_audio_bytes | — | `8 MiB` |
| max_image_bytes | — | `6 MiB` |
| max_text_chars | `HMI_MAX_TEXT` | `12000` (maximum length of a message; the textarea uses the same `maxlength`) |

Reading `$HERMES_HOME/.env`: `K=V` lines, ignore `#`, strip quotes. `${VAR}` values in the YAML are resolved against `os.environ` and then against that `.env`. If PyYAML or the file is missing, environment variables only (don't fail).

---

## 3. `server.py`

- `python server.py` → `serve`; `python server.py set-password` → asks for a password (≥ 8 characters, twice with `getpass`), `passwords.set()`, `sessions.revoke_all()`.
- `serve`:
  - If `tls`, it requires cert and key to exist; `uvicorn.run("hmi.app:app", ssl_certfile, ssl_keyfile, ...)`.
  - If `tls=False`, it **only** allows `host` to be `127.0.0.1`/`::1`/`localhost` (meant to sit behind nginx); otherwise it exits with an error.
  - `ws_max_size=12 MiB`, `server_header=False`, `proxy_headers=bool(trusted_proxies)`, `forwarded_allow_ips=trusted_proxies or None`.
- Logging: `"%(asctime)s [%(levelname)s] %(name)s: %(message)s"`, `datefmt="%H:%M:%S"`. A filter on the `httpx` logger drops lines with `/health ` (periodic checks).

---

## 4. Authentication (`hmi/auth.py`)

- Private, atomic JSON writes: `os.open(tmp, O_WRONLY|O_CREAT|O_TRUNC, 0o600)` → `json.dump` → `os.replace(tmp, path)`. The temporary file has a random name (`<file>.<hex>.tmp`): two simultaneous writes don't clash.
- **UserStore** (`hmi/users.py`, `data/users.json`): `{username: {name, role, created, salt, hash, n, r, p, dklen}}`, same scrypt. Username `^[a-z0-9][a-z0-9._-]{1,30}$`; roles `dueno` (Owner), `lider` (Lead), `dev` (Developer), `observador` (Viewer); at least one Owner always remains. Additions and changes under an `RLock` (reading, changing and saving happens one at a time), a `users.json.bak` copy before each change, and if the file can't be read it is **not** taken as empty (the change is rejected: accounts are never wiped out). `verify` takes the same time whether the user exists or not.
- **Permissions** (`users.required(kind)` / `allowed(role, kind)`): each WebSocket message is checked against its role before anything happens. Sets `VIEW` (observador), `DEV`, `LEAD`; **what isn't in any of them is Owner only** (a new message is born restricted).
- **PasswordStore** (`data/auth.json`): the single password of installations from before accounts; only used while there is no account. `salt = token_bytes(16)`; `hashlib.scrypt(pw, salt, n=2**15, r=8, p=1, maxmem=64 MiB, dklen=32)`. Stores `{salt, hash, n, r, p, dklen}` in hex. `verify` recomputes with the stored parameters and compares with `hmac.compare_digest`. It runs in `asyncio.to_thread` (it's slow on purpose).
- **SessionStore** (`data/sessions.json`): token = `secrets.token_urlsafe(32)` goes in the cookie; on disk the key is `sha256(token)` → `{created, seen, ua[:200], user}` (empty `user` = a session from before accounts, belonging to the first Owner). `revoke_user(u)` closes all of a person's (password change, removal). TTL = `session_days`. Sliding expiry: if `now - seen > 3600`, it updates `seen` and saves (it doesn't write on every request). `_prune()` on load. `revoke`, `revoke_all`.
- **LoginLimiter** (in memory, per IP): 5 free attempts; from the 5th failure on, a block of `min(3600, 60 * 2**(fails-5))` seconds. `success()` clears it.
- Cookie: name `hmi_session`, `HttpOnly`, `Secure`, `SameSite=Strict`, `Path=/`, `max_age = session_days*86400`.

---

## 5. Hermes Agent: what you need to know about the server

Hermes (v0.23.x) exposes, with `Authorization: Bearer <API_SERVER_KEY>`:

| Method and path | Use |
|---|---|
| `GET /health` | 200 if it's alive |
| `GET /health/detailed` | `{status, version, gateway_state, platforms:{telegram:{state},...}, readiness:{checks:{disk:{status,used_percent,free_bytes},...}}}` |
| `POST /api/sessions` `{"id","source":"api_server"}` | Create a session. 200/201 ok; 409 with `error.code != "session_deleted"` = already exists; 409 `session_deleted` = **id retired forever** |
| `GET /api/sessions?limit=200` | `{data:[{id,title,source,preview,message_count,started_at,last_active,ended_at,hidden}]}` |
| `GET /api/sessions/{id}` | `{session:{...}}` or the object directly |
| `PATCH /api/sessions/{id}` `{"title"}` | Rename |
| `DELETE /api/sessions/{id}` | Delete (transcript included) |
| `GET /api/sessions/{id}/messages` | `{data:[{role, content, tool_calls, tool_call_id, tool_name, timestamp}]}` |
| `POST /v1/chat/completions` (stream) + `X-Hermes-Session-Id` header | A turn |
| `POST /v1/runs/{run_id}/approval` `{"choice": once|session|always|deny}` | Approve a dangerous command |
| `POST /v1/runs/{run_id}/stop` | Stop the turn |
| `GET /api/jobs` | `{jobs:[{id,name,schedule:{display},enabled,state,next_run_at,last_run_at,deliver,last_status,last_output}]}` |
| `POST /api/jobs/{id}/run|pause|resume` | Cron actions |

SSE stream of `/v1/chat/completions`:
- `:` lines = keepalive (every ~10 s). `event: <name>` lines set the type of the next `data:`. An empty line resets the event.
- `event: hermes.tool.progress` → `data: {toolCallId, tool, label, emoji, status: "running"|"completed"}`. **It doesn't carry the result**: that's read afterwards from `/messages`.
- `event: approval.request` → `data: {run_id, command, description, pattern_key, choices}`.
- `event: error`, or `data` with an `error` field → the turn failed *inside* a 200.
- No event: OpenAI chunks (`choices[].delta.content`, `delta.reasoning_content`, `usage`). The first chunk with an `id` gives the `run_id`.
- `data: [DONE]` ends it.

Other facts about Hermes that shape the design:
- The agent's memory = `$HERMES_HOME/memories/MEMORY.md` + `USER.md` (with configurable character limits). Deleting sessions does **not** touch it.
- If the main model has no vision and it's sent images, Hermes re-describes them with the auxiliary model on **every turn** (it repeats the last 3) and caches them for 24 h in `$HERMES_HOME/cache/images/` (retention fixed in its code). That's why HMI describes and discards (§10).
- Cron jobs only deliver to gateways (Telegram, etc.); through the API you see `last_output`.
- To user text with an image, Hermes appends `\n[Image attached at: <path>]` (+ `\n[screenshot]`); HMI cleans it when showing the history (regex `\n*\[Image attached at: [^\]\n]*\](?:\n\[screenshot\])?`).
- Telegram messages arrive with a `Gateway message origin (JSON data...}` header + an optional `Do not guess...insufficient.`; audios as `{"text": "..."}` (sometimes in quotes). Clean them when showing.

---

## 6. Hermes client and channel prompt (`hmi/hermes.py`)

`httpx.AsyncClient(base_url, headers=Bearer, timeout=Timeout(connect=10, read=120, write=30, pool=10))`.

`stream_chat(session_id, text)` sends:

```json
{"model": "hermes-agent", "stream": true,
 "messages": [{"role": "system", "content": CHANNEL_PROMPT}, {"role": "user", "content": "<texto>"}]}
```

and yields `Event(kind, data)` with `kind ∈ {id, text, reasoning, tool, approval, usage, done}`. Status ≠ 200 → `HermesError(status, body[:300])`. An error inside the stream → `HermesStreamError(message)` (a subclass with status 200).

`CHANNEL_PROMPT` (system on every request; Hermes adds personality and memory). It's in Spanish: it explains to the agent that it has an animated body, that its reply is shown and read aloud, the mood and gesture tags it can use, the ```` ```monitor ```` block and the photo block:

```
Este mensaje llega por la HMI: la app web de {USUARIO} donde tenés un cuerpo, un avatar animado
(<descripción visual del avatar> y núcleos de luz que cambian de color con tu ánimo). Tu respuesta se
muestra en pantalla y se lee en voz alta con Piper, así que hablá natural y breve, como cara a cara:
sin markdown, listas, tablas ni emojis, salvo que {USUARIO} pida algo que lo necesite (código, datos).
Tu avatar se mueve con etiquetas entre corchetes que escribís dentro del texto; no se muestran ni se
leen y se ejecutan justo cuando decís esa parte.
- Ánimo (empezá SIEMPRE con uno y cambialo si tu emoción cambia): [neutral] [alegria] [cariño]
  [tristeza] [cansancio] [enojo] [sorpresa]
- Gestos (opcionales, 0 a 3 por respuesta, solo cuando salgan naturales): [saltar] [girar] [saludar]
  [asentir] [negar] [reverencia] [bailar] [espada] [timidez] [festejar] [temblar] [suspirar] [guiñar]
  [beso] [pelo]
Tenés un monitor al lado tuyo en la pantalla: lo que hacés con tus herramientas (terminal, búsquedas,
navegador, archivos) aparece ahí solo, así que no hace falta que leas en voz alta comandos ni salidas
largas: resumí lo importante. Para MOSTRARLE algo a {USUARIO} (el clima, una tabla, una lista, una
imagen, links), escribilo en un bloque ```monitor con markdown (títulos, listas, tablas, imágenes
![](https://...), links) y decile en voz algo como 'mirá, te lo dejo en el monitor'. Ese bloque no se
lee en voz alta. Podés acompañarlo con el gesto [mostrar].
Si el mensaje empieza con un bloque [Foto de la cámara: …] … [/Foto], es la descripción de lo que
{USUARIO} te muestra con la cámara de su teléfono (la foto no se guarda: solo queda esa descripción).
Respondé como si lo estuvieras viendo con él y relacionalo con las fotos anteriores de la charla si
viene al caso. Si te pregunta un detalle que la descripción no tiene, decíselo con naturalidad en vez
de inventarlo.
Ejemplo de formato (no de contenido): [alegria] [saludar] ¡Hola! Qué bueno verte. [sorpresa] ¿Ya lo
terminaste? [festejar] ¡Bien ahí!
```

(In the code it's a single string; the real line breaks are only before each "- " and each paragraph.)

Other methods: `health()` (GET /health, timeout 3), `ensure_session(id)` (see §5: True if created or existing; False if retired or error; 401/403 → `HermesError`), `history(id, limit=80)` (user/assistant only; separates the image note and the photo block), `raw_messages(id)`, `list_sessions()`, `get_session()`, `rename_session()`, `delete_session()`, `approve()`, `stop()` (timeout 5, ignores errors).

---

## 7. Mood and gesture tags (`hmi/mood.py`)

```python
MOODS = {"neutral":"neutral","alegria":"joy","carino":"love","tristeza":"sad",
         "cansancio":"tired","enojo":"angry","sorpresa":"surprised"}
ACTIONS = {"saltar":"jump","girar":"spin","saludar":"wave","asentir":"nod","negar":"shake",
           "reverencia":"bow","bailar":"dance","espada":"sword","timidez":"shy","festejar":"celebrate",
           "temblar":"shiver","suspirar":"sigh","guinar":"wink","beso":"kiss","pelo":"hairflip",
           "mostrar":"present"}
_TAG = re.compile(r"\[\s*([^\[\]\n]{1,16}?)\s*\]")
```

- Normalization: lowercase + NFKD without diacritics (`[cariño]`→`carino`, `[guiñar]`→`guinar`).
- `classify(name)` → `("mood", v)` | `("action", v)` | `None`.
- `strip_tags(text)`: removes only recognized tags; collapses double spaces.
- `last_mood(text)`: the text's last mood (for the history).

**TagParser** (streaming; a tag may arrive split between chunks). State: `buf`, `last` (last character emitted), `after_tag`. `MAX_TAG = 18`.

```
feed(chunk):
  buf += chunk
  while buf:
    i = buf.find("[")
    if i == -1: emit text(buf); buf = ""; break
    if i > 0: emit text(buf[:i]); buf = buf[i:]
    j = buf.find("]")
    if j == -1:
      if len(buf) > MAX_TAG or "\n" in buf: emit text(buf[0]); buf = buf[1:]; continue
      break                      # wait for more data
    tag = classify(buf[1:j]) if j <= MAX_TAG else None
    if tag: output.append(tag); after_tag = True; buf = buf[j+1:]
    else: emit text(buf[0]); buf = buf[1:]
emit text(t):
  if after_tag and t starts with " " and last ∈ {"", " ", "\n"}: t = t[1:]   # no double space
  if t is empty: return
  after_tag = False; last = t[-1]; merge with the last ("text", …) if there is one
finish(): emit text(buf) and empty it
```

Output: a list of `("text", str)` | `("mood", v)` | `("action", v)`.

---

## 8. Voice (`hmi/voice.py`)

### TTS (Piper)
- Lazy loading: `from piper_tts import PiperVoice` (≥1.4) with fallback `from piper import PiperVoice`; `PiperVoice.load(path)`.
- `_synth(text)`: `wave.open(BytesIO, "wb")` + `voice.synthesize_wav(text, w)` → WAV bytes.
- `asyncio.Lock`: Piper isn't reentrant; one sentence at a time, in `asyncio.to_thread`.
- `synth(text)`: applies `speakable()`, returns `None` if it ends up empty or fails (the voice **never** brings down the turn).
- `warm_up()` at startup (loads the model in a thread).

### speakable(text)
In order: remove ```` ``` ```` blocks (also unclosed ones) → `[t](url)`→`t` → URLs → `"el enlace"` → `` `x` ``→`x` → `[*_#>|~]+`→space → emojis (`[\U0001F000-\U0001FAFF☀-➿️‍]`) → bullets at the start of a line → collapse spaces.

### SentenceSplitter
- `_END = re.compile(r"(.+?[.!?…:;](?=\s)|.+?\n)", re.DOTALL)`.
- `min_chars=24`, `first_min_chars=4`: the **first** sentence goes out as soon as it ends ("Hi!") to lower the voice's latency; the following ones are grouped up to ≥ 24 characters.
- Code blocks: on seeing ```` ``` ```` it emits what came before as final, enters `in_code` and discards until the closing.
- `flush()` at the end of the turn.

### STT
- Client `httpx.AsyncClient(timeout=Timeout(15, connect=3))` (if the remote one hangs, switch quickly to the local one).
- Remote: `POST stt_url` multipart `file=("voz.<ext>", bytes, mime)`, `model=whisper-1`, `language` = the person's (or none, to detect it) → `json.text`. `ext` by mime: webm, ogg, m4a (audio/mp4), mp3, wav.
- Local (backup on **any** exception from the remote): a lazily loaded Whisper "base" (faster-whisper, without PyTorch), with a lock and in a thread.
- The server comes from `hearing.server()`: the one chosen in the app (`data/stt.json`) or, if nothing was chosen, `HMI_STT_URL`. After a failure it isn't retried for 60 s, and the notice appears only once.
- `remote_ok()`: any HTTP response to a GET (timeout 3) = alive.

### Several voices
- `TTS.use(path, speaker)` changes the current voice; `synth(text, path=None, speaker=None)` uses the current one or a specific one (for demos). Up to `KEEP = 2` loaded voices (LRU, ~100 MB each). Speaker with `SynthesisConfig(speaker_id=…)` (piper-tts ≥ 1.4).
- `hmi/voices.py`:
  - Catalog: `https://huggingface.co/rhasspy/piper-voices/resolve/main/voices.json` (6 h cache), trimmed by `HMI_VOICE_LANGS` if set, and with a valid key `^[a-z]{2,3}_[A-Z]{2}-\w+-(x_low|low|medium|high)$`.
  - Installed: `voices_dir/*.onnx` with its `.onnx.json`, plus the default voice if it's in another folder.
  - Current: `state.voice = {key, speaker}` if still installed; otherwise `HMI_PIPER_VOICE`'s. Applied at startup.
  - Sample of a voice that isn't installed: `<voice folder>/samples/speaker_<n>.mp3` (≤ 3 MB).
  - Download: only the catalog's `<key>.onnx` and `<key>.onnx.json` files, to `*.part`, verifying each one's `md5_digest`; only then `replace`. Progress by whole percentage. If it fails, nothing is left behind.
  - Delete: only inside `voices_dir` and never the voice in use.
  - `DEMO`: the sample sentence in each language. Speaker names `M/F` → man/woman; translated countries; quality x_low/low/medium/high → very low/low/medium/high.

---

## 9. Shared state (`hmi/runtime.py`)

- Instances: `passwords`, `sessions`, `limiter`, `hermes`, `tts`, `stt`, `vision`.
- **Who is using the app in this task**: `current_user` (`ContextVar`). Each person's WebSocket sets it; tasks created from there (`asyncio.create_task`) inherit it. Without a person (background tasks) it's `None`. `who()` → `{username, name, role}`; `owner_name()` = the first Owner.
- `State` → `data/state.json` = `{"people": {username: {session_id, context, pending_context, resume_title}}}`: **one chat per person** with the same agent. `state.data` / `state.session_id` / `state.update()` are `current_user`'s (the first Owner uses the key `""`, which is the chat from before accounts; the others start at `hmi-<username>`). The old format (`{session_id, context}`) is read as the Owner's chat.
- `Client(ws, tts=False, id, user, role)`: `send(dict)` = `ws.send_text(json.dumps(msg, ensure_ascii=False))`, swallows exceptions (dead client).
- `Turn(id, origin: Client, task, run_id, text, mood="neutral", stopped=False)`.
- `Hub` = one `Room` per person (`clients`, `turn`, `active`). From a person's task, `hub.clients`, `hub.turn`, `hub.active` and `hub.broadcast` are their room's: two people can be in a turn at the same time. Without a person, `broadcast` reaches everyone and `turn` is any in progress (for whatever waits until nobody is speaking). `broadcast_all(msg)`: always to everyone.
- With two or more accounts, each message to Hermes starts with `[Habla <name> · <role>]` (`turn.speaker_tag`): the agent knows who is speaking.
- `health()` → `{ok: hermes and (stt_remote or stt_local), hermes, voice, stt_remote, stt_local}` (booleans only: it's exposed without a session).
- `watch_health(30 s)`: logs changes and, except for the first one, does `broadcast({"type":"health","hermes":ok})`.

---

## 10. Vision: describe and discard (`hmi/vision.py`)

```python
PHOTO_OPEN = "[Foto de la cámara: descripción automática, la imagen no se guarda]"
PHOTO_CLOSE = "[/Foto]"
PROMPT = ("Sos los ojos de una asistente. Describí esta foto sacada con la cámara de un teléfono, en "
  "español rioplatense y en texto plano (sin markdown, sin listas ni títulos), en 120 palabras "
  "como máximo: qué es, objetos y personas, colores, textos visibles (transcribilos tal cual), "
  "cantidades y contexto. Esta descripción es lo único que va a quedar de la foto: priorizá lo "
  "que sirva para entenderla y reconocerla después.")
```

- `image_mime(bytes)`: magic bytes `FF D8 FF` (jpeg), `89 50 4E 47 0D 0A 1A 0A` (png), `RIFF....WEBP` (webp). Anything else → invalid.
- `describe(image, question)`: if there's a question, it appends `\nLa persona pregunta: «{question[:300]}». Incluí los detalles necesarios para responderlo, pero no lo respondas vos.` Body: `model`, `max_tokens: 350`, `temperature: 0.2`, one user message with `text` + `image_url` parts (base64 data URL). Timeout `connect=5, read=60`. Removes `<think>…</think>`. Errors → `VisionError`.
- `photo_message(summary, text)` = `f"{PHOTO_OPEN}\n{summary without PHOTO_CLOSE}\n{PHOTO_CLOSE}\n\n{text}"`.
- `split_photo(text)` with regex `re.escape(OPEN) + r"\n(.*?)\n" + re.escape(CLOSE) + r"\n*"` (DOTALL) → `(remaining_text, summary|None)`.
- The image only lives in memory during `run_turn`; `image = None` is set as soon as there's a summary.

---

## 11. A turn (`hmi/turn.py`)

### start_turn(client, text, source, image=None, shot=None)
1. `text = text.strip()[:max_text_chars]`; if empty and there's an image → `IMAGE_PROMPT = "¿Qué ves en esta imagen?"`; if empty → return.
2. If `hub.turn` → error "{ASISTENTE} is still replying.".
3. Creates `Turn(id=token_hex(6))`, `hub.turn = turn`, `await ensure_current_session()` (§12). If it fails: releases it and error "I can't reach Hermes.".
4. `broadcast user_message {turn, text, source, ts, image: bool, shot}` and `turn_start {turn}`.
5. `prefix = state.pending_context` (and clears it) — hidden context when resuming chats from another channel.
6. `turn.task = create_task(run_turn(...))`; when it finishes: `push_session_info(delay=4)` (Hermes titles the session after the first exchange).

### run_turn(turn, user_text, image, prefix)
- `voiced = turn.origin.tts and tts.available`.
- A `speech` queue + a `speaker()` task: for each sentence, it extracts `\x00<n>\x00` markers (indexes into the `cues` list), synthesizes the remaining text and sends **only to the origin** `audio {turn, seq, text, cues:[...], data: base64 WAV | null}`. If the origin disconnected, it discards.
- `emit(segments)`:
  - text: accumulates in `turn.text` (without spaces at the start of the first text), `broadcast delta {turn, text}` and, if `voiced`, `splitter.feed()` → sentences to the queue.
  - cue (`mood`/`action`): updates `turn.mood`; sends `cue {turn, kind, value}` to **everyone except** the voiced origin; for the voiced origin it adds `cue` to the list and puts `\x00<idx>\x00` into the splitter so the gesture travels inside the audio of its sentence (voice-gesture sync).
- If there's an image: `broadcast looking`, `vision.describe(image, question)` (the question is `""` if the text was IMAGE_PROMPT), `broadcast photo {turn, text: summary}`, `user_text = photo_message(...)`.
- Hermes stream: `id`→`run_id`; `text`→`emit(parser.feed())`; `reasoning`→`broadcast thinking` at most every 1.5 s; `tool`→`broadcast tool {turn, id, tool, label, emoji, status}` and, if `completed`, `create_task(push_tool_detail)`; `approval`→`broadcast approval {turn, run_id, command, description, choices (default ["once","deny"])}`; `usage`→store.
- Metrics: `t_start` before the stream, `t_first` on the first text/reasoning/tool event, `used_tools`.
- Exceptions → a message to the user:
  - `CancelledError` → `stopped=True`, `hermes.stop(run_id)` in the background.
  - `VisionError` → the vision model didn't respond.
  - `HermesStreamError` → "{ASISTENTE} couldn't reply: {msg}"
  - `HermesError` 401/403 → Hermes rejected HMI's key; 429/503 → Hermes is busy; other → Hermes returned an error.
  - `httpx.HTTPError` → Hermes can't be reached.
- `finally`: if it wasn't cut off, `splitter.flush()` to the queue; if it was, empty it. Put `None` (end). If there was no error or cut and the text is empty → an "it didn't reply anything" error. Context: `state.context = min(100, round(prompt_tokens*100/context_window))`. `hub.turn = None`. `broadcast turn_end {turn, text, mood, stopped, error, context, stats}`. Wait for the speaker (or cancel it if it was cut off).

### turn_stats(t_start, t_first, usage, used_tools)
`{ttft: t_first−t_start (2 dec), total (1 dec), tokens: completion_tokens, tps, tools}`; `tps = tokens/(end−t_first)` **only if** tokens ≥ 20, generation > 0.2 s and no tools (with tools the time includes their execution and the number would lie).

### push_tool_detail(turn, call_id, tool)
Up to 3 attempts (waiting 0.4 s · attempt): `find_call(raw_messages, call_id)`; when there's a result, `broadcast tool_detail {turn, id, ...describe()}`.

### parse_image(value)
Accepts `bytes` (binary frame) or a data URL `data:image/(jpeg|png|webp);base64,...` (old clients). Checks size ≤ 6 MiB and magic bytes. `shot_id`: `[\w-]{1,40}`.

### stop_current_turn(timeout=5)
Cancels `hub.turn.task` and waits for it to close (Hermes accepts a new turn right away).

---

## 12. Conversations (`hmi/conversations.py`)

- `SOURCE_LABELS = {api_server:"HMI", telegram:"Telegram", cli:"Terminal", discord, signal, whatsapp}`; `HIDDEN_SOURCES = {"cron"}` (never listed or deleted).
- `new_session_id()` = `time.strftime("hmi-%Y%m%d-%H%M%S-") + token_hex(2)`.
- `session_summary(s)` → `{id, title (or "untitled conversation"), preview[:120] cleaned, source, label, own: source=="api_server", count, ended, active:False, last_active, current: id==state.session_id}`.
- `session_list()`: filters hidden ones, sorts by `last_active` desc, and marks `active=True` on the **first unfinished one of each external channel** (the one that channel is using).
- `ensure_current_session()`: if `hermes.ensure_session(state.session_id)` is False (retired id), create another id, save it (keeping `pending_context` and `resume_title`) and `broadcast switched {..., notice}` saying the previous conversation no longer exists and a new one was started.
- `switch_session(id, history, **extra)`: `ensure_session`, `state.update(session_id, context=0, pending_context, resume_title)`, `broadcast switched {session, history, context:0, ...extra}`.
- `clear_current_session(client)`: deletes the current one in Hermes (if it exists) and switches to a new one. The server decides (the client's message counter arrives late).
- `delete_inactive(scope)`: `own` → all the `own` ones except the current; `other` → all the external ones except the `active` ones. Returns `(deleted, failed)`.
- `resume_context(sess, items)`: a transcript of the latest messages (each ≤ 400 chars, total ≤ 6000), as a hidden context block in Spanish asking the agent to continue naturally from there. On the first turn it's put before the message; after that turn the session is renamed `"{title} (retomada)"`.
- `clean_user_text()`: removes the resume context block and Telegram's gateway header, and unwraps `{"text": "..."}`.
- `conversation_history(id, limit=80)`: walks through `raw_messages`; groups each assistant reply with its `tools` (max. 12, through `monitor.describe`, texts cut to 1500); user messages with `image`/`photo`; assistant with `mood = last_mood`, text without tags or Telegram marks (`[[audio_as_voice]]`, `MEDIA:\S+`); drops empty assistants without tools.

---

## 13. Incoming voice (`hmi/speech.py`)

### is_noise_transcript(text)
Normalizes (lowercase, no signs except Spanish letters). Empty → noise. Short real answers (`si, sí, no, ok, dale, hola, bien, ya, eso, obvio, claro, listo, gracias {assistant}`) → **not** noise. ≤ 2 letters → noise. Typical Whisper hallucinations → noise: "gracias por ver", "gracias por ver el video", "subtítulos realizados por la comunidad de amara.org" (and variants), "suscríbete", "música", "aplausos", "risas", "silencio", or anything with "amara.org".

### decide(text, spoken, during) → ignore | stop | reply
```
STOP_WORDS = {espera, esperame, espere, aguarda, aguanta, para, pare, parala, basta, listo, stop,
              silencio, momento, alto, callate, shh, chito, suficiente, corta,
              <the assistant's name and how Whisper mishears it>}
words = [a-zñ]+ words without accents
if noise: ignore
if during and 1 ≤ len(words) ≤ 4 and all ∈ STOP_WORDS: stop
echo = words in `spoken` (what the assistant was saying)
heard = words − echo
if heard is empty: ignore
if not during: reply
meaningful = heard − STOP_WORDS
if len(meaningful) ≤ 1 and len(meaningful) < len(heard): stop     # "{ASISTENTE}, wait"
if len(heard) < 2: ignore                                         # "uh-huh", leftover echo
if echo and len(heard)/len(words) < 0.4: ignore                   # almost all of it was its echo
reply
```

### handle_audio (voice note in the chat)
base64 → bytes (≤ 8 MiB) → `transcribing` → STT (any failure: `transcript {text:"", error}`; **never** leave the client hanging) → noise: `transcript {noise:true}` → otherwise, `transcript {text}` and `start_turn(..., "voice", image, shot)`.

### handle_voice (conversation mode)
The same, but it answers `voice_result {action, text, error?}`. `during = msg.during or hub.turn != None`. If `stop`/`reply`: `stop_current_turn()`; if `reply`: `start_turn` with the text (and the snapshot, if any).

---

## 14. Tool monitor (`hmi/monitor.py`)

`redact(text)` applies, in order:
1. `(?i)\b([A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|PWD|AUTH)[A-Z0-9_]*\s*[=:]\s*)("?)[^\s"']{4,}` → `\1\2••••••`
2. `(?i)(bearer\s+)[a-z0-9._\-]{12,}` → `\1••••••`
3. `\b(sk|pk|ghp|gho|xox[baprs]|hf)[-_][A-Za-z0-9_\-]{12,}` → `••••••`
4. `-----BEGIN … PRIVATE KEY----- … END …` blocks → `-----PRIVATE KEY (oculta)-----`

`describe(tool, args, result, screenshots_dir)` → a dict with `kind`:
- `terminal`, `process_manage` → `terminal {command[:600], output[:4000], exit_code}`
- `execute_code` → `terminal {command: code[:1500], language, output}`
- `web_search` → `search {query, results:[{title,url,description}] max 6, text if there are no results}`
- `web_extract` → `web {url, title, text[:3000]}`
- `browser_*` → `web {action, url, title, screenshot: "/api/shot/<name>" if it exists in screenshots_dir, text}`
- `read_file|write_file|patch|search_files` → `file {path, text}` (for write_file, the content written)
- `image_generate` → `image {prompt, image (https only)}`; `vision_analyze` → `image {prompt, image, text}`
- anything else → `generic {args: "k: v" of the first 3 scalars, text}`

Tool output: if it's JSON, the first field present among `output, stdout, diff, content, text, result, message, error`; otherwise, the indented JSON. Everything goes through `redact` and is trimmed.

`find_call(messages, call_id)`: walks from back to front; the result is the `role=tool` message with that `tool_call_id`; the name and arguments, from the `tool_calls[]` with that id.

---

## 14 bis. Memory panel (`hmi/memory.py`, `public/js/memory.js`)

Shows Hermes's memory as a list with text search (the previous version was a 3D constellation; the backend still gives positions and neighbors, which the list ignores).

- **Sources.** `core_entries()`: `$HERMES_HOME/memories/MEMORY.md` and `USER.md`, separated by `§` lines; stable id `core-<memory|user>-<sha1[:12]>`. `lance_facts()`: the `memories` table in `$HERMES_HOME/lancedb/` (Hermes's LanceDB plugin), rows with `kind == "fact"` from the `hermes` workspace (or empty), the newest 2000; `turn` rows are only counted.
- **Vectors.** Memories bring their own. The core entries are computed with the **same** embeddings service the plugin uses (`settings.embeddings`, OpenAI API `/embeddings`), cached by text. If the service doesn't answer, `notice` explains it.
- **Layout and edges** (unused by the list): normalized vectors → 3D PCA (SVD) → scale to radius 1 → short-range repulsion; each node is joined to its most similar neighbor if cosine ≥ 0.45, and to up to 3 neighbors if they are in the top 15 % of pairs.
- **Cache.** `signature()` = mtime of the two .md files + version of the Lance table; if it didn't change, `graph()` returns the same dict.
- **Search.** `search(q)`: cosine of the query against every node; returns up to 12 with a score ≥ max(0.45; 85 % of the best).
- **Live.** `turn.memory_event()` (from `push_tool_detail`): `lancedb_recall` → `memory_recall {query, ids}` with the exact ids the tool returned; `lancedb_remember` / `lancedb_forget` / `memory` → `memory_changed`.
- **Talking about it.** A button on the card → WS `memory_start {id}`. The server looks up the node (`MemoryGraph.node()`, it never uses text from the client), builds `start_context(node, related)` (the memory + up to 3 related ones, as hidden context) and does `switch_session(new id, pending_context=…, memory={label, text, group, kind})`. The user's first message carries that context (the same mechanism as resuming a Telegram chat). The client closes the panel and shows the memory as `blockquote.memory-seed`. Blocked while a turn is in progress.
- **Forgetting** (`hmi/forget.py`, `Forgetter`). Core: `forget_core(group, id)` = exclusive lock on `<file>.lock` (Hermes's, `fcntl.flock`) → reread from disk → `parse_entries` (same as Hermes: `split("\n§\n")`, strip, no empty ones) → the entry has to be there **exactly once** with that fingerprint, otherwise `ForgetError` without touching anything → check that the result is the original minus that entry → full copy of the .md to the trash → atomic replacement. LanceDB: `forget_rows(fact_id, turn_ids)` deletes by exact id (validated `[A-Za-z0-9_-]`), only `fact` + `turn`, after saving the rows in Arrow (with their vector); it verifies the count. `MemoryGraph.traces(id)`: `turn` fragments where it appears (provenance, cosine ≥ 0.72, or ≥ 2 distinctive terms / 1 strong one). The server only deletes fragments it computed itself for that memory. Trash: `data/memory-trash/` (`index.json` + copies), 30 days; `restore(id)` puts the entry back in its place (under the lock) or re-adds the missing rows. WS: `memory_traces`, `memory_forget {id, traces}`, `memory_trash`, `memory_restore {id}`; after forgetting/restoring → `memory_changed`.
- **Privacy.** Texts go through `monitor.redact()` and are cut to 1500 characters. Behind the login, like the whole WebSocket.
- **Frontend.** `memory.js` is only imported when opening the panel (Menu → "Memory").
- **Dependency.** `lancedb` in HMI's environment (requirements.txt), only for reading and forgetting.

---

## 14 ter. Attachments (`hmi/media.py`)

- `media_paths(text)`: `MEDIA:/path` or `MEDIA:~/path` lines (Hermes's convention, may come between backticks); `strip_media()` removes them from the text shown (`history_payload`, `turn_end`) and `voice.speakable` doesn't read them. The client also hides them while streaming.
- `MediaStore.register(path)` → `{token, name, kind (image|audio|video|pdf|text|file), size, mime}` or `{name, error}`. `check()`: real path (`resolve`, follows links) under `~` or `/tmp`, regular file ≤ 50 MB, not on the blocklist (folders `.ssh .gnupg .aws .kube .docker …`; names `.env*`, `id_*`, `*.pem/.key/.p12/.kdbx/.gpg`, `credential/secret/password/token/wallet/seed/private`, `auth.json`, `sessions.json`…), outside HMI's `data/` and `certs/` and Hermes's private configuration. Random tokens in memory, 7 days; revalidated when serving.
- `GET /api/media/{token}/{name}` (session cookie): `FileResponse` with Range; text as `text/plain`, image/audio/video/PDF inline, everything else (html, svg, zip…) as an `application/octet-stream` download.
- `turn_end.media` and `history[i].media` → `addAttachments()` in `main.js` (gallery for images, `<audio>/<video>` with `playsinline`, links for PDF/text/download, a pink notice if it was blocked).

---

## 15. System panel (`hmi/system.py`)

- `redact(obj)`, recursive over Hermes's YAML: if the **key** matches `(key|token|secret|passw|credential|auth)` (i) and the value isn't a bool/number → `"•••"`, unless it starts with `${` (a reference, not a secret).
- `config_text()` = `yaml.safe_dump(redact(config), allow_unicode=True, sort_keys=False, width=100)`.
- `models()` → `{main: {label, url, model, key}, vision: {label, ...}}` (from `model.base_url/default/api_key` and from `settings.vision`).
- `status()` → `{ok, version, gateway, platforms:{name:state}, disk:{used, free_gb}, checks:{name:status}, model, jobs:[{id,name,schedule (display),enabled,state,next,last,deliver,last_status}]}`. The jobs come under `jobs` (accept a direct list or `data` for compatibility).
- `job_action(id, action)`: `action ∈ {run,pause,resume}` and an `id` matching `[\w.:-]{1,120}`; otherwise, False without calling.
- `restart_gateway()`: `settings.hermes_restart` (`HMI_HERMES_RESTART`, split with `shlex`) with `create_subprocess_exec` (no shell).
- `speed_test(target)`: a streaming POST straight to the model (without Hermes) with a fixed prompt asking for about 120 words, `max_tokens 300`, `temperature 0.3`, `stream_options: {include_usage: true}`. If it answers 400 → retry **without** `stream_options` (LM Studio doesn't accept it). Measures `ttft`, `tokens` (from `usage.completion_tokens`, or the number of chunks with content/reasoning → `estimated: true`), `tps` (if generation lasted > 0.05 s) and `total`. Errors: `HTTP <code>: <error.message from the body>` or a connection error. Timeout `connect 5, read 120`.

### Versions and updates (`hmi/versions.py`, `deploy/hermes.sh`)

- `deploy/versions` pins the tested versions (`OPENCODE_VERSION`, `HERMES_REF`, `HERMES_COMMIT`). `deploy/construir.sh` builds
  everything with them; `deploy/lib.sh` has what's shared with `hmictl` and `instalar`. If the user chose another version and HMI later
  brings a newer one, HMI's wins.
- **Images**: Hermes is installed in the `hermes-build` stage, slimmed down (no graphical interfaces or `node_modules`, with the system's
  ffmpeg) and copied to `hmi-hermes:<version>`; `hmi:<version>` is built on top and shares its layers. They all carry the
  `hmi.image=1` label, which is the only thing `limpiar_imagenes` deletes (without forcing).
- **OpenCode**: messages `versions` (Viewer), `opencode_update` and `opencode_revert` (Owner). The executable is downloaded from the npm
  registry (`opencode-linux-{x64,x64-baseline,arm64}`), its sha512 `integrity` is verified and it's kept in
  `sandbox/opencode-bin/<version>/opencode`; `sandbox.opencode_mounts` mounts it read only over the image's. `try_out` runs a real task
  with a copy of `opencode.db` and checks the JSON output, the file created, and that `usage.py` and `live.py` can read the database. When
  going back, the database copy is only used if the format changed. State: `data/versions.json`.
- **Hermes**: the app can't build images (`docker_guard.py`), so it's a command. `hmi/hermes_check.py` copies the data online and tests, in
  the candidate image and with `--network none`: the CLI, the internal functions HMI uses, the gateway's API, the columns HMI reads, and that
  no tasks or messages are lost. The copy for going back is kept in `respaldos/hermes-antes.tar`.

---

## 16. HTTP app and WebSocket (`hmi/app.py`)

### Lifespan
Warn if Hermes's key is missing; `create_task(tts.warm_up())`; log `health()`; warn if there's no voice, vision or STT; launch `watch_health()`. On shutdown: cancel the watcher and close the httpx clients for Hermes, STT and vision.

`FastAPI(docs_url=None, redoc_url=None, openapi_url=None)`. Extra MIME types: `.webmanifest` → `application/manifest+json`, `.woff2` → `font/woff2`.

### Security middleware (every response)
- Methods other than GET/HEAD: require `Origin == "https://" + Host`, otherwise **403** (CSRF).
- Headers:
  - `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob: https:; media-src 'self' blob: data:; connect-src 'self' wss://{host}; font-src 'self'; manifest-src 'self'; worker-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'`
  - `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`
  - `Permissions-Policy: microphone=(self), camera=(self), geolocation=()` (with `camera=()` the browser denies the camera without asking)
  - `Cross-Origin-Opener-Policy: same-origin`
  - `Cache-Control: no-cache` by default (static files update without restarting)

### Routes
| Route | Auth | Response |
|---|---|---|
| `GET/HEAD /` | no | `public/index.html` (with the account's language in `<html lang>`) |
| `GET /api/me` | no | `{authenticated, configured}` |
| `POST /api/login` `{username, password}` | no | 200 `{ok, lang}` + cookie; 401 `{error:"invalid"}` (after `sleep(0.6)`); 429 `{error:"locked", retry_after}`; 400 |
| `POST /api/logout` | cookie | revokes and clears the cookie |
| `GET /api/health` | no | 200 / 503 with the booleans |
| `GET /api/shot/{name}` | cookie | a screenshot from Hermes's browser; `name` must match `[\w.-]{1,120}\.(png|jpe?g|webp)`; `Cache-Control: private, max-age=3600` |
| `GET /api/manual.pdf` | cookie | the illustrated manual, in the account's language |
| `GET /ca.crt` | no | `certs/ca.crt` as `application/x-x509-ca-cert` |
| `WS /ws` | cookie + Origin | see below |
| `/*` | no | `StaticFiles(public/)` mounted last |

### WebSocket
- `accept()`, then invalid Origin → `close(4403)`; invalid cookie → `close(4401)`. The cookie is **revalidated on every message** (logging out on another device or changing the password cuts it off instantly).
- `parse_frame(frame)`:
  - text → `json.loads`;
  - binary → `n = big-endian uint32 from the first 4 bytes`; `header = json(data[4:4+n])`; `header["image"] = data[4+n:]`.
  - Any error → ignore the message.

**Client → server** messages:

| type | fields | action |
|---|---|---|
| `hello` | `tts` | `ready {history, busy, hermes, context, voice, session}` |
| `settings` | `tts` | stores the client's voice preference |
| `chat` | `text`, `image?`, `shot?` | `start_turn(..., "text")` |
| `audio` | `mime`, `data` (b64) , `image?`, `shot?` | `handle_audio` task |
| `voice` | `mime`, `data`, `spoken`, `during`, `image?`, `shot?` | `handle_voice` task |
| `stop` | — | cancels the turn's task |
| `approve` | `run_id`, `choice` ∈ once/session/always/deny | `hermes.approve` → `broadcast approval_done {run_id, choice, ok}` |
| `speak` | `text`, `id` | `speech {id, data}` (standalone TTS, "listen" button) |
| `new_session` | — | rejected if there's a turn; `switch_session(new)` |
| `clear_session` | — | rejected if there's a turn; `clear_current_session` |
| `delete_inactive` | `scope` own/other | rejected if there's a turn; `deleted_many {count, failed}` + `sessions` |
| `sessions` | — | `sessions {items}` |
| `open_session` | `id` | own → `switch_session(id, history)`; external → `preview {session, history}` (read only, the other channel's thread isn't cut) |
| `resume_session` | `id` | new session with `pending_context`, `resume_title`, `resumed {title,label}`, `previous` (last 10) |
| `rename_session` | `id`, `title` (≤ 80) | renames; if it's the current one, `session_info` |
| `delete_session` | `id` | (not cron) deletes; `deleted {id}`; if it was the current one, switches to a new one; then `sessions` |
| `ping` | — | `pong` |
| `system` | — | `system {...status, models:{k:{label,model}}}` |
| `system_config` | — | `system_config {text}` |
| `speedtest` | `target` main/vision | `speedtest {...}` |
| `job` | `id`, `action` | `job_done {id, action, ok}` and `system` 1.5 s later |
| `ui_lang` | `lang` | the account's app language; replies `ui_lang {lang}` and the app reloads |
| `help` | — | `help {docs, manual}`: the guides that role can read, in the account's language |
| `voices` | — | `voices {current:{key,speaker}, installed:[…], available:[…], downloading, error}` |
| `voice_demo` | `key`, `speaker?` | `voice_demo {key, speaker, mime, data}`: installed → Piper WAV with the `DEMO` sentence; from a service → mp3; otherwise → official mp3 sample |
| `agent_voice` | `agent`, `key`, `speaker?` | an agent's voice, from Piper or `srv:…`; stored for everyone, and sends the demo |
| `speech_lang` | `lang` | the language that person speaks (`""`, `auto` or a code) |
| `usage` | `slug`, `agent`, `days`, `tz` | usage of the team, a project or an agent (`usage.report`) |
| `agent_effort` / `agent_effort_set` | `agent`, `level` | its model's thinking levels and the chosen one (`effort.py`); changing it, Lead |
| `stt_test` / `stt_save` | mode, url, key, model | what HMI listens with (`hearing.py`, `data/stt.json`), Owner only |
| `voice_service_add` / `_refresh` / `_set` / `_remove` | the service's data | voice services (`voice_services.py`), Owner only |
| `voice_download` | `key` | `voice_progress {key, pct}` … `{done}` or `{error}`, then `voices` |
| `voice_delete` | `key` | deletes from `voices_dir` (never the voice in use), then `voices` |
| `restart_gateway` | — | rejected if there's a turn; `gateway {state: restarting}` → restart → waits up to 40 s for `/health` → `gateway {state: up|down}` (or `failed {message}`) → `system` |

Operations on a session (`open/resume/rename/delete`) first check that it exists and, except for renaming, that there's no turn in progress.

**Server → client** messages: `ready`, `health`, `user_message`, `turn_start`, `looking`, `photo`, `thinking`, `delta`, `cue`, `audio`, `tool`, `tool_detail`, `approval`, `approval_done`, `turn_end`, `transcribing`, `transcript`, `voice_result`, `speech`, `voices`, `voice_current`, `voice_demo`, `voice_progress`, `session_info`, `switched`, `sessions`, `preview`, `deleted`, `deleted_many`, `system`, `system_config`, `speedtest`, `job_done`, `gateway`, `error {message}`, `pong`.

---

## 17. Frontend: structure and state

### Layout (`index.html`)
```
.app#app [data-stage=normal|compact|full] [data-panel=chat|term]
  header.hud           #convBtn (☰) · logo + #convTitle · #status[data-state] · #voiceBtn · #menuBtn
  section.stage#stage  canvas#particles · div#avatar · readouts #moodReadout/#actReadout · #caption
                       #stageTerm · #stageFull · #stageCam · .cam#cam(video#camVideo + canvas#camView)
                       #camBar(#camFlip, #camShot, #camClose) · #stageToggle
  nav.tabs             #tabChat · #tabTerm (#monitorLed, #termBadge)
  section.chat.panel#panelChat   #previewBar · .log#log (role=log) · #jump
  section.term.panel#monitor     bar (#monitorTitle, #monitorExpand, #monitorClose) · #monitorBody
  footer.dock#composer [data-mode=type|record|talk]
     #attachPreview(#attachImg, #attachClear)
     .dock__type:  #talkBtn · [#attachBtn + input#attachInput(file, image/*) + textarea#input(maxlength 12000, enterkeyhint=enter) + #inputExpand] · #inputCount · #actionBtn[data-mode=mic|send|stop]
     .dock__rec:   #recCancel · canvas#recWave · #recTime · #recSend
     .dock__live:  #talkPill[data-state] · #talkPillText · #talkMute · #talkEnd
#login (form#loginForm, #password, #loginBtn, #loginError, link to /ca.html)
#menuBackdrop + .sheet#menu[data-size=half|full]   (header #menuHead with #menuGrip and #menuClose;
     context #ctxVal/#ctxFill, styles #avatarStyles, moods #moods, gestures #gestures,
     #openSysBtn, #openConvBtn, #newChatBtn, #clearChatBtn, #logoutBtn)
#sysBackdrop + .sheet.sheet--sys#sys[data-size=full] (#sysBack, #sysClose, #sysHermes, #sysRestart,
     #sysModels, #sysJobs, #sysConfigBtn, pre#sysConfig)
#convBackdrop + aside.drawer#convDrawer (#convClose, #convNew, #convSearch, tabs [data-tab=own|other], #convList)
#toast · #gallery
```

Meta tags: `viewport width=device-width, initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content`; `theme-color #05060b`; `apple-mobile-web-app-capable yes`; `apple-mobile-web-app-status-bar-style black-translucent`; `apple-mobile-web-app-title`; manifest; icons.

### Look (CSS tokens)
```css
--bg:#05060b; --bg-2:#090c15; --panel:rgba(10,14,26,.88); --panel-2:#111729;
--line:rgba(0,240,255,.14); --line-2:rgba(0,240,255,.36);
--cyan:#00f0ff; --cyan-2:#8cfbff; --mag:#ff2a6d; --mag-2:#ff7aa2; --mag-deep:#6e0d33;
--yel:#fcee0a; --gold:#e3be6a; --gold-2:#f6dc96; --text:#e4efff; --muted:#8796b0; --faint:#4b5873; --ok:#39ff88;
--font: system-ui stack; --mono: ui-monospace stack; --display:"Cinzel" (local woff2);
--safe-top: env(safe-area-inset-top,0px); --safe-bottom: env(safe-area-inset-bottom,0px);
--stage-h: clamp(200px, 34dvh, 400px); --cut:10px;
```
"Netrunner" style: corners cut with `clip-path`, scanlines (`repeating-linear-gradient` in `.fx-scan` with `mix-blend-mode: overlay`), a grid in perspective under the avatar, HUD corners, a gold Cinzel logo with chromatic aberration (`::before/::after` with `attr(data-text)`), a yellow action button, a green terminal `#39ff88`.

`.app` grid: `rows: auto auto auto minmax(0,1fr) auto`, `areas: hud / stage / tabs / panel / dock`. Desktop (≥ 900 px): avatar + terminal on the left, chat + dock on the right, no tabs. Landscape on a phone: avatar at the side. `data-stage=full`: `hud / stage / dock`.

### Height on iPhone (important)
- `.app { position: fixed; left:0; right:0; top: var(--app-top, 0); bottom: 0; height: var(--app-h, auto); }`.
- `fitViewport()` (on `visualViewport` resize/scroll, window resize, orientationchange, focusout): **only if** an `input/textarea/select/contentEditable` is focused **and** `visualViewport.height < screen.height * 0.75` (keyboard open) does it set `--app-h = vv.height` and `--app-top = vv.offsetTop`; otherwise it removes them. Reasons:
  - iOS doesn't shrink the page with the keyboard: without this the dock is covered.
  - In the installed PWA, `visualViewport.height` without a keyboard is **smaller** than the screen and left an empty strip at the bottom.
- On `focusout`: `scrollTo(0,0)` (iOS leaves the page shifted).
- HUD with `padding-top: calc(var(--safe-top) + 12px)`; dock with `padding-bottom: calc(8px + var(--safe-bottom))`.

### Local state and storage
`localStorage` with a prefix (JSON values): `tts` (voice on/off), `avatarStyle`, `camCorner`, the draft and zen mode. Nothing else is stored on the client.

---

## 18. Frontend: connection and chat (`main.js`)

- `init()`: `GET /api/me` → if authenticated `connect()`, otherwise `showLogin()`; if it fails, retries every 4 s with the avatar "sleeping". A warning if `!isSecureContext`.
- `connect()`: never two sockets (if one is `CONNECTING/OPEN`, return). `onopen` → `hello {tts}`, ping every 25 s. `onclose` → 4401/4403 = login; other = "Offline — retrying" status, avatar to `sleeping` after 6 s, close the turn in progress with an error, reconnect with backoff `delay *= 1.8` up to 12 s (starting at 1 s).
- `wakeUp()` on `visibilitychange` (visible), `pageshow` (persisted) and `online`: `resumeAudio()`; if there's no socket, connect; if there's an "open" one, send `ping` and, if no `pong` arrives in 3 s, close it and reconnect (iOS leaves zombie sockets when suspending).
- `send(msg)`: if `msg.image` → binary `photoFrame(msg)`; otherwise, JSON. Offline → toast.
- `photoFrame(msg)`: separates `image` (data URL), generates `shot` (random id), keeps the data URL in a `Map shots` (max 8) to show your own photo without it coming back over the network, builds `[uint32 BE length][JSON][bytes]`.
- Rendering: user bubbles (with a thumbnail if `shot` is in the map, or a "📷" icon if it came from another device; a collapsible "What {ASISTENTE} saw" with the `photo` summary); replies with safe markdown (`markdown.js`: escapes everything, http(s) links only, ```monitor blocks go to the terminal), day separators, "jump to the latest message", metadata (time + listen button + copy + `stats`: `"0.9 s · 90 tok/s"` or `"3.1 s · 5.5 s using tools"`).
- `delta` builds the text live; without voice, the avatar's mouth "talks" with a synthetic rhythm (`0.18 + 0.32·|sin(9.5t)|·(0.6+0.4·sin(3.1t))`) as long as deltas keep arriving (`fakeTalkUntil = now + 450 ms` on each one).
- `cue` → `applyCues`: `mood` → `avatar.setMood` + the menu's buttons; `action` → `avatar.play`.
- `audio` → `player.enqueue(data, text, cues)`; the cues fire when that sentence starts playing; subtitle (`#caption`) with the sentence.
- `approval` → a card with the command and buttons (once / this session / always / no).
- Composer: `#actionBtn` is mic (empty), send (with text or an attached photo) or stop (turn in progress). Enter = new line; you send with the button (Ctrl/⌘+Enter on a physical keyboard; respect `isComposing`). Autosize up to the CSS `max-height` (~40% of `--app-h`), then internal scroll; with > 3 lines `#inputExpand` appears (`#composer[data-expanded]`: ~62% of the height, hides `#talkBtn`). `#inputCount` appears from 80% of the maximum; pasting something longer than the free space shows a toast. Draft in `localStorage` (`hmi.draft`, 400 ms debounce), restored on load and deleted on send. On focus on a phone the stage becomes `compact` (except camera, full or zen); on blur it comes back.
- **Zen mode** (`#zenBtn` in the HUD, `.app[data-zen=on]`, stored in `hmi.zen`): grid `hud / tabs / panel / dock` (desktop: `hud hud / term chat / term dock`), only the stage is hidden; tabs and terminal stay the same. It closes the camera and pauses the avatar (`Avatar.setPaused`: the full one stops requesting frames, the light ones switch to a 1 s timer). Phones ≤ 400 px: the "online" status shows only the dot.
- Voice note: `Recorder` (MediaRecorder; mimes in order `audio/webm;codecs=opus`, `audio/mp4`, `audio/webm`, `audio/ogg;codecs=opus`), wave in `#recWave` with the last 400 levels, automatic stop at 90 s, sent as `audio` (base64) with `snapshot()`.
- `frame()` loop: with the full avatar or with voice/microphone active it uses `requestAnimationFrame`; in saver mode and idle, `setTimeout(frame, 100)` (10/s). On each frame: `loop.tick()` in conversation, input levels, automatic exit from conversation after 180 s without voice, `avatar.setMouthShape(player.mouthShape())`, `avatar.setMouthLevel(player.level())`.

---

## 19. Audio in the browser (`audio.js`)

- iOS: `AudioContext` is created **only** inside a gesture (`pointerdown` once/capture). `unlockAudio()` creates/resumes the context and plays a silent 1-sample buffer. `resumeAudio()` on return.
- `navigator.audioSession.type` (Safari 17+): `"playback"` normally (plays with the phone on silent and through the speaker); `"play-and-record"` while there's a microphone (`micOpened/micClosed` counter).
- `VoicePlayer`: graph `BufferSource → Analyser(fftSize 1024, smoothing 0.45) → Gain → destination`. A queue of `{ready: Promise<AudioBuffer>, text, cues}` (decodes in parallel, plays in order). `generation` invalidates everything pending on `stop()`. `duck(level)` = `gain.setTargetAtTime(level, now, 0.04)`. `level()` = `min(1, rms·5.5)`.
- **Mouth shape** (`mouthShape()`), calibrated with Piper (energy per band with f² pre-emphasis; Piper doesn't provide phoneme alignment, this replaces it):
  ```js
  // energy with f² pre-emphasis (kHz) per band, from getFloatFrequencyData (dB → power)
  low = band(200,600); f1 = band(600,1100); mid = band(1100,1700); hi = band(1700,3400); sib = band(4000,9000)
  voiced = low+f1+mid+hi+1e-12; level = this.level()
  if (level < 0.05) return {open:0, wide:0, round:0, teeth:0}
  sibR = sib/(voiced+sib); front = hi/voiced; openR = f1/(low+f1+1e-12)
  teeth = c01((sibR-0.45)/0.25)
  open  = c01(level*(0.25+1.3*openR)*(1-0.75*teeth))            // A
  wide  = c01((front-0.2)/0.25)*(1-c01((openR-0.4)/0.25))*(1-teeth) // E/I
  round = c01((0.25-front)/0.2)*(1-teeth)                          // O/U
  ```

---

## 20. Conversation mode (`conversation.js` + `main.js`)

`VoiceLoop`:
- `getUserMedia({audio:{echoCancellation, noiseSuppression, autoGainControl: true}})` **only once** on entering (on iOS opening/closing the microphone per turn changes the audio session: cuts, volume jumps, repeated permissions).
- Two analysers: `meter` (overall level, fftSize 1024) and `vad` behind `highpass 300 Hz → lowpass 3400 Hz`.
- Recording in stretches with `MediaRecorder.start(250)`; each stretch has its own array of chunks. In silence, the stretch is renewed every 4 s → when you start talking, the beginning is already recorded.
- Calibration: for the first 700 ms, `noise = max(noise, rms)` (starting at 0.006).
- `tick()` per frame (dt max. 100 ms):
  - threshold `thr = playback ? max(0.03, noise·4) : max(0.018, noise·3)`; voice starts after `onset = playback ? 300 : 180` ms above it.
  - at rest, `voiced` decays at half speed; without playback, `noise = 0.995·noise + 0.005·v`.
  - while speaking: the sentence ends after `endSilence = playback ? 650 : 1100` ms of silence, or at 30 s.
  - a sentence with < 350 ms of real voice = noise → `reset()` (and `onspeechcancel`).
  - otherwise: stop the recorder, in `onstop` build the Blob and call `onutterance(blob, mime, {duration, voicedMs, playback})`; open a new stretch.
- `setMuted` disables the tracks; `setPlayback(on)` is handled by main.js according to the player.

In `main.js`:
- `enterTalk()`: checks support (HTTPS), `unlockAudio`, turns the voice on, `loop.start()`, `talk` dock, large stage, screen **Wake Lock**.
- `onspeechstart` → if the assistant is speaking, `player.duck(0.2)` instantly.
- `onutterance` → `send voice {mime, data, spoken: sentences it was saying (only if speaking), during, image: snapshot()}`; 15 s timeout without `voice_result` → restore the volume.
- `voice_result`: `ignore` → `duck(1)`; `stop`/`reply` → `player.stop()`, `nod` gesture.
- Status pill: muted / "I'm listening…" / "One moment…" / speaking / "Thinking… (you can interrupt)" / "I'm listening, talk whenever you like".
- Tapping the avatar while it speaks or thinks cuts it off (`player.stop()` + `stop`).
- Leaving: the button, app hidden (`visibilitychange`), or 180 s without voice.

---

## 21. Camera and photos

- `camera.js`: `getUserMedia({video:{facingMode:{ideal: "environment"|"user"}, width:{ideal:1920}, height:{ideal:1080}}, audio:false})`, a button to switch cameras. Preview drawn on `<canvas id=camView>` with `requestVideoFrameCallback` (or rAF); the `<video>` stays 2 px and invisible. Reason: a `<video>` over a WebGL canvas leaves an empty rectangle in Chromium.
- A little window `.cam[data-corner=tl|tr|bl|br]` over the stage: tap = enlarge/shrink; drag (8 px threshold) = drop in the nearest corner with a FLIP animation; the corner is remembered.
- `capture()`: a canvas with the longest side ≤ 1280 px → `toDataURL("image/jpeg", 0.85)`, with a CSS flash (`.is-flash`).
- Gallery: `#attachInput` (file, `image/*`) → `shrinkImage(file, 1280, 0.85)` (`img.decode()` respects EXIF orientation) → preview above the dock with ✕; it travels with the next message (text, voice note or sentence).
- `snapshot()`: first the attached one (and clears it), otherwise a capture if the camera is open.
- The yellow shutter sends only the photo (the server uses `IMAGE_PROMPT`).
- Measured: 1280 vs 768 px barely changes the total time (what takes time is the model writing); 1280 is kept because it reads texts better. Description ~1.5–2 s with an 8B VL.
- When the app is hidden the camera stops (iOS cuts it anyway) and resumes on return.

---

## 22. Avatar

### 22.1 Interchangeable host (`avatar.js` → `Avatar`)
`new Avatar(container, particlesCanvas, style)`, `STYLES = ["full", "eyes-wave", "eyes", "wave", "core"]`. It keeps `{mood, activity, monitor, compact}` and passes them to the new implementation in `setStyle(style)` (destroys the current one; if it has no `destroy`, returns false and the app reloads the page). `<html data-avatar=…>` reflects the style (the CSS turns off infinite background animations in saver mode).

Common API: `setMood(m)`, `setActivity(a)` (idle, listening, thinking, working, speaking, sleeping), `play(gesture)`, `setMonitor(on)` (looks towards the terminal), `setMouthLevel(0..1)`, `setMouthShape({open,wide,round,teeth}|null)`, `setInputLevel(0..1)`, `setCompact(on)`, `onPoke()`, `onpoke` (callback), `destroy()`.

`full` = `PhotoAvatar` if there's WebGL, otherwise the vector one (`avatar-svg.js`).

### 22.2 Shared tables (`avatar-svg.js`)
```js
MOODS = {  // smile mouth round open happy brow browAng blush headTilt drop bob speed power accent
  neutral:   {0.12,0,0,0.9, 0,   0,    0,    0.12, 3, 0, 2.2,0.9,1,   [40,190,255]},
  joy:       {0.95,0.16,0,0.88,0.75,0.35,0.05, 0.4, 6,-2, 3.4,1.3,1.15,[255,210,60]},
  love:      {0.6,0.04,0,0.74,0.45,0.2, 0.25, 1,   9, 0, 2.8,1,  1.05,[255,80,170]},
  sad:       {-0.6,0,0,0.72, 0,   0.2,  0.9,  0.08,-5, 6, 1.2,0.6,0.7, [80,130,255]},
  tired:     {0,0,0,0.42,   0,  -0.15, 0.3,  0.08,-7, 8, 1.2,0.5,0.55,[90,170,170]},
  angry:     {-0.45,0.05,0,0.78,0,  -0.4, -1,   0.08, 0,-2, 1.6,1.2,1.3, [255,36,72]},
  surprised: {0,0.55,1,1.15, 0,   1,    0.1,  0.2,  0,-5, 2.4,1,  1.25,[200,250,255]},
}
ACTIVITY = { idle:{}, speaking:{},
  listening:{open:1.02, brow:0.22, headTilt:7, power:1.1},
  thinking:{open:0.8, brow:0.12, browAng:0.15, headTilt:-5},
  working:{open:0.92, headTilt:3, power:1.1},
  sleeping:{open:0, happy:0, smile:0.1, mouth:0, round:0, brow:-0.1, browAng:0, headTilt:-10, drop:9, bob:0.8, speed:0.35, power:0.18, blush:0.04} }
IDLE_GESTURES = { neutral:[nod,wink,hairflip,present], joy:[jump,spin,dance], love:[shy,kiss,wink], sad:[sigh], tired:[sigh], angry:[sword,shake], surprised:[] }
NO_GESTURE = {dx:0,dy:0,rot:0,headDx:0,headDy:0,headRot:0,happy:0,blush:0,open:1,smile:null,gazeX:null,gazeY:null,mouthAdd:0,wink:0,kiss:0,haloSpin:0,haloBoost:0,scan:0,eyeFlare:0,w:0}
```
Helper functions: `env(p, a=0.14, b=0.2)` = ramp in over `[0,a]` and out over `[1−b,1]` (smoothstep); `smooth(x)` = smoothstep in [0,1]; `TAU = 2π`.

Gestures (duration in s; `f(p)` with `p ∈ [0,1]` returns NO_GESTURE fields; `start(a)` triggers effects; "a los N ms" = after N ms):
```js
jump 1.0: crouch=sin(π·clamp(p/0.36)), air=sin(π·clamp((p−0.16)/0.62)) → dy=6·crouch·(1−air)−30·air, haloBoost=air, happy .6, smile .9; start: ping
spin 1.2: haloSpin=720·smooth(p), haloBoost=env(p), headRot=4·sin(pτ); start: burst sparkle 5 + glitch .25
wave 1.8: w=env(p,.15,.2) → headRot=6w·sin(3πp), happy .5w, smile .85; start: ping, ping a los 500 ms
nod 0.95: w=env(p,.1,.2) → headDy=6·max(0,sin(2pτ))·w, headRot=1.5·sin(2pτ)·w
shake 1.0: w=env(p,.1,.2) → headDx=6·sin(3pτ)w, headRot=4·sin(3pτ)w, gazeX=−sin(3pτ)w
bow 1.7: w=env(p,.3,.3) → headDy=18w, dy=4w, open=1−.8w, haloBoost=−.5w
dance 3.0: w=env(p,.1,.15), ph=3pτ → dx=12sin(ph)w, rot=4sin(ph)w, dy=−7|cos ph|w, headRot=−6sin(ph)w, happy=w, smile .9, haloSpin=120p, haloBoost=.6w|sin 2ph|; start: burst mote 10
sword 1.8: w=env(p,.2,.2) → scan=smooth((p−.1)/.75), eyeFlare=w, headRot=−2w, haloBoost=.7w; start: burst petal 4
shy 2.5: w=env(p,.2,.25) → headRot=−8w, headDx=−4w, blush=w, happy=.5w, gazeX −.8, gazeY .6; start: burst heart 2
celebrate 2.1: w=env(p,.05,.12), q=(2p)%1 → dy=−26·sin(πq)·w, haloSpin=360·smooth(p), haloBoost=w, happy 1, smile 1; start: burst sparkle 14 + ping
shiver 1.4: w=env(p,.1,.2) → dx=sin(90p)·2.4w, headDx=sin(113p)·1.4w, open=1+.12w; start: glitch 1.2
wink 1.2: w=env(p,.15,.3) → wink=w, smile .85, headRot=5w, blush=.4w
kiss 2.0: w=env(p,.2,.25) → kiss=w, headRot=5w, blush=.8w, open=1−.6w; start: burst heart 7 a los 800 ms
hairflip 1.6: w=env(p,.2,.3) → headRot=−9w, headDx=−3w, smile .75, open=1−.3w
present 2.2: w=env(p,.2,.25) → smile .65, headRot=4w, headDx=3w, gazeX=.9w, haloBoost=.5w; start: ping
sigh 2.0: inhale=smooth(p/.35), exhale=smooth((p−.35)/.4), back=1−smooth((p−.75)/.25) →
          dy=(−3·inhale+6·exhale)·back, headDy=(−2·inhale+7·exhale)·back, open=1−.6·exhale·back,
          mouthAdd=.12·exhale·back, haloBoost=−.6·exhale·back; start: burst dust 6 a los 700 ms
```
`Particles` (canvas `#particles` over the stage): types `sparkle, heart, petal, sad, mote, dust`, `spawn(type, box, n, color)`, `step(dt)`.

### 22.3 Photographic avatar (`PhotoAvatar`, WebGL)
A single full-screen quad; **all** the animation is the warping of a photo in the fragment shader. The photo is a frontal portrait of the character (in the original, 417×626 upscaled ×4 with super-resolution; the shader works in pixels of the original image, so changing the resolution doesn't require measuring again). If you change the photo, you have to **measure by hand** the `FACE` points (e.g. with an ImageMagick grid over enlarged crops) and adjust the shader's literal constants (eyebrows, blush, visor, scan, vignette, neck cut).

```js
const IMG = { src: "/img/avatar.jpg", w: 417, h: 626 };
const FACE = {
  eyeL: [180, 261, 129, 250], eyeLh: [14, 10.5],   // lagrimal x,y · rabillo x,y | alto párpado sup., inf.
  eyeR: [232, 261, 286, 251], eyeRh: [13.5, 10.5],
  mouth: [171, 243, 350.5],                       // comisura izq. x, der. x, línea de labios y
  pivot: [207, 420],                              // giro de cabeza (cuello)
  coreHead: [207.5, 169, 26], coreNeck: [208.7, 468, 20], coreChest: [207, 556, 22],  // núcleos de luz x,y,radio
};
const MOOD_FIX = { neutral:{accent:[70,190,255]}, surprised:{accent:[190,240,255]}, joy:{accent:[255,185,60]}, angry:{accent:[255,30,50]} };
```

(`eyeL/eyeR`: tear duct x,y · outer corner x,y; `eyeLh/eyeRh`: upper and lower lid height; `mouth`: left corner x, right corner x, lip line y; `pivot`: head turn, at the neck; `core*`: light cores x, y, radius.)

Context: `getContext("webgl2"|"webgl", {premultipliedAlpha:true, alpha:true, antialias:false, powerPreference:"low-power"})`. RGB texture with mipmaps in WebGL2 (`LINEAR_MIPMAP_LINEAR`), `CLAMP_TO_EDGE`. Max. DPR 2.

Vertex shader: `attribute vec2 aPos; void main(){ gl_Position = vec4(aPos,0.,1.); }` with a TRIANGLE_STRIP `[-1,-1, 1,-1, -1,1, 1,1]`.

Full fragment shader:

```glsl
precision highp float;
uniform sampler2D uTex;
uniform vec2 uImg, uTexel, uRes;
uniform vec3 uView;                 // centro (px imagen) y escala (px pantalla por px imagen)
uniform vec3 uHead;                 // dx, dy, ángulo
uniform vec2 uBlink, uGaze, uBrow;  // cierre izq/der · mirada · cejas (alto, ángulo)
uniform float uRound, uWide, uTeeth;
uniform float uOpen, uSmile, uKiss, uBlush, uGlow, uPower, uVisor, uScan, uGlitch, uTime, uDim;
uniform vec3 uAccent;
uniform vec4 uEyeL, uEyeR;
uniform vec2 uEyeLh, uEyeRh;
uniform vec3 uMouth;
uniform vec2 uPivot;
uniform vec3 uCoreA, uCoreB, uCoreC;

float hash(float n) { return fract(sin(n) * 43758.5453); }
float gauss(vec2 d, vec2 r) { vec2 q = d / r; return exp(-dot(q, q)); }

vec3 eyeShape(float x, vec4 c, vec2 h) {
  float cx = 0.5 * (c.x + c.z), hw = abs(c.x - c.z) * 0.5;
  float t = (x - cx) / hw;
  float k = clamp((x - c.z) / (c.x - c.z), 0.0, 1.0);
  float yc = mix(c.w, c.y, k);
  float f = max(0.0, 1.0 - t * t);
  return vec3(yc - h.x * f, yc + h.y * f, t);
}

vec2 eyeWarp(vec2 p, vec4 c, vec2 h, float b) {
  vec3 s = eyeShape(p.x, c, h);
  if (abs(s.z) > 1.08) return p;
  float edge = smoothstep(1.08, 0.8, abs(s.z));
  float top = s.x, bot = s.y;
  float band = 9.0, y0 = top - band;
  float lid = mix(top, bot + 3.5, b);
  if (b > 0.002 && p.y > y0 && p.y < lid) {
    float srcY = y0 + (p.y - y0) * band / max(lid - y0, band);
    return vec2(p.x, mix(p.y, srcY, edge));
  }
  if (p.y >= lid && p.y < bot) {
    float m = smoothstep(0.0, 3.0, p.y - top) * smoothstep(0.0, 3.0, bot - p.y) * edge;
    return p - vec2(uGaze.x * 2.6, uGaze.y * 1.2) * m;
  }
  return p;
}

void main() {
  vec2 frag = vec2(gl_FragCoord.x, uRes.y - gl_FragCoord.y);
  vec2 q = uView.xy + (frag - 0.5 * uRes) / uView.z;

  if (uGlitch > 0.0) {
    float sl = floor(q.y / 7.0);
    float h = hash(sl * 13.1 + floor(uTime * 24.0));
    if (h > 0.72) q.x += (hash(sl + floor(uTime * 31.0)) - 0.5) * 22.0 * uGlitch;
  }

  float w = smoothstep(450.0, 385.0, q.y);
  vec2 p = q - uHead.xy * w;
  float a = -uHead.z * w;
  vec2 d0 = p - uPivot;
  p = uPivot + vec2(cos(a) * d0.x - sin(a) * d0.y, sin(a) * d0.x + cos(a) * d0.y);

  for (int i = 0; i < 2; i++) {
    vec2 bc = i == 0 ? vec2(153.0, 228.0) : vec2(259.0, 228.0);
    float innerX = i == 0 ? 186.0 : 226.0;
    float g = gauss(p - bc, vec2(42.0, 15.0));
    float inner = clamp(1.0 - abs(p.x - innerX) / 60.0, 0.0, 1.0);
    p.y += (uBrow.x * 5.0 + uBrow.y * 4.0 * inner) * g;
  }

  vec2 cl = vec2(uMouth.x, uMouth.z), cr = vec2(uMouth.y, uMouth.z);
  float gl = gauss(p - cl, vec2(13.0, 10.0)), gr = gauss(p - cr, vec2(13.0, 10.0));
  p.y += uSmile * 3.2 * (gl + gr);
  p.x += (uSmile * 1.6 + uWide * 3.0 - uKiss * 5.0 - uRound * 4.5) * (gl - gr);

  float mcx = 0.5 * (uMouth.x + uMouth.y), mhw = 0.5 * (uMouth.y - uMouth.x);
  float mt = (p.x - mcx) / (mhw * (1.0 - 0.3 * uRound + 0.06 * uWide));
  float lip = uMouth.z + 0.8 * max(0.0, 1.0 - mt * mt);
  float G = uOpen * 15.0 * (1.0 - 0.3 * uWide) * pow(max(0.0, 1.0 - mt * mt), mix(1.0, 0.8, uRound));
  G = max(G, uTeeth * 2.6 * max(0.0, 1.0 - mt * mt * 1.4));
  float U = 0.28 * G, Dn = 0.72 * G;
  float inside = 0.0, tm = 0.0;
  if (G > 0.05) {
    if (p.y < lip - U) { float dd = lip - p.y; p.y += U * exp(-dd * dd / 160.0); }
    else if (p.y > lip + Dn) { float dd = p.y - lip; p.y -= Dn * exp(-dd * dd / 2600.0); }
    else { inside = 1.0; tm = (p.y - (lip - U)) / max(U + Dn, 0.001); }
  }

  p = eyeWarp(p, uEyeL, uEyeLh, uBlink.x);
  p = eyeWarp(p, uEyeR, uEyeRh, uBlink.y);

  vec2 uv = p / uImg;
  vec3 c = texture2D(uTex, uv).rgb * 1.6
         - 0.15 * (texture2D(uTex, uv + vec2(uTexel.x, 0.0)).rgb + texture2D(uTex, uv - vec2(uTexel.x, 0.0)).rgb
                 + texture2D(uTex, uv + vec2(0.0, uTexel.y)).rgb + texture2D(uTex, uv - vec2(0.0, uTexel.y)).rgb);
  if (uGlitch > 0.0) {
    c.r = mix(c.r, texture2D(uTex, uv + vec2(uTexel.x * 5.0 * uGlitch, 0.0)).r, 0.8);
    c.b = mix(c.b, texture2D(uTex, uv - vec2(uTexel.x * 5.0 * uGlitch, 0.0)).b, 0.8);
  }

  if (inside > 0.0) {
    vec3 mouthCol = vec3(0.07, 0.015, 0.025) + vec3(0.12, 0.03, 0.04) * (1.0 - abs(mt));
    mouthCol = mix(mouthCol, vec3(0.42, 0.14, 0.17), smoothstep(0.55, 1.0, tm) * smoothstep(7.0, 13.0, G) * 0.7);
    float tUp = smoothstep(0.26, 0.12, tm) * smoothstep(5.0, 9.0, G);
    float tSib = uTeeth * max(smoothstep(0.5, 0.25, tm), smoothstep(0.62, 0.85, tm));
    float teeth = max(tUp, tSib) * smoothstep(0.78, 0.35, abs(mt));
    vec3 teethCol = vec3(0.80, 0.76, 0.74) * (0.7 + 0.3 * smoothstep(0.0, 0.2, tm)) * (1.0 - 0.35 * abs(mt));
    mouthCol = mix(mouthCol, teethCol, teeth * 0.9);
    float e = min(tm, 1.0 - tm) * (U + Dn);
    c = mix(c, mouthCol, smoothstep(0.0, 1.8, e));
  }

  float lum = dot(c, vec3(0.3, 0.59, 0.11));
  vec3 sL = eyeShape(p.x, uEyeL, uEyeLh), sR = eyeShape(p.x, uEyeR, uEyeRh);
  float eyeMask = max(step(abs(sL.z), 1.0) * step(sL.x, p.y) * step(p.y, sL.y),
                      step(abs(sR.z), 1.0) * step(sR.x, p.y) * step(p.y, sR.y));
  float coreMask = max(max(gauss(p - uCoreA.xy, vec2(uCoreA.z * 1.3)), gauss(p - uCoreB.xy, vec2(uCoreB.z * 1.3))),
                       gauss(p - uCoreC.xy, vec2(uCoreC.z * 1.3)));
  float blueEye = clamp((c.b - max(c.r, c.g)) * 8.0 - 0.1, 0.0, 1.0) * (1.0 - smoothstep(0.55, 0.8, lum));
  float blueCore = clamp((c.b - c.r) * 2.5, 0.0, 1.0);
  float tintM = max(eyeMask * blueEye, smoothstep(0.15, 0.5, coreMask) * blueCore);
  vec3 tinted = uAccent * (lum * 1.7 + 0.05);
  tinted = mix(tinted, vec3(1.0), smoothstep(0.78, 0.98, lum));
  c = mix(c, tinted, tintM);

  float glow = gauss(p - uCoreA.xy, vec2(uCoreA.z)) + gauss(p - uCoreB.xy, vec2(uCoreB.z)) + 0.8 * gauss(p - uCoreC.xy, vec2(uCoreC.z));
  c += uAccent * glow * uGlow * 0.55;

  float bl = gauss(p - vec2(163.0, 296.0), vec2(24.0, 14.0)) + gauss(p - vec2(252.0, 296.0), vec2(24.0, 14.0));
  c = mix(c, c * vec3(1.06, 0.86, 0.9) + vec3(0.06, 0.0, 0.02), clamp(uBlush * bl * 0.6, 0.0, 1.0));

  if (uVisor > 0.01) {
    float vt = 230.0 + pow((q.x - 207.0) / 100.0, 2.0) * 14.0;
    float vy = q.y - vt;
    if (q.x > 112.0 && q.x < 302.0 && vy > 0.0 && vy < 44.0) {
      float row = floor(vy / 4.0);
      float dir = mod(row, 2.0) < 1.0 ? 1.0 : -1.0;
      float cell = floor((q.x + uTime * 55.0 * dir) / 7.0);
      float bar = step(0.45, hash(row * 7.3 + cell)) * step(fract(vy / 4.0), 0.42);
      float edgeV = smoothstep(0.0, 1.5, vy) * smoothstep(44.0, 42.0, vy) * smoothstep(112.0, 124.0, q.x) * smoothstep(302.0, 290.0, q.x);
      c = mix(c, c * 0.8 + uAccent * 0.16, uVisor * edgeV);
      c += uAccent * bar * 0.4 * uVisor * edgeV;
      c += uAccent * (exp(-vy * vy / 1.5) + 0.6 * exp(-(44.0 - vy) * (44.0 - vy) / 1.5)) * uVisor;
    }
  }

  if (uScan > 0.0 && uScan < 1.0) {
    float ys = 120.0 + uScan * 300.0;
    float dy = q.y - ys;
    float m = smoothstep(105.0, 125.0, q.x) * smoothstep(310.0, 290.0, q.x);
    c += uAccent * m * (exp(-dy * dy / 6.0) * 0.9 + (dy < 0.0 ? exp(dy / 26.0) * 0.14 : 0.0));
  }

  vec2 rc = (q - vec2(207.0, 330.0)) / vec2(230.0, 360.0);
  c *= mix(1.0, 0.22, smoothstep(0.62, 1.12, length(rc)));
  c *= mix(1.0, 0.72, uDim) * (0.82 + 0.18 * uPower);
  float ax = smoothstep(0.0, 46.0, q.x) * smoothstep(uImg.x, uImg.x - 46.0, q.x);
  float ay = smoothstep(0.0, 24.0, q.y) * smoothstep(uImg.y, uImg.y - 120.0, q.y);
  float alpha = ax * ay;
  gl_FragColor = vec4(clamp(c, 0.0, 1.0) * alpha, alpha);
}
```

Per-frame logic (`update(dt)`, `dt ≤ 0.05 s`, nothing if `document.hidden`):
- **Target** `T = {...MOODS[mood], ...MOOD_FIX[mood], ...ACTIVITY[activity]}` with overrides: sleepiness after 120 s idle (`open .5, brow −.15, drop 5, headTilt −4, speed .6, power .6`); temporary surprise (2.4 s after `setMood("surprised")` or on waking it); taps (`smile .95`; blush .9; 6 taps < 0.9 s apart = annoyed for 2.2 s: `browAng −.8, smile −.3`, anger accent). Spontaneous gesture from `IDLE_GESTURES[mood]` with probability `1/(60·45)` per frame when idle.
- Smoothing: parameters with `k = 1 − e^(−5dt)`; accent `1 − e^(−4dt)`.
- **Gaze**: pointer (if it moved < 2.5 s ago) → `(x, 0.7y)`; `thinking` → `(−0.6+0.15 sin(0.7t), −0.7)`; `working` or monitor → `(0.65+0.2 sin(2.1t), 0.3)`; otherwise, every 1.5–4.5 s: 55 % to the center, else random `x∈[−.7,.7], y∈[−.4,.3]`. Tracking `1 − e^(−9dt)`.
- **Blinking**: lasts 0.17 s; next one after 2.2–5.5 s (15 % of the time ×0.15 = double blink); not in `sleeping`. `openEye = clamp(open·g.open·(1 − 0.22·max(happy, g.happy)), 0, 1.2)`; `base = clamp((0.94 − openEye)/0.94)`; `close = 1 − (1 − base)·blinkMul`; `closeL = close + wink·(1 − close)`.
- **Head**: `bob = sin(1.1·t·speed)·bob`; tap spring `vel += (−amt·60 − vel·9)dt` (each tap adds 7 to vel); `rotDeg = headTilt·0.35 + 0.8 sin(0.7·t·speed) + 1.5·gz.x + 0.6·g.headRot + 0.5·g.rot + 1.2·amt`; `hx = 1.6·gz.x + 0.8·g.headDx + 0.4·g.dx`; `hy = 0.5·drop + 0.5·bob + 0.8·g.headDy + 0.3·g.dy − 1.2·amt + 1.2·gz.y`.
- **Mouth**: `speech = shape ? shape.open·0.92 : clamp(1.1·mouthLevel)·0.9`; `mouthOpen → clamp(mouth + speech + g.mouthAdd)` with `1 − e^(−22dt)`; `wide/round/teeth` with `1 − e^(−18dt)`. `smile = g.smile != null ? lerp(p.smile, g.smile, g.w) : p.smile`.
- **Lights**: ping 1.1 s; `power = clamp(p.power·(1 + 0.4·haloBoost), 0.1, 1.6)`; `glow = clamp((0.25 + 0.25·pulse + 0.8·voice + 0.8·ping + 0.6·eyeFlare)·power, 0, 1.6)` with `pulse = 0.5+0.5 sin(2.2·t·speed)` and `voice = listening ? 0.6·inputLevel : mouthLevel`. The visor rises in `working` (`1 − e^(−6dt)`). A 0.14 s glitch when the mood changes.
- **View**: `full = {x: w/2, y: 0.47h, s: min(W/(0.98w), H/(0.9h))}`; `close = {x: 207, y: 262, s: max(H/120, W/w)}` (close-up of the eyes when the stage is compact); interpolated by `compact` (`1 − e^(−6dt)`).
- Particles: random "mote"s (`dt·(working ? 2.5 : 0.6)·power`); "Zzz" drawn on the particles canvas when sleeping.
- Interaction: `pointermove/pointerdown` on `window` feeds the gaze; tapping the canvas = `onPoke()` (if asleep, surprise); "petting" (> 220 px of finger travel) = happy + blush + hearts.
- `destroy()`: `dead=true`, cancel rAF, disconnect the ResizeObserver, remove window listeners, `WEBGL_lose_context.loseContext()`, remove the canvas.
- Respects `prefers-reduced-motion` (no glitch or spontaneous gestures).

### 22.4 Saver avatar (`LiteAvatar`, canvas 2D)
- Styles: `eyes-wave` (eyes + wave below), `eyes`, `wave`, `core`.
- **Adaptive pace**: `busy()` is true if the activity is speaking/listening/thinking/working, there's mouth or microphone > 0, a gesture, a blink, a recent ring (< 1.2 s), a tap bounce, the gaze in transit, or any parameter/accent still far from its target. With `busy()`: rAF limited to one frame every `FAST_MS = 33` ms (on 60/120 Hz screens frames are skipped); otherwise `setTimeout(IDLE_MS = 160)` (~6 frames/s), and 1 s with the tab hidden. `dt` max. 0.2 s.
- `LITE_FIX = { love: { happy: 0.85, browAng: 0 } }` (affection = happy eyes, no sad lid).
- Smoothed parameters `open, happy, browAng, blush, power, speed` (`1 − e^(−6dt)`); mouth `1 − e^(−18dt)`; input `1 − e^(−12dt)`; gaze `1 − e^(−10dt)` (thinking `(−.6,−.6)`, working/monitor `(.7,.25)`, otherwise random every 2–5 s); a 0.16 s blink every 2.5–6 s (15 %: 0.25 s); tap spring `vel += (−amt·90 − vel·10)dt`.
- Unit `u = min(W/9, H/5.2, 64)`; center shifted by gestures (`headDx·0.12u + dx·0.1u`, `headDy·0.08u + dy·0.1u − amt·0.15u`), rotation `headRot·0.6°`.
- **Eyes**: ellipses `1.2u` wide × `1.42u·open` high (min. 0.12u), ±1.45u apart, shifted by the gaze (`0.55u`, `0.35u`); the wink is on the right one. They are drawn on a **separate canvas**; "happy" is cut with `destination-out` (an ellipse that erases from below leaving a ^ arc), anger/sadness with a slanted polygon (`depth = 0.42·eh·|browAng|`; anger lowers inwards, sadness outwards). Then they are copied to the visible canvas with `shadowBlur = 0.5u·glow` and `globalAlpha = glow` (if the glow were applied before the cut, dark spots would remain). Pink blush if `blush > 0.45`.
- **Wave**: 72 points, envelope `sin(πf)^1.5`, sum of 3 sines (`sin(9f+7.5t)·.55 + sin(17f−11t)·.3 + sin(4.5f+3.2t)·.35`) × amplitude × level (`max(voice, 0.7·microphone)`); two strokes (a wide halo and a thin line); when thinking/working, a radial light that comes and goes.
- **Core**: radial gradient (r = 1.5u, breathes and grows with the voice); a ring that follows your voice when listening; an arc that spins when thinking/working.
- A 1.1 s **ring** when the mood changes, on a tap or on a gesture; "Zzz" when sleeping.
- The gestures are reused from `GESTURES` (`headDx/headDy/headRot/dx/dy/happy/smile/wink/gazeX/gazeY/open/blush` are used); their `start()` run in try/catch (some effects only exist in the full avatar).

---

## 23. Terminal (`monitor.js`)

- A continuous log per turn (`.tsec`), including the history on load. Each `tool` creates/updates a line (emoji, label, state); `tool_detail` adds the view by `kind` (terminal with a `$` prompt, monospaced output with horizontal scroll and exit code; search with results as links; web with title, URL and screenshot `/api/shot/...`; file with path and content; image; generic).
- ```` ```monitor ```` blocks in the reply are rendered as markdown in the terminal (not read aloud).
- `onActivity`: in conversation mode, or when the assistant "shows" something, it opens by itself (once per turn); otherwise, a counter on the tab (`#termBadge`) and an LED. With the avatar full screen, a `#stageTerm` chip.
- `reset()` on every conversation change.
- A button to expand it full screen (`.term.is-expanded`, fixed, respects safe areas).

---

## 24. Menu, conversations and System panel (UI)

- **Menu sheet** (`.sheet`): on a phone it starts at half height, calculated to begin right below the stage (`--sheet-half`, between 42 % and 70 % of the screen); if the stage was compact, it's enlarged on opening and returns on closing. A header with a handle (tapping toggles half/full) and ✕. Dragging the header: up enlarges, down closes (by speed or if < 75 % of the half height is left); the drag is followed on `window` (otherwise it's lost with a fast mouse) and the click after it is ignored. `user-select: none` on the header. Tapping a mood/gesture/style with the full sheet lowers it to half. Background barely dimmed. Desktop (≥ 900 px): a right side panel, without dimming.
- **Conversations drawer**: search, tabs "In HMI" / "Telegram and others", rows with title, channel, relative date, badges (current / active on Telegram), preview, a ⋯ menu with Rename (own) or View / Resume here (external) and Delete (4 s confirmation; if it's a channel's active one, it warns that the channel starts from scratch). At the end of each tab, with no active search: "Delete the N that aren't in use" (confirmation with a second tap within 4 s; sends `delete_inactive`). Preview of external chats, read only, with a "Resume here / Delete / Back" bar.
- **Languages** (`public/js/i18n.js`, `hmi/i18n.py`): the Spanish in the code is the key. In JS, ``T("texto")`` or ``T`hace ${n} min` `` (key `hace {0} min`) with `public/js/lang/<language>.js`; in Python, `T("texto {0}", x)` with `hmi/lang/<language>.json`; in the scripts, `L "castellano" "english"` (`deploy/lib.sh`). The server puts the account's language in `<html lang>`, and when it changes the app reloads. Whatever is missing is shown in Spanish. Don't mark with `T` internal states or anything that is compared or stored. **When adding a text you have to add its translation**: `tests/test_i18n.py` fails if it isn't there. The guides have their English version in `docs/en/`, with the same file name; `hmi/help.py` picks the one in the account's language.
- **System panel** (`public/js/system.js`, `SystemView` class): five parts (overall status, models, versions, scheduled tasks and maintenance) built from the `system` (every 15 s while open), `versions`, `speedtest` and `system_config` messages. Each part is only replaced if it changed, so as not to close what's unfolded or lose the focus. Confirmations go on the same row. What the role can't do isn't shown (`can`).

---

## 25. Certificates (`scripts/make-certs.sh name SANs`)

```bash
# CA (una vez), EC P-256, 10 años, restringida por nameConstraints:
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 3650 \
  -keyout certs/ca.key -out certs/ca.crt -subj "/O=<Proyecto>/CN=<Proyecto> CA" \
  -addext "basicConstraints=critical,CA:TRUE,pathlen:0" -addext "keyUsage=critical,keyCertSign,cRLSign" \
  -addext "nameConstraints=critical,permitted;DNS:lan,permitted;DNS:local,permitted;DNS:localhost,permitted;IP:192.168.0.0/255.255.0.0,permitted;IP:10.0.0.0/255.0.0.0,permitted;IP:127.0.0.0/255.0.0.0"
# Servidor: EC P-256, 800 días (iOS exige ≤ 825), SAN + serverAuth:
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout certs/$N.key -out certs/$N.csr -subj "/O=<Proyecto>/CN=$N"
openssl x509 -req -in certs/$N.csr -CA certs/ca.crt -CAkey certs/ca.key -CAcreateserial -days 800 -out certs/$N.crt \
  -extfile <(printf "subjectAltName=%s\nbasicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n" "$SAN")
```
The first command creates the CA (once, EC P-256, 10 years, restricted by nameConstraints); the others, the server's certificate (EC P-256, 800 days because iOS requires ≤ 825, SAN + serverAuth). `certs/` in 0700, keys in 0600. On iPhone, besides installing the profile, full trust has to be turned on (Settings → General → About → Certificate Trust Settings); without it the microphone and WSS fail.

Alternative with nginx in front: HMI with `HMI_TLS=0 HMI_HOST=127.0.0.1 HMI_TRUSTED_PROXIES=127.0.0.1`; nginx with `proxy_http_version 1.1`, `Upgrade`/`Connection` (map of `$http_upgrade`), `X-Forwarded-For $remote_addr` (**replace**, don't append), `X-Forwarded-Proto $scheme`, `proxy_buffering off`, 1 h timeouts, `client_max_body_size 16m`; a default server with `ssl_reject_handshake on` for unknown names.

---

## 26. Deployment (container stack)

`deploy/compose.yaml`, a single image (`deploy/Dockerfile`: Python 3.13 slim + Hermes Agent with its official installer, pinned by commit + HMI) for four services, plus the proxy and Postgres:

| Service | Command (`deploy/entry.sh`) | Networks | Notes |
|---|---|---|---|
| `guard` | `python -m hmi.docker_guard` | none | root, the only one with `/var/run/docker.sock`; `HMI_HOME` read only to resolve links |
| `hermes` | `hermes gateway run` | internal + outgoing | `HERMES_HOME=$HMI_HOME/hermes`; API on `:8642` for the app |
| `hmi` | `python server.py` | internal + outgoing + sandbox | publishes `:8443`; rejects requests from the sandbox network |
| `equipo` | `python -m hmi.equipo_gateway` | none | socket in the `hmi-run` volume (`/run/hmi`), seen by the work containers |
| `proxy` | squid | sandbox + outgoing | the work containers' only way out (`MODEL_HOSTS` allowed) |
| `postgres` | postgres:17-alpine | sandbox | key in `sandbox/pg-admin-password` (Compose secret), label `hmi.exec=1` |

- **Same path inside and outside**: `HMI_HOME` is mounted at the same path in every service and `HOME=$HMI_HOME`. The folders Hermes passes to Docker for the work containers are paths that exist on the machine.
- **`HMI_STACK=1`**: OpenCode and `equipo` come in the work image (they aren't mounted from the machine) and the team's socket goes in the `hmi-run` volume (`settings.run_volume`): a unix socket on a shared macOS folder doesn't work; on a Docker volume, it does.
- **Hermes in the image**: installed in stages (`prerequisites venv python-deps products complete`, without `repository`: the history isn't downloaded) with the same user that runs it (`ARG HMI_UID/HMI_GID`: it writes locks in its state). Its dependency environment is in `/opt/hermes/seed/installs` and `entry.sh` links it into `$HERMES_HOME/installs`.
- **Restarting Hermes**: `HMI_HERMES_RESTART=docker restart hmi-hermes` (the guard allows it for services with `hmi.stack=1`).
- **At startup**, the app isolates every subagent (`team_actions.isolate_profile`), including imported ones.
- **Previews when getting in by IP** (`HMI_PREVIEW_PORTS`, `8450-8469` by default, published with the same number inside and outside): without `HMI_PREVIEW_DOMAIN`, each open preview takes a port (`preview.Leases`, 12 h; if none are free the oldest is reused). A port is an origin of its own for the browser. "Open" gives `https://<host>:<port>/?hmi_pv=<session>`: the first request moves the session to an `hmi_pv_<port>` cookie (HttpOnly, Secure, SameSite=Strict) and redirects without the parameter. Cookies aren't separated by port, so the proxy only passes the app its own: it stores them with the `pv<port>_` prefix (renames the `Set-Cookie`s, without `Domain`) and HMI's never reaches it. HMI, in turn, rejects POST and WebSocket with another `Origin` (the port counts), so a project's code can't act on it.
- **Project type**: if it isn't chosen, it comes from the goal (`projects.guess_kind`: "Flask", "Django", "FastAPI"). Without `hmi-preview.json`, the preview comes from the files as they are now (`project_import.detect_server`), not from the type it was created with: a static website that got a Flask backend starts the server even if the old `index.html` is still in the root. When the task closes, `projects.update_kind` corrects the type and the "Tipo" section of `AGENTS.md` (if nobody changed it). With an `index.html` in the root, the app has to be in the root or among the dependencies. The preparation installs `requirements.txt` or, if missing, the framework. Flask starts with `flask --app app run --port $PORT`, so it works even if `app.py` doesn't read `PORT`.
- `hmi/stack_init.py` prepares `HMI_HOME` (Hermes: model, API on `0.0.0.0:8642` with a random key, `kanban.auto_decompose: false`, `agent.reasoning_effort: false`, `security.allow_private_urls: false`, `display_name`; skills with `equipo`'s path; the team's OpenCode; CA and certificate; the Owner's account). It can be run again: it doesn't overwrite keys, certificates or accounts.
- `./instalar` (language → system → Docker → images → `hmi.installer` → `compose up` → firewall on Linux → doctor) and `./hmictl` (estado, arrancar, parar, reiniciar, logs, doctor, versiones, actualizar, volver, limpiar). `hmi/doctor.py`: folder and disk, Hermes, each model server, the guard (and that it rejects a privileged container), the work image, isolation tested from a work container against the sandbox network's gateway (22, 80, 443, 8443, 8642), the way out through the proxy, and the certificate's expiry.
- `hmi/importer.py`: brings projects, subagents (SOUL, memory, role) and data from a previous installation; it only copies, never overwrites, and doesn't bring the main agent's memory or keys.

To develop without containers: `python server.py` with a venv (`HMI_STACK=0`, the default).

---

## 27. Tests

- `pytest` + `pytest-asyncio`; `conftest.py` sets `HMI_DATA` to a temporary directory and `HMI_VISION_URL=http://vision.invalid/v1` **before** importing `hmi`.
- Hermes simulated with `httpx.MockTransport` or `monkeypatch.setattr(runtime.hermes, "method", fake)`.
- Minimum coverage worth having: TagParser (split tags, spaces), SentenceSplitter (short first sentence, code blocks), speakable, decide() (echo, stop words, noise), is_noise_transcript, auth (scrypt, sliding expiry, limiter), parse_frame (binary), parse_image (magic bytes, cap), photo_message/split_photo round trip, that Hermes **only receives text**, history with photos, rotation of a deleted session (409 `session_deleted`), delete_inactive (never the current one nor each channel's active one, never cron), redact in the panel and the monitor, job_action with invalid ids, turn_stats (no tps with tools or < 20 tokens).
- Visual tests: headless Chromium over CDP (`--remote-debugging-port`, `--ignore-certificate-errors`, `--use-fake-ui-for-media-stream`, `--use-fake-device-for-media-stream`), a session cookie created with `SessionStore(...).create("test")`, `Emulation.setDeviceMetricsOverride` 390×844 DPR 2 mobile (iPhone) and desktop; screenshots of each screen and collection of `Runtime.exceptionThrown`.

---

## 28. Design decisions (and why)

1. **Hermes on 127.0.0.1 and HMI as the only door**: the agent has a terminal and files; exposing it is handing out a shell.
2. **HMI doesn't store conversations**: a single source of truth (Hermes), and Telegram and the app see the same.
3. **One turn per person**: Hermes processes a session one turn at a time; several devices are the same person.
4. **Gestures inside the audio** (`\x00n\x00`): the gesture happens when it says it, not when the text arrives (the text arrives long before the voice).
5. **Short first sentence**: the voice starts ~1 s earlier.
6. **Vision in HMI, discarding the image**: privacy (nothing on disk) and speed (Hermes doesn't re-describe every turn). Cost: the assistant can't look at the photo again, only remember the summary; the vision prompt prioritizes what will be useful later.
7. **Binary frames for photos**: no base64 (−33 %), and the phone shows its own copy (`shot`).
8. **Microphone open throughout conversation mode + own VAD**: on iOS opening/closing the microphone per turn breaks the audio. Barge-in with an immediate "duck" and the decision on the server (with the real text) so as not to cut off because of an echo.
9. **Avatar by warping a photo in a shader**: it looks real without 3D models or networks; a single texture and a quad. Saver mode on a 2D canvas with an adaptive pace because WebGL at 60 fps drains the battery.
10. **No frontend build and a strict CSP**: anyone can edit it with a text editor; the CSP makes an HTML injection useless.
11. **Own CA with nameConstraints**: trusted HTTPS on the LAN without exposing anything to the internet, and a stolen CA is no good for other sites.
12. **The server decides destructive operations** (delete current, delete inactive): the client's state may be a few seconds behind.

---

## 29. Notifications (Web Push)

- VAPID keys generated once (kept in `data/`, 0600); `pywebpush` on the server (`hmi/push.py`; it needs internet access to Apple's/Google's push service).
- A service worker (`/sw.js`, allowed by `worker-src 'self'`) with `push` → `showNotification` and `notificationclick` → open/focus the app.
- Subscription from a button (on iOS the permission can only be requested in a user gesture and only with the PWA installed, iOS ≥ 16.4); subscriptions stored per device.
- Triggers: tasks finished, stuck or to review, and meetings ready.

## 30. Team of subagents (summary; details in EQUIPO.md)

The team isn't part of the minimum specification above: it's a layer on top of Hermes's kanban. How it works for users, and installation requirements: [EQUIPO.md](EQUIPO.md).

- **Direct OpenCode** (`crew`, `worker`): the recommended engine; HMI picks up the tasks, runs OpenCode and verifies (EQUIPO.md, section 19).
- **Tasks** (`team_actions.assign_task`): the request carries the rules (`opencode_rule`; `analysis_rule` first in analysis tasks, `is_analysis`). `ensure_rules` adds them to old tasks when requeuing. `release_triage` takes a task out of `triage` with `kanban_db.specify_triage_task` (through Hermes's Python, without changing title or body).
- **OpenCode** (`opencode_bridge`): `program()` and `review()` run `opencode run` in a new container per call (`sandbox.run`), resuming the session stored per task (`{task}` and `{task}:review`).
- **Working memory** (`context_limits`): per model. Subagents → `model.context_length` in their `config.yaml` (Hermes compacts at 75 % under 512K). OpenCode → `data/opencode-team.json` (a copy with `limit.context`/`limit.output`), mounted in the container instead of the user's. Dated history in `data/context-limits.json`.
- **Statistics** (`context_stats`): per kanban run (`task_runs`): result, minutes, the last `prompt_tokens` of the subagent's Hermes session, OpenCode's largest request in that folder during the run, and the memory value in force (`value_at`). Grouped by value.
- **Powers** (`powers`): skills → `skills.disabled`; tools → `platform_toolsets.cli`. Cost of tools: the JSON from `tools.schemas.get_tool_definitions` (Hermes's Python, `hermes_py.run`) tokenized with the server's `/tokenize`; each one's saving = total − total without it. `default_off` turns off private and conflicting ones on every addition.
- **WebSocket**: `team_powers {agent}` / `team_power_set {agent, kind: skill|tool, item, on}` → `team_powers {agent, powers, message?|error?}`; `team_context` / `team_context_set {kind: agents|opencode, model, value|null}` → `team_context {agents, opencode, min, step, compact_ratio, stats, message?|error?}`.
