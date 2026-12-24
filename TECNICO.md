# Especificación técnica: HMI con avatar y voz para Hermes Agent

Documento para **reconstruir el proyecto desde cero** sin tener el código. Está escrito para un desarrollador o un agente de IA: incluye arquitectura, contratos de red, algoritmos, constantes exactas, prompts, el shader completo del avatar y las decisiones de diseño con su motivo.

Convenciones del documento:
- `{ASISTENTE}`: nombre del personaje (en la UI, logs y prompts). `{USUARIO}`: nombre de la persona dueña.
- Hosts e IPs son ejemplos: `miservidor.lan` (corre HMI + Hermes), `192.168.1.20` (LLM + STT), `192.168.1.30` (visión).
- Idioma del código, logs, prompts y comentarios: **español rioplatense con voseo** ("hablá", "probá", "Esperá"). La interfaz se traduce (§24, *Idiomas*). Mensajes de commit en inglés.
- Restricción dura del frontend: **CSP sin `unsafe-inline`**. Nada de `<script>` ni `style=""` ni `onclick=""` inline; tampoco atributos `style` en SVG generados. Colores dinámicos por variables CSS o clases.

---

## 0. Resumen en una pantalla

- **Backend**: Python 3.11+, FastAPI + Uvicorn, ~2.300 líneas en 13 módulos. Sin base de datos: 3 JSON en `data/`.
- **Frontend**: HTML + CSS + JS con módulos ES, **sin build ni dependencias**. ~6.000 líneas en 10 módulos.
- **Cerebro**: Hermes Agent (API compatible OpenAI en `127.0.0.1:8642`, con sesiones, herramientas, memoria, cron y Telegram). La HMI es un canal más; no guarda conversaciones.
- **Voz**: Piper TTS en proceso (CPU, ONNX). STT: Whisper remoto (API OpenAI) con Whisper local "base" de respaldo.
- **Visión**: la HMI describe la foto con un modelo VL (API OpenAI) y **descarta la imagen**; a Hermes solo le llega texto.
- **Transporte**: un WebSocket por dispositivo (`/ws`), JSON en frames de texto; fotos en frames binarios.
- **Modelo de concurrencia**: un solo turno global (`hub.turn`); todos los dispositivos ven el mismo chat en vivo; el audio va solo al dispositivo que originó el turno.

---

## 1. Árbol del proyecto

```
server.py                     CLI: serve | set-password
requirements.txt              fastapi, uvicorn[standard], httpx, pyyaml, piper-tts, openai-whisper
requirements-dev.txt          pytest, pytest-asyncio, pyflakes (websockets para los scripts de prueba por CDP)
pytest.ini                    asyncio_mode = strict, testpaths = tests (tests async con @pytest.mark.asyncio)
hmi/__init__.py
hmi/config.py                 Settings (dataclass frozen) desde variables de entorno
hmi/auth.py                   PasswordStore, SessionStore, LoginLimiter
hmi/hermes.py                 cliente Hermes + CHANNEL_PROMPT
hmi/mood.py                   etiquetas de ánimo/gesto + TagParser de streaming
hmi/voice.py                  TTS (Piper), STT (remoto→local), speakable(), SentenceSplitter
hmi/vision.py                 Vision.describe(), photo_message(), split_photo()
hmi/monitor.py                describe() de herramientas, redact(), find_call()
hmi/memory.py                 panel Memoria: lista de MEMORY.md/USER.md + LanceDB, búsqueda
hmi/runtime.py                instancias compartidas, State, Client, Turn, Hub, health()
hmi/conversations.py          sesiones: listar, historial, cambiar, borrar, retomar
hmi/turn.py                   run_turn(), start_turn(), turn_stats(), parse_image()
hmi/speech.py                 handle_audio(), handle_voice(), decide()
hmi/system.py                 panel Sistema: status, jobs, config, speed_test, restart_gateway
hmi/versions.py               versiones de OpenCode y Hermes; actualizar OpenCode y volver atrás
hmi/hermes_check.py           prueba previa de una versión nueva de Hermes
hmi/usage.py                  consumo: libro de tokens (data/usage.db), informes y comparación de modelos
hmi/effort.py                 cuánto piensa cada agente: niveles que acepta cada modelo
hmi/hearing.py                servidor de transcripción: elegirlo, probarlo, guardarlo
hmi/voices.py                 voces de Piper: instaladas, catálogo oficial, muestras, descarga, elección
hmi/app.py                    FastAPI: middleware, rutas HTTP, WebSocket
public/index.html             una sola página; <script type="module" src="/js/main.js">
public/manifest.webmanifest   PWA (display: standalone, theme #05060b)
public/ca.html + css/page.css instrucciones para instalar la CA (page.css: páginas sueltas)
public/css/app.css            ~970 líneas
public/fonts/cinzel-latin.woff2
public/img/avatar.jpg         retrato del personaje (ver §11.3) + íconos PWA
public/js/main.js             app (~2.100 líneas)
public/js/audio.js            VoicePlayer, Recorder, unlockAudio, audioSession
public/js/conversation.js     VoiceLoop (VAD continuo)
public/js/avatar.js           PhotoAvatar (WebGL) + host Avatar con estilos
public/js/avatar-lite.js      LiteAvatar (canvas 2D: ojitos/onda/núcleo)
public/js/avatar-svg.js       avatar vectorial de respaldo + tablas MOODS/ACTIVITY/GESTURES
public/js/camera.js           Camera (getUserMedia + captura)
public/js/monitor.js          pestaña Terminal
public/js/memory.js           panel Memoria (Three.js, carga diferida)
public/vendor/three/          Three.js local (módulos ES + OrbitControls, MIT)
public/js/markdown.js         markdown mínimo y seguro
public/js/gallery.js          ventanas flotantes de imagen/video
scripts/make-certs.sh         CA propia + certificado de servidor
scripts/restart.sh            lint + tests + restart + salud
scripts/build-three.sh        actualiza public/vendor/three/ (baja de npm y verifica la firma)
scripts/asistente-hmi.service unidad systemd de usuario
tests/                        pytest con Hermes simulado (httpx.MockTransport / monkeypatch)
data/                         auth.json, sessions.json, state.json (0600, fuera de git)
certs/                        ca.crt, ca.key, server.crt, server.key (0600, fuera de git)
voices/                       voz Piper .onnx + .onnx.json
```

`.gitignore` desde el primer commit: `data/`, `certs/*.key`, `certs/*.crt` (salvo que se quiera versionar ca.crt), `__pycache__/`, `.venv/`, `voices/`.

---

## 2. Configuración (`hmi/config.py`)

`Settings` es un `@dataclass(frozen=True)`; cada campo se lee de una variable de entorno con default. Instancia global `settings = Settings()`.

| Campo | Env | Default |
|---|---|---|
| host | `HMI_HOST` | `0.0.0.0` |
| port | `HMI_PORT` | `8200` |
| tls | `HMI_TLS` (≠"0") | `True` |
| trusted_proxies | `HMI_TRUSTED_PROXIES` | `""` |
| cert_file / key_file | `HMI_CERT` / `HMI_KEY` | `certs/server.crt` / `certs/server.key` |
| public_dir | — | `ROOT/public` |
| data_dir | `HMI_DATA` | `ROOT/data` |
| hermes_url | `HERMES_URL` | `http://127.0.0.1:8642` |
| hermes_key | `HERMES_API_KEY`, si no `API_SERVER_KEY=` de `$HERMES_HOME/.env` | — |
| context_window | `HMI_CONTEXT_WINDOW` | `120064` |
| vision | `HMI_VISION_URL/_MODEL/_KEY`, si no `auxiliary.vision` de `$HERMES_HOME/config.yaml` | dict `{url, model, key}` |
| stt_url | `HMI_STT_URL` | `http://192.168.1.20:8001/v1/audio/transcriptions` |
| stt_language | `HMI_STT_LANGUAGE` | `es` |
| piper_voice | `HMI_PIPER_VOICE` | `voices/<voz>.onnx` (voz por defecto) |
| voices_dir | `HMI_VOICES` | `ROOT/voices` (voces descargadas) |
| voice_langs | `HMI_VOICE_LANGS` | vacío: todos (o los idiomas del catálogo, separados por coma) |
| screenshots_dir | `HMI_SCREENSHOTS` | `$HERMES_HOME/cache/screenshots` |
| hermes_home | `HMI_HERMES_HOME` | `~/.local/share/hmi/hermes`; en el stack `$HMI_HOME/hermes` (nunca el `~/.hermes` del usuario) |
| embeddings | `HMI_EMBEDDINGS_URL/_MODEL/_KEY`, si no `plugins.lancedb.embedding` de `$HERMES_HOME/config.yaml` (la clave sale de la variable `api_key_env`) | dict `{url, model, key}`; por defecto `http://127.0.0.1:8300/v1` |
| session_days | `HMI_SESSION_DAYS` | `30` |
| max_audio_bytes | — | `8 MiB` |
| max_image_bytes | — | `6 MiB` |
| max_text_chars | `HMI_MAX_TEXT` | `12000` (largo máximo de un mensaje; el textarea usa el mismo `maxlength`) |

Lectura de `$HERMES_HOME/.env`: líneas `K=V`, ignorar `#`, quitar comillas. Valores `${VAR}` en el YAML se resuelven contra `os.environ` y luego contra ese `.env`. Si no hay PyYAML o no existe el archivo, solo variables de entorno (no fallar).

---

## 3. `server.py`

- `python server.py` → `serve`; `python server.py set-password` → pide contraseña (≥ 8 caracteres, dos veces con `getpass`), `passwords.set()`, `sessions.revoke_all()`.
- `serve`:
  - Si `tls`, exige que existan cert y key; `uvicorn.run("hmi.app:app", ssl_certfile, ssl_keyfile, ...)`.
  - Si `tls=False`, **solo** permite `host` en `127.0.0.1`/`::1`/`localhost` (pensado para detrás de nginx); si no, sale con error.
  - `ws_max_size=12 MiB`, `server_header=False`, `proxy_headers=bool(trusted_proxies)`, `forwarded_allow_ips=trusted_proxies or None`.
- Logging: `"%(asctime)s [%(levelname)s] %(name)s: %(message)s"`, `datefmt="%H:%M:%S"`. Filtro en el logger `httpx` que descarta líneas con `/health ` (chequeos periódicos).

---

## 4. Autenticación (`hmi/auth.py`)

- Escritura de JSON privada y atómica: `os.open(tmp, O_WRONLY|O_CREAT|O_TRUNC, 0o600)` → `json.dump` → `os.replace(tmp, path)`. El temporal lleva un nombre al azar (`<archivo>.<hex>.tmp`): dos escrituras a la vez no chocan.
- **UserStore** (`hmi/users.py`, `data/users.json`): `{usuario: {name, role, created, salt, hash, n, r, p, dklen}}`, mismo scrypt. Usuario `^[a-z0-9][a-z0-9._-]{1,30}$`; roles `dueno`, `lider`, `dev`, `observador`; siempre queda al menos un Dueño. Altas y cambios bajo un `RLock` (leer, cambiar y guardar es de a uno), copia `users.json.bak` antes de cada cambio, y si el archivo no se puede leer **no** se lo toma como vacío (se rechaza el cambio: nunca se pisan todas las cuentas). `verify` tarda lo mismo exista o no el usuario.
- **Permisos** (`users.required(kind)` / `allowed(role, kind)`): cada mensaje del WebSocket se revisa contra su rol antes de hacer nada. Conjuntos `VIEW` (observador), `DEV`, `LEAD`; **lo que no está en ninguno es solo del Dueño** (un mensaje nuevo nace restringido).
- **PasswordStore** (`data/auth.json`): la contraseña única de las instalaciones de antes de las cuentas; solo se usa mientras no haya ninguna cuenta. `salt = token_bytes(16)`; `hashlib.scrypt(pw, salt, n=2**15, r=8, p=1, maxmem=64 MiB, dklen=32)`. Guarda `{salt, hash, n, r, p, dklen}` en hex. `verify` recalcula con los parámetros guardados y compara con `hmac.compare_digest`. Se ejecuta en `asyncio.to_thread` (es lento a propósito).
- **SessionStore** (`data/sessions.json`): token = `secrets.token_urlsafe(32)` va en la cookie; en disco la clave es `sha256(token)` → `{created, seen, ua[:200], user}` (`user` vacío = sesión de antes de las cuentas, del primer Dueño). `revoke_user(u)` cierra todas las de una persona (cambio de rol o de contraseña, baja). TTL = `session_days`. Vencimiento deslizante: si `now - seen > 3600`, actualiza `seen` y guarda (no escribe en cada request). `_prune()` al cargar. `revoke`, `revoke_all`.
- **LoginLimiter** (en memoria, por IP): 5 intentos libres; desde el 5.º fallo, bloqueo `min(3600, 60 * 2**(fails-5))` segundos. `success()` limpia.
- Cookie: nombre `hmi_session`, `HttpOnly`, `Secure`, `SameSite=Strict`, `Path=/`, `max_age = session_days*86400`.

---

## 5. Hermes Agent: lo que hay que saber del servidor

Hermes (v0.23.x) expone, con `Authorization: Bearer <API_SERVER_KEY>`:

| Método y ruta | Uso |
|---|---|
| `GET /health` | 200 si está vivo |
| `GET /health/detailed` | `{status, version, gateway_state, platforms:{telegram:{state},...}, readiness:{checks:{disk:{status,used_percent,free_bytes},...}}}` |
| `POST /api/sessions` `{"id","source":"api_server"}` | Crear sesión. 200/201 ok; 409 con `error.code != "session_deleted"` = ya existe; 409 `session_deleted` = **id retirado para siempre** |
| `GET /api/sessions?limit=200` | `{data:[{id,title,source,preview,message_count,started_at,last_active,ended_at,hidden}]}` |
| `GET /api/sessions/{id}` | `{session:{...}}` o el objeto directo |
| `PATCH /api/sessions/{id}` `{"title"}` | Renombrar |
| `DELETE /api/sessions/{id}` | Borrar (transcripción incluida) |
| `GET /api/sessions/{id}/messages` | `{data:[{role, content, tool_calls, tool_call_id, tool_name, timestamp}]}` |
| `POST /v1/chat/completions` (stream) + header `X-Hermes-Session-Id` | Turno |
| `POST /v1/runs/{run_id}/approval` `{"choice": once|session|always|deny}` | Aprobar comando peligroso |
| `POST /v1/runs/{run_id}/stop` | Cortar turno |
| `GET /api/jobs` | `{jobs:[{id,name,schedule:{display},enabled,state,next_run_at,last_run_at,deliver,last_status,last_output}]}` |
| `POST /api/jobs/{id}/run|pause|resume` | Acciones de cron |

Stream SSE de `/v1/chat/completions`:
- Líneas `:` = keepalive (cada ~10 s). Líneas `event: <nombre>` fijan el tipo del próximo `data:`. Línea vacía resetea el evento.
- `event: hermes.tool.progress` → `data: {toolCallId, tool, label, emoji, status: "running"|"completed"}`. **No trae el resultado**: se lee después de `/messages`.
- `event: approval.request` → `data: {run_id, command, description, pattern_key, choices}`.
- `event: error` o `data` con campo `error` → falla del turno *dentro* de un 200.
- Sin evento: chunks OpenAI (`choices[].delta.content`, `delta.reasoning_content`, `usage`). El primer chunk con `id` da el `run_id`.
- `data: [DONE]` termina.

Otros hechos de Hermes que condicionan el diseño:
- Memoria del agente = `$HERMES_HOME/memories/MEMORY.md` + `USER.md` (con límites de caracteres configurables). Borrar sesiones **no** la toca.
- Si el modelo principal no tiene visión y se le mandan imágenes, Hermes las re-describe con el modelo auxiliar en **cada turno** (repite las últimas 3) y las cachea 24 h en `$HERMES_HOME/cache/images/` (retención fija en su código). Por eso la HMI describe y descarta (§10).
- Los cron jobs entregan solo a gateways (Telegram, etc.); por la API se ve `last_output`.
- Al texto del usuario con imagen, Hermes le agrega `\n[Image attached at: <ruta>]` (+ `\n[screenshot]`); la HMI lo limpia al mostrar historial (regex `\n*\[Image attached at: [^\]\n]*\](?:\n\[screenshot\])?`).
- Los mensajes de Telegram llegan con un encabezado `Gateway message origin (JSON data...}` + opcional `Do not guess...insufficient.`; los audios como `{"text": "..."}` (a veces entre comillas). Limpiar al mostrar.

---

## 6. Cliente de Hermes y prompt del canal (`hmi/hermes.py`)

`httpx.AsyncClient(base_url, headers=Bearer, timeout=Timeout(connect=10, read=120, write=30, pool=10))`.

`stream_chat(session_id, text)` manda:

```json
{"model": "hermes-agent", "stream": true,
 "messages": [{"role": "system", "content": CHANNEL_PROMPT}, {"role": "user", "content": "<texto>"}]}
```

y produce `Event(kind, data)` con `kind ∈ {id, text, reasoning, tool, approval, usage, done}`. Status ≠ 200 → `HermesError(status, body[:300])`. Error dentro del stream → `HermesStreamError(message)` (subclase con status 200).

`CHANNEL_PROMPT` (system en cada request; personalidad y memoria las pone Hermes):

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

(En el código es un solo string; los saltos de línea reales son solo antes de cada "- " y de cada párrafo.)

Otros métodos: `health()` (GET /health, timeout 3), `ensure_session(id)` (ver §5: True si creada o existente; False si retirada o error; 401/403 → `HermesError`), `history(id, limit=80)` (solo user/assistant; separa nota de imagen y bloque de foto), `raw_messages(id)`, `list_sessions()`, `get_session()`, `rename_session()`, `delete_session()`, `approve()`, `stop()` (timeout 5, ignora errores).

---

## 7. Etiquetas de ánimo y gesto (`hmi/mood.py`)

```python
MOODS = {"neutral":"neutral","alegria":"joy","carino":"love","tristeza":"sad",
         "cansancio":"tired","enojo":"angry","sorpresa":"surprised"}
ACTIONS = {"saltar":"jump","girar":"spin","saludar":"wave","asentir":"nod","negar":"shake",
           "reverencia":"bow","bailar":"dance","espada":"sword","timidez":"shy","festejar":"celebrate",
           "temblar":"shiver","suspirar":"sigh","guinar":"wink","beso":"kiss","pelo":"hairflip",
           "mostrar":"present"}
_TAG = re.compile(r"\[\s*([^\[\]\n]{1,16}?)\s*\]")
```

- Normalización: minúsculas + NFKD sin diacríticos (`[cariño]`→`carino`, `[guiñar]`→`guinar`).
- `classify(name)` → `("mood", v)` | `("action", v)` | `None`.
- `strip_tags(text)`: quita solo etiquetas reconocidas; colapsa espacios dobles.
- `last_mood(text)`: último ánimo del texto (para historial).

**TagParser** (streaming; una etiqueta puede llegar partida entre chunks). Estado: `buf`, `last` (último carácter emitido), `after_tag`. `MAX_TAG = 18`.

```
feed(chunk):
  buf += chunk
  mientras buf:
    i = buf.find("[")
    si i == -1: emitir texto(buf); buf = ""; break
    si i > 0: emitir texto(buf[:i]); buf = buf[i:]
    j = buf.find("]")
    si j == -1:
      si len(buf) > MAX_TAG o "\n" en buf: emitir texto(buf[0]); buf = buf[1:]; continuar
      break                      # esperar más datos
    tag = classify(buf[1:j]) si j <= MAX_TAG si no None
    si tag: salida.append(tag); after_tag = True; buf = buf[j+1:]
    si no: emitir texto(buf[0]); buf = buf[1:]
emitir texto(t):
  si after_tag y t empieza con " " y last ∈ {"", " ", "\n"}: t = t[1:]   # sin doble espacio
  si t vacío: return
  after_tag = False; last = t[-1]; fusionar con el último ("text", …) si lo hay
finish(): emitir texto(buf) y vaciar
```

Salida: lista de `("text", str)` | `("mood", v)` | `("action", v)`.

---

## 8. Voz (`hmi/voice.py`)

### TTS (Piper)
- Carga perezosa: `from piper_tts import PiperVoice` (≥1.4) con fallback `from piper import PiperVoice`; `PiperVoice.load(path)`.
- `_synth(text)`: `wave.open(BytesIO, "wb")` + `voice.synthesize_wav(text, w)` → bytes WAV.
- `asyncio.Lock`: Piper no es reentrante; una frase a la vez, en `asyncio.to_thread`.
- `synth(text)`: aplica `speakable()`, devuelve `None` si queda vacío o falla (la voz **nunca** tira el turno).
- `warm_up()` al arrancar (carga el modelo en un thread).

### speakable(text)
En orden: quitar bloques ```` ``` ```` (también sin cerrar) → `[t](url)`→`t` → URLs → `"el enlace"` → `` `x` ``→`x` → `[*_#>|~]+`→espacio → emojis (`[\U0001F000-\U0001FAFF☀-➿️‍]`) → viñetas al inicio de línea → colapsar espacios.

### SentenceSplitter
- `_END = re.compile(r"(.+?[.!?…:;](?=\s)|.+?\n)", re.DOTALL)`.
- `min_chars=24`, `first_min_chars=4`: la **primera** frase sale apenas termina ("¡Hola!") para bajar la latencia de voz; las siguientes se agrupan hasta ≥ 24 caracteres.
- Bloques de código: al ver ```` ``` ```` emite lo anterior como final, entra en `in_code` y descarta hasta el cierre.
- `flush()` al final del turno.

### STT
- Cliente `httpx.AsyncClient(timeout=Timeout(15, connect=3))` (si el remoto se cuelga, pasar rápido al local).
- Remoto: `POST stt_url` multipart `file=("voz.<ext>", bytes, mime)`, `model=whisper-1`, `language` = el de la persona (o ninguno, para detectarlo) → `json.text`. `ext` por mime: webm, ogg, m4a (audio/mp4), mp3, wav.
- Local (respaldo ante **cualquier** excepción del remoto): `whisper.load_model("base")` perezoso, archivo temporal, `model.transcribe(path, language, fp16=False)`, con lock y en thread. Requiere `ffmpeg`.
- `local_available`: `importlib.util.find_spec("whisper")` y `shutil.which("ffmpeg")`.
- El servidor sale de `hearing.server()`: lo elegido en la app (`data/stt.json`) o, si no se eligió nada, `HMI_STT_URL`. Tras una falla no se insiste por 60 s y se avisa una sola vez.
- `remote_ok()`: cualquier respuesta HTTP a un GET (timeout 3) = vivo.

### Varias voces
- `TTS.use(path, speaker)` cambia la voz actual; `synth(text, path=None, speaker=None)` usa la actual o una puntual (para demos). Hasta `KEEP = 2` voces cargadas (LRU, ~100 MB c/u). Hablante con `SynthesisConfig(speaker_id=…)` (piper-tts ≥ 1.4).
- `hmi/voices.py`:
  - Catálogo: `https://huggingface.co/rhasspy/piper-voices/resolve/main/voices.json` (cache 6 h), recortado por `HMI_VOICE_LANGS` si está puesto y clave válida `^[a-z]{2,3}_[A-Z]{2}-\w+-(x_low|low|medium|high)$`.
  - Instaladas: `voices_dir/*.onnx` con su `.onnx.json`, más la voz por defecto si está en otra carpeta.
  - Actual: `state.voice = {key, speaker}` si sigue instalada; si no, la de `HMI_PIPER_VOICE`. Se aplica al arrancar.
  - Muestra de una voz no instalada: `<carpeta de la voz>/samples/speaker_<n>.mp3` (≤ 3 MB).
  - Descarga: solo los archivos `<key>.onnx` y `<key>.onnx.json` del catálogo, a `*.part`, verificando el `md5_digest` de cada uno; recién entonces `replace`. Progreso por porcentaje entero. Si falla, no queda nada.
  - Borrar: solo dentro de `voices_dir` y nunca la voz en uso.
  - `DEMO`: la frase de muestra en cada idioma. Nombres de hablantes `M/F` → hombre/mujer; países traducidos (México, España, Argentina…); calidad x_low/low/medium/high → muy baja/baja/media/alta.

---

## 9. Estado compartido (`hmi/runtime.py`)

- Instancias: `passwords`, `sessions`, `limiter`, `hermes`, `tts`, `stt`, `vision`.
- **Quién usa la app en esta tarea**: `current_user` (`ContextVar`). Lo fija el WebSocket de cada persona; las tareas que se crean desde ahí (`asyncio.create_task`) lo heredan. Sin persona (tareas de fondo) vale `None`. `who()` → `{username, name, role}`; `owner_name()` = el primer Dueño.
- `State` → `data/state.json` = `{"people": {usuario: {session_id, context, pending_context, resume_title}}}`: **una charla por persona** con el mismo agente. `state.data` / `state.session_id` / `state.update()` son los de `current_user` (el primer Dueño usa la clave `""`, que es la charla de antes de las cuentas; los demás arrancan en `hmi-<usuario>`). El formato viejo (`{session_id, context}`) se lee como la charla del Dueño.
- `Client(ws, tts=False, id, user, role)`: `send(dict)` = `ws.send_text(json.dumps(msg, ensure_ascii=False))`, traga excepciones (cliente caído).
- `Turn(id, origin: Client, task, run_id, text, mood="neutral", stopped=False)`.
- `Hub` = una `Room` por persona (`clients`, `turn`, `active`). Desde la tarea de una persona, `hub.clients`, `hub.turn`, `hub.active` y `hub.broadcast` son los de su sala: dos personas pueden estar en un turno al mismo tiempo. Sin persona, `broadcast` llega a todos y `turn` es cualquiera en curso (para lo que espera a que nadie esté hablando). `broadcast_all(msg)`: a todos siempre.
- Con dos cuentas o más, cada mensaje a Hermes empieza con `[Habla <nombre> · <rol>]` (`turn.speaker_tag`): el agente sabe quién le habla.
- `health()` → `{ok: hermes and (stt_remote or stt_local), hermes, voice, stt_remote, stt_local}` (solo booleanos: se expone sin sesión).
- `watch_health(30 s)`: loguea cambios y, salvo el primero, hace `broadcast({"type":"health","hermes":ok})`.

---

## 10. Visión: describir y descartar (`hmi/vision.py`)

```python
PHOTO_OPEN = "[Foto de la cámara: descripción automática, la imagen no se guarda]"
PHOTO_CLOSE = "[/Foto]"
PROMPT = ("Sos los ojos de una asistente. Describí esta foto sacada con la cámara de un teléfono, en "
  "español rioplatense y en texto plano (sin markdown, sin listas ni títulos), en 120 palabras "
  "como máximo: qué es, objetos y personas, colores, textos visibles (transcribilos tal cual), "
  "cantidades y contexto. Esta descripción es lo único que va a quedar de la foto: priorizá lo "
  "que sirva para entenderla y reconocerla después.")
```

- `image_mime(bytes)`: magic bytes `FF D8 FF` (jpeg), `89 50 4E 47 0D 0A 1A 0A` (png), `RIFF....WEBP` (webp). Otro → inválido.
- `describe(image, question)`: si hay pregunta, agrega `\nLa persona pregunta: «{question[:300]}». Incluí los detalles necesarios para responderlo, pero no lo respondas vos.` Body: `model`, `max_tokens: 350`, `temperature: 0.2`, un mensaje user con partes `text` + `image_url` (data URL base64). Timeout `connect=5, read=60`. Quita `<think>…</think>`. Errores → `VisionError`.
- `photo_message(summary, text)` = `f"{PHOTO_OPEN}\n{summary sin PHOTO_CLOSE}\n{PHOTO_CLOSE}\n\n{text}"`.
- `split_photo(text)` con regex `re.escape(OPEN) + r"\n(.*?)\n" + re.escape(CLOSE) + r"\n*"` (DOTALL) → `(texto_restante, resumen|None)`.
- La imagen vive solo en memoria durante `run_turn`; se pone `image = None` apenas hay resumen.

---

## 11. Un turno (`hmi/turn.py`)

### start_turn(client, text, source, image=None, shot=None)
1. `text = text.strip()[:max_text_chars]`; si vacío y hay imagen → `IMAGE_PROMPT = "¿Qué ves en esta imagen?"`; si vacío → return.
2. Si `hub.turn` → error "{ASISTENTE} todavía está respondiendo.".
3. Crea `Turn(id=token_hex(6))`, `hub.turn = turn`, `await ensure_current_session()` (§12). Si falla: libera y error "No puedo comunicarme con Hermes.".
4. `broadcast user_message {turn, text, source, ts, image: bool, shot}` y `turn_start {turn}`.
5. `prefix = state.pending_context` (y lo borra) — contexto oculto al retomar charlas de otro canal.
6. `turn.task = create_task(run_turn(...))`; al terminar: `push_session_info(delay=4)` (Hermes titula la sesión tras el primer intercambio).

### run_turn(turn, user_text, image, prefix)
- `voiced = turn.origin.tts and tts.available`.
- Cola `speech` + tarea `speaker()`: por cada frase, extrae marcadores `\x00<n>\x00` (índices en la lista `cues`), sintetiza el texto restante y manda **solo al origen** `audio {turn, seq, text, cues:[...], data: base64 WAV | null}`. Si el origen se desconectó, descarta.
- `emit(segments)`:
  - texto: acumula en `turn.text` (sin espacios al inicio del primer texto), `broadcast delta {turn, text}`, y si `voiced`, `splitter.feed()` → frases a la cola.
  - cue (`mood`/`action`): actualiza `turn.mood`; manda `cue {turn, kind, value}` a **todos menos** el origen con voz; para el origen con voz agrega `cue` a la lista y mete `\x00<idx>\x00` en el splitter para que el gesto viaje dentro del audio de la frase correspondiente (sincronía voz-gesto).
- Si hay imagen: `broadcast looking`, `vision.describe(image, question)` (la pregunta es `""` si el texto era el IMAGE_PROMPT), `broadcast photo {turn, text: resumen}`, `user_text = photo_message(...)`.
- Stream de Hermes: `id`→`run_id`; `text`→`emit(parser.feed())`; `reasoning`→`broadcast thinking` como máximo cada 1,5 s; `tool`→`broadcast tool {turn, id, tool, label, emoji, status}` y, si `completed`, `create_task(push_tool_detail)`; `approval`→`broadcast approval {turn, run_id, command, description, choices (default ["once","deny"])}`; `usage`→guardar.
- Métricas: `t_start` antes del stream, `t_first` en el primer evento text/reasoning/tool, `used_tools`.
- Excepciones → mensaje al usuario:
  - `CancelledError` → `stopped=True`, `hermes.stop(run_id)` en segundo plano.
  - `VisionError` → "No pude ver la foto: el modelo de visión no respondió."
  - `HermesStreamError` → "{ASISTENTE} no pudo responder: {msg}"
  - `HermesError` 401/403 → "Hermes rechazó la clave de la HMI."; 429/503 → "Hermes está ocupado, probá en un momento."; otro → "Hermes devolvió un error."
  - `httpx.HTTPError` → "No puedo comunicarme con Hermes."
- `finally`: si no se cortó, `splitter.flush()` a la cola; si se cortó, vaciarla. Poner `None` (fin). Si no hubo error ni corte y el texto está vacío → "{ASISTENTE} no respondió nada. Probá de nuevo.". Contexto: `state.context = min(100, round(prompt_tokens*100/context_window))`. `hub.turn = None`. `broadcast turn_end {turn, text, mood, stopped, error, context, stats}`. Esperar al speaker (o cancelarlo si se cortó).

### turn_stats(t_start, t_first, usage, used_tools)
`{ttft: t_first−t_start (2 dec), total (1 dec), tokens: completion_tokens, tps, tools}`; `tps = tokens/(end−t_first)` **solo si** tokens ≥ 20, generación > 0,2 s y sin herramientas (con herramientas el tiempo incluye su ejecución y el número mentiría).

### push_tool_detail(turn, call_id, tool)
Hasta 3 intentos (espera 0,4 s · intento): `find_call(raw_messages, call_id)`; cuando hay resultado, `broadcast tool_detail {turn, id, ...describe()}`.

### parse_image(value)
Acepta `bytes` (frame binario) o data URL `data:image/(jpeg|png|webp);base64,...` (clientes viejos). Verifica tamaño ≤ 6 MiB y magic bytes. `shot_id`: `[\w-]{1,40}`.

### stop_current_turn(timeout=5)
Cancela `hub.turn.task` y espera a que cierre (Hermes acepta un turno nuevo enseguida).

---

## 12. Conversaciones (`hmi/conversations.py`)

- `SOURCE_LABELS = {api_server:"HMI", telegram:"Telegram", cli:"Terminal", discord, signal, whatsapp}`; `HIDDEN_SOURCES = {"cron"}` (nunca se listan ni se borran).
- `new_session_id()` = `time.strftime("hmi-%Y%m%d-%H%M%S-") + token_hex(2)`.
- `session_summary(s)` → `{id, title (o "Conversación sin título"), preview[:120] limpio, source, label, own: source=="api_server", count, ended, active:False, last_active, current: id==state.session_id}`.
- `session_list()`: filtra ocultas, ordena por `last_active` desc, y marca `active=True` en la **primera no terminada de cada canal externo** (la que ese canal está usando).
- `ensure_current_session()`: si `hermes.ensure_session(state.session_id)` es False (id retirado), crear otro id, guardarlo (conservando `pending_context` y `resume_title`) y `broadcast switched {..., notice: "La conversación anterior ya no existe en Hermes: empecé una nueva."}`.
- `switch_session(id, history, **extra)`: `ensure_session`, `state.update(session_id, context=0, pending_context, resume_title)`, `broadcast switched {session, history, context:0, ...extra}`.
- `clear_current_session(client)`: borra en Hermes la actual (si existe) y cambia a una nueva. Lo decide el servidor (el contador de mensajes del cliente llega con retraso).
- `delete_inactive(scope)`: `own` → todas las `own` menos la actual; `other` → todas las externas menos las `active`. Devuelve `(borradas, fallidas)`.
- `resume_context(sess, items)`: transcript de los últimos mensajes (cada uno ≤ 400 chars, total ≤ 6000) en el formato:
  `[Contexto para vos, no lo repitas: {USUARIO} quiere retomar acá la conversación «{título}» que tuvieron por {canal}. Estos fueron sus últimos mensajes:\n{USUARIO}: ...\n{ASISTENTE}: ...\nSeguí desde ahí con naturalidad.]`
  Al primer turno se antepone al mensaje; tras ese turno la sesión se renombra `"{título} (retomada)"`.
- `clean_user_text()`: quita el bloque de contexto de retomar, el encabezado del gateway de Telegram y desenvuelve `{"text": "..."}`.
- `conversation_history(id, limit=80)`: recorre `raw_messages`; agrupa cada respuesta del asistente con sus `tools` (máx. 12, vía `monitor.describe`, textos recortados a 1500); mensajes user con `image`/`photo`; asistente con `mood = last_mood`, texto sin etiquetas ni marcas de Telegram (`[[audio_as_voice]]`, `MEDIA:\S+`); descarta asistentes vacíos sin herramientas.

---

## 13. Voz entrante (`hmi/speech.py`)

### is_noise_transcript(text)
Normaliza (minúsculas, sin signos salvo letras españolas). Vacío → ruido. En `{"si","sí","no","ok","dale","hola","bien","ya","eso","obvio","claro","listo","gracias {asistente}"}` → **no** ruido. ≤ 2 letras → ruido. Alucinaciones típicas de Whisper → ruido: "gracias por ver", "gracias por ver el video", "gracias por mirar", "subtítulos realizados por la comunidad de amara.org" (y variantes), "suscríbete", "música", "aplausos", "risas", "silencio", o cualquier cosa con "amara.org".

### decide(text, spoken, during) → ignore | stop | reply
```
STOP_WORDS = {espera, esperame, espere, aguarda, aguanta, para, pare, parala, basta, listo, stop,
              silencio, momento, alto, callate, shh, chito, suficiente, corta,
              <nombre del asistente y cómo lo transcribe mal Whisper>}
words = palabras [a-zñ]+ sin acentos
si ruido: ignore
si during y 1 ≤ len(words) ≤ 4 y todas ∈ STOP_WORDS: stop
echo = palabras de `spoken` (lo que el asistente estaba diciendo)
heard = words − echo
si heard vacío: ignore
si no during: reply
meaningful = heard − STOP_WORDS
si len(meaningful) ≤ 1 y len(meaningful) < len(heard): stop      # "{ASISTENTE}, esperá"
si len(heard) < 2: ignore                                         # "ajá", resto de eco
si echo y len(heard)/len(words) < 0.4: ignore                     # casi todo era su eco
reply
```

### handle_audio (nota de voz del chat)
base64 → bytes (≤ 8 MiB) → `transcribing` → STT (cualquier falla: `transcript {text:"", error}`; **nunca** dejar al cliente colgado) → ruido: `transcript {noise:true}` → si no, `transcript {text}` y `start_turn(..., "voice", image, shot)`.

### handle_voice (modo conversación)
Igual, pero responde `voice_result {action, text, error?}`. `during = msg.during or hub.turn != None`. Si `stop`/`reply`: `stop_current_turn()`; si `reply`: `start_turn` con el texto (y la captura si la hay).

---

## 14. Monitor de herramientas (`hmi/monitor.py`)

`redact(text)` aplica, en orden:
1. `(?i)\b([A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|PWD|AUTH)[A-Z0-9_]*\s*[=:]\s*)("?)[^\s"']{4,}` → `\1\2••••••`
2. `(?i)(bearer\s+)[a-z0-9._\-]{12,}` → `\1••••••`
3. `\b(sk|pk|ghp|gho|xox[baprs]|hf)[-_][A-Za-z0-9_\-]{12,}` → `••••••`
4. bloques `-----BEGIN … PRIVATE KEY----- … END …` → `-----PRIVATE KEY (oculta)-----`

`describe(tool, args, result, screenshots_dir)` → dict con `kind`:
- `terminal`, `process_manage` → `terminal {command[:600], output[:4000], exit_code}`
- `execute_code` → `terminal {command: code[:1500], language, output}`
- `web_search` → `search {query, results:[{title,url,description}] máx 6, text si no hay resultados}`
- `web_extract` → `web {url, title, text[:3000]}`
- `browser_*` → `web {action, url, title, screenshot: "/api/shot/<nombre>" si existe en screenshots_dir, text}`
- `read_file|write_file|patch|search_files` → `file {path, text}` (para write_file, el contenido escrito)
- `image_generate` → `image {prompt, image (solo https)}`; `vision_analyze` → `image {prompt, image, text}`
- otro → `generic {args: "k: v" de los 3 primeros escalares, text}`

Salida de herramienta: si es JSON, primer campo presente de `output, stdout, diff, content, text, result, message, error`; si no, el JSON indentado. Todo pasa por `redact` y se recorta.

`find_call(messages, call_id)`: recorre de atrás hacia adelante; el resultado es el mensaje `role=tool` con ese `tool_call_id`; el nombre y los argumentos, del `tool_calls[]` con ese id.

---

## 14 bis. Panel Memoria (`hmi/memory.py`, `public/js/memory.js`)

Muestra la memoria de Hermes como una lista con búsqueda por texto (la versión anterior era una constelación 3D; el backend sigue dando posiciones y vecinos, que la lista ignora).

- **Fuentes.** `core_entries()`: `$HERMES_HOME/memories/MEMORY.md` y `USER.md`, separadas por líneas `§`; id estable `core-<memory|user>-<sha1[:12]>`. `lance_facts()`: tabla `memories` de `$HERMES_HOME/lancedb/` (plugin LanceDB de Hermes), filas `kind == "fact"` del workspace `hermes` (o vacío), las 2000 más nuevas; las filas `turn` solo se cuentan.
- **Vectores.** Los recuerdos traen el suyo. Las entradas del núcleo se calculan con el **mismo** servicio de embeddings que usa el plugin (`settings.embeddings`, API OpenAI `/embeddings`), con caché por texto. Si el servicio no responde, el núcleo queda en un anillo, sin aristas, y `notice` lo explica.
- **Layout.** `layout()`: vectores normalizados → PCA a 3D (SVD) → escala a radio 1 → repulsión corta para que no queden nodos encimados. Determinista.
- **Aristas.** `links()`: cada nodo se une con su vecino más parecido si coseno ≥ 0,45, y con hasta 3 vecinos si están en el 15 % de pares más parecidos del grafo. Umbrales relativos: con EmbeddingGemma hasta textos sin relación dan ~0,4.
- **Caché.** `signature()` = mtime de los dos .md + versión de la tabla Lance; si no cambió, `graph()` devuelve el mismo dict.
- **Búsqueda.** `search(q)`: coseno de la consulta contra todos los nodos; devuelve hasta 12 con score ≥ máx(0,45; 85 % del mejor).
- **En vivo.** `turn.memory_event()` (desde `push_tool_detail`): `lancedb_recall` → `memory_recall {query, ids}` con los ids exactos que devolvió la herramienta; `lancedb_remember` / `lancedb_forget` / `memory` → `memory_changed`.
- **Conversar sobre esto.** Botón de la tarjeta → WS `memory_start {id}`. El servidor busca el nodo en el grafo (`MemoryGraph.node()`, nunca usa texto del cliente), arma `start_context(node, related)` (el recuerdo + hasta 3 relacionados, como contexto oculto `[Contexto para vos, no lo repitas: …]`) y hace `switch_session(nuevo id, pending_context=…, memory={label, text, group, kind})`. El primer mensaje del usuario lleva ese contexto (mismo mecanismo que retomar una charla de Telegram). El cliente cierra el panel y muestra el recuerdo como `blockquote.memory-seed` bajo un divisor "A partir de un recuerdo". Bloqueado mientras hay un turno en curso.
- **Olvidar** (`hmi/forget.py`, `Forgetter`). Núcleo: `forget_core(group, id)` = lock exclusivo sobre `<archivo>.lock` (el de Hermes, `fcntl.flock`) → releer del disco → `parse_entries` (igual que Hermes: `split("\n§\n")`, strip, sin vacías) → la entrada tiene que estar **una sola vez** con esa huella (`core-<grupo>-sha1[:12]`), si no `ForgetError` sin tocar nada → verificar que el resultado sea el original menos esa entrada → copia completa del .md a la papelera → reemplazo atómico (temporal + `os.replace`). LanceDB: `forget_rows(fact_id, turn_ids)` borra por id exacto (validado `[A-Za-z0-9_-]`), solo `fact` + `turn`, después de guardar las filas en Arrow (`.arrow`, con vector); verifica el conteo. `MemoryGraph.traces(id)`: fragmentos `turn` donde aparece (procedencia, coseno ≥ 0,72, o ≥ 2 términos distintivos / 1 fuerte de `distinctive_terms`: nombres propios, números, términos técnicos, descartando los que están en > 25 % de las charlas). El servidor solo borra fragmentos que él mismo calculó para ese recuerdo. Papelera: `data/memory-trash/` (`index.json` + copias), 30 días; `restore(id)` reinserta la entrada en su lugar (bajo lock) o re-agrega las filas que falten. WS: `memory_traces`, `memory_forget {id, traces}`, `memory_trash`, `memory_restore {id}`; tras olvidar/restaurar → `memory_changed`.
- **Privacidad.** Textos pasados por `monitor.redact()` y cortados a 1500 caracteres. Detrás del login, como todo el WebSocket.
- **Frontend.** `memory.js` se importa recién al abrir el panel (Menú → "Memoria"), junto con Three.js r187 de `public/vendor/three/` (sin CDN; `OrbitControls.js` con su import reescrito a `./three.module.js` porque la CSP no permite import maps inline). `Points` con `ShaderMaterial` (brillo, respiración, destello) + `LineSegments` aditivas; etiquetas HTML solo para lo seleccionado o iluminado; tarjeta con texto, origen, etiquetas y relacionados; leyenda por categoría (tocar = iluminar). El bucle de render corre solo con el panel abierto y la pestaña visible; `prefers-reduced-motion` apaga la rotación.
- **Dependencia.** `lancedb` en el venv de la HMI (requirements.txt), solo para leer.

---

## 14 ter. Adjuntos (`hmi/media.py`)

- `media_paths(text)`: líneas `MEDIA:/ruta` o `MEDIA:~/ruta` (convención de Hermes, puede venir entre backticks); `strip_media()` las quita del texto que se muestra (`history_payload`, `turn_end`) y `voice.speakable` no las lee. El cliente también las oculta mientras llega el streaming.
- `MediaStore.register(ruta)` → `{token, name, kind (image|audio|video|pdf|text|file), size, mime}` o `{name, error}`. `check()`: ruta real (`resolve`, sigue enlaces) bajo `~` o `/tmp`, archivo regular ≤ 50 MB, fuera de la lista negra (carpetas `.ssh .gnupg .aws .kube .docker moltbook …`; nombres `.env*`, `id_*`, `*.pem/.key/.p12/.kdbx/.gpg`, `credential/secret/password/token/wallet/seed/private`, `auth.json`, `sessions.json`…), fuera de `data/` y `certs/` de la HMI y de la config privada de Hermes. Tokens aleatorios en memoria, 7 días; se revalida al servir.
- `GET /api/media/{token}/{name}` (cookie de sesión): `FileResponse` con Range; texto como `text/plain`, imagen/audio/video/PDF inline, todo lo demás (html, svg, zip…) como descarga `application/octet-stream`.
- `turn_end.media` e `history[i].media` → `addAttachments()` en `main.js` (galería para imágenes, `<audio>/<video>` con `playsinline`, enlaces para PDF/texto/descarga, aviso en rosa si se bloqueó).

---

## 15. Panel Sistema (`hmi/system.py`)

- `redact(obj)` recursivo sobre el YAML de Hermes: si la **clave** matchea `(key|token|secret|passw|credential|auth)` (i) y el valor no es bool/número → `"•••"`, salvo que empiece con `${` (referencia, no secreto).
- `config_text()` = `yaml.safe_dump(redact(config), allow_unicode=True, sort_keys=False, width=100)`.
- `models()` → `{main: {label:"Principal", url, model, key}, vision: {label:"Visión", ...}}` (de `model.base_url/default/api_key` y de `settings.vision`).
- `status()` → `{ok, version, gateway, platforms:{nombre:estado}, disk:{used, free_gb}, checks:{nombre:status}, model, jobs:[{id,name,schedule (display),enabled,state,next,last,deliver,last_status}]}`. Los jobs vienen bajo `jobs` (aceptar lista directa o `data` por compatibilidad).
- `job_action(id, action)`: `action ∈ {run,pause,resume}` y `id` que matchee `[\w.:-]{1,120}`; si no, False sin llamar.
- `restart_gateway()`: `settings.hermes_restart` (`HMI_HERMES_RESTART`, partido con `shlex`) con `create_subprocess_exec` (sin shell). El servicio de la HMI tiene `XDG_RUNTIME_DIR`/`DBUS_SESSION_BUS_ADDRESS` por ser servicio de usuario.
- `speed_test(target)`: POST stream directo al modelo (sin Hermes) con prompt fijo `"Contá en unas 120 palabras, en español, cómo funciona un faro. Texto corrido, sin listas."`, `max_tokens 300`, `temperature 0.3`, `stream_options: {include_usage: true}`. Si responde 400 → reintentar **sin** `stream_options` (LM Studio no lo acepta). Mide `ttft`, `tokens` (de `usage.completion_tokens`, o cantidad de chunks con contenido/razonamiento → `estimated: true`), `tps` (si la generación duró > 0,05 s) y `total`. Errores: `HTTP <code>: <error.message del cuerpo>` o `sin conexión (<Excepción>)`. Timeout `connect 5, read 120`.

### Versiones y actualizaciones (`hmi/versions.py`, `deploy/hermes.sh`)

- `deploy/versions` fija las versiones probadas (`OPENCODE_VERSION`, `HERMES_REF`, `HERMES_COMMIT`). `deploy/construir.sh`
  arma todo con ellas; `deploy/lib.sh` tiene lo compartido con `hmictl` e `instalar`. Si el usuario eligió otra versión y
  después la HMI trae una más nueva, gana la de la HMI.
- **Imágenes**: Hermes se instala en la etapa `hermes-build`, se achica (sin interfaces gráficas ni `node_modules`, con
  el ffmpeg del sistema) y se copia a `hmi-hermes:<versión>`; `hmi:<versión>` se construye encima y comparte sus capas. Todas
  llevan la etiqueta `hmi.image=1`, que es lo único que borra `limpiar_imagenes` (sin forzar).
- **OpenCode**: mensajes `versions` (Observador), `opencode_update` y `opencode_revert` (Dueño). El ejecutable se baja del
  registro de npm (`opencode-linux-{x64,x64-baseline,arm64}`), se verifica su `integrity` sha512 y queda en
  `sandbox/opencode-bin/<versión>/opencode`; `sandbox.opencode_mounts` lo monta de solo lectura sobre el de la imagen. `try_out`
  corre una tarea real con una copia de `opencode.db` y comprueba la salida JSON, el archivo creado y que `usage.py` y
  `live.py` puedan leer la base. Al volver, la copia de la base se usa solo si cambió el formato. Estado: `data/versions.json`.
- **Hermes**: la app no puede construir imágenes (`docker_guard.py`), por eso es un comando. `hmi/hermes_check.py` copia
  los datos en línea y prueba, en la imagen candidata y con `--network none`: el CLI, las funciones internas que usa la HMI,
  la API del gateway, las columnas que lee la HMI y que no se pierdan tareas ni mensajes. La copia para volver queda en
  `respaldos/hermes-antes.tar`.

---

## 16. App HTTP y WebSocket (`hmi/app.py`)

### Lifespan
Avisar si falta la clave de Hermes; `create_task(tts.warm_up())`; loguear `health()`; advertir si no hay voz, visión o STT; lanzar `watch_health()`. Al cerrar: cancelar el watcher y cerrar clientes httpx de Hermes, STT y visión.

`FastAPI(docs_url=None, redoc_url=None, openapi_url=None)`. MIME extra: `.webmanifest` → `application/manifest+json`, `.woff2` → `font/woff2`.

### Middleware de seguridad (toda respuesta)
- Métodos que no son GET/HEAD: exigir `Origin == "https://" + Host`, si no **403** `{"error":"origen no permitido"}` (CSRF).
- Encabezados:
  - `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob: https:; media-src 'self' blob: data:; connect-src 'self' wss://{host}; font-src 'self'; manifest-src 'self'; worker-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'`
  - `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`
  - `Permissions-Policy: microphone=(self), camera=(self), geolocation=()` (con `camera=()` el navegador niega la cámara sin preguntar)
  - `Cross-Origin-Opener-Policy: same-origin`
  - `Cache-Control: no-cache` por defecto (los estáticos se actualizan sin reiniciar)

### Rutas
| Ruta | Auth | Respuesta |
|---|---|---|
| `GET/HEAD /` | no | `public/index.html` |
| `GET /api/me` | no | `{authenticated, configured}` |
| `POST /api/login` `{password}` | no | 200 `{ok}` + cookie; 401 `{error:"invalid"}` (tras `sleep(0.6)`); 429 `{error:"locked", retry_after}`; 400 |
| `POST /api/logout` | cookie | revoca y borra cookie |
| `GET /api/health` | no | 200 / 503 con los booleanos |
| `GET /api/shot/{name}` | cookie | captura del navegador de Hermes; `name` debe matchear `[\w.-]{1,120}\.(png|jpe?g|webp)`; `Cache-Control: private, max-age=3600` |
| `GET /ca.crt` | no | `certs/ca.crt` como `application/x-x509-ca-cert` |
| `WS /ws` | cookie + Origin | ver abajo |
| `/*` | no | `StaticFiles(public/)` montado al final |

### WebSocket
- `accept()`, luego Origin inválido → `close(4403)`; cookie inválida → `close(4401)`. La cookie se **revalida en cada mensaje** (logout en otro dispositivo o cambio de clave cortan al instante).
- `parse_frame(frame)`:
  - texto → `json.loads`;
  - binario → `n = uint32 big-endian de los primeros 4 bytes`; `header = json(data[4:4+n])`; `header["image"] = data[4+n:]`.
  - Cualquier error → ignorar el mensaje.

Mensajes **cliente → servidor**:

| type | campos | acción |
|---|---|---|
| `hello` | `tts` | `ready {history, busy, hermes, context, voice, session}` |
| `settings` | `tts` | guarda preferencia de voz del cliente |
| `chat` | `text`, `image?`, `shot?` | `start_turn(..., "text")` |
| `audio` | `mime`, `data` (b64) , `image?`, `shot?` | tarea `handle_audio` |
| `voice` | `mime`, `data`, `spoken`, `during`, `image?`, `shot?` | tarea `handle_voice` |
| `stop` | — | cancela la tarea del turno |
| `approve` | `run_id`, `choice` ∈ once/session/always/deny | `hermes.approve` → `broadcast approval_done {run_id, choice, ok}` |
| `speak` | `text`, `id` | `speech {id, data}` (TTS suelto, botón "escuchar") |
| `new_session` | — | rechaza si hay turno; `switch_session(nuevo)` |
| `clear_session` | — | rechaza si hay turno; `clear_current_session` |
| `delete_inactive` | `scope` own/other | rechaza si hay turno; `deleted_many {count, failed}` + `sessions` |
| `sessions` | — | `sessions {items}` |
| `open_session` | `id` | propia → `switch_session(id, history)`; externa → `preview {session, history}` (solo lectura, no se le corta el hilo al otro canal) |
| `resume_session` | `id` | sesión nueva con `pending_context`, `resume_title`, `resumed {title,label}`, `previous` (últimos 10) |
| `rename_session` | `id`, `title` (≤ 80) | renombra; si es la actual, `session_info` |
| `delete_session` | `id` | (no cron) borra; `deleted {id}`; si era la actual, cambia a nueva; luego `sessions` |
| `ping` | — | `pong` |
| `system` | — | `system {...status, models:{k:{label,model}}}` |
| `system_config` | — | `system_config {text}` |
| `speedtest` | `target` main/vision | `speedtest {...}` |
| `job` | `id`, `action` | `job_done {id, action, ok}` y `system` 1,5 s después |
| `voices` | — | `voices {current:{key,speaker}, installed:[…], available:[…], downloading, error}` |
| `voice_demo` | `key`, `speaker?` | `voice_demo {key, speaker, mime, data}`: instalada → WAV de Piper con la frase de `DEMO`; de un servicio → mp3; si no → muestra oficial mp3 |
| `agent_voice` | `agent`, `key`, `speaker?` | voz de un agente, de Piper o `srv:…`; se guarda para todos y manda la demo |
| `speech_lang` | `lang` | idioma en que habla esa persona (`""`, `auto` o un código) |
| `usage` | `slug`, `agent`, `days`, `tz` | consumo del equipo, un proyecto o un agente (`usage.report`) |
| `agent_effort` / `agent_effort_set` | `agent`, `level` | niveles de pensamiento de su modelo y el elegido (`effort.py`); cambiarlo, Líder |
| `stt_test` / `stt_save` | mode, url, key, model | con qué escucha la HMI (`hearing.py`, `data/stt.json`), solo el Dueño |
| `voice_service_add` / `_refresh` / `_set` / `_remove` | datos del servicio | servicios de voz (`voice_services.py`), solo el Dueño |
| `voice_download` | `key` | `voice_progress {key, pct}` … `{done}` o `{error}`, luego `voices` |
| `voice_delete` | `key` | borra de `voices_dir` (nunca la voz en uso), luego `voices` |
| `restart_gateway` | — | rechaza si hay turno; `gateway {state: restarting}` → systemctl → espera hasta 40 s a `/health` → `gateway {state: up|down}` (o `failed {message}`) → `system` |

Las operaciones sobre una sesión (`open/resume/rename/delete`) primero verifican que exista ("No encontré esa conversación.") y, salvo renombrar, que no haya turno ("Esperá a que termine de responder.").

Mensajes **servidor → cliente**: `ready`, `health`, `user_message`, `turn_start`, `looking`, `photo`, `thinking`, `delta`, `cue`, `audio`, `tool`, `tool_detail`, `approval`, `approval_done`, `turn_end`, `transcribing`, `transcript`, `voice_result`, `speech`, `voices`, `voice_current`, `voice_demo`, `voice_progress`, `session_info`, `switched`, `sessions`, `preview`, `deleted`, `deleted_many`, `system`, `system_config`, `speedtest`, `job_done`, `gateway`, `error {message}`, `pong`.

---

## 17. Frontend: estructura y estado

### Layout (`index.html`)
```
.app#app [data-stage=normal|compact|full] [data-panel=chat|term]
  header.hud           #convBtn (☰) · logo + #convTitle · #status[data-state] · #voiceBtn · #menuBtn
  section.stage#stage  canvas#particles · div#avatar · readouts #moodReadout/#actReadout · #caption
                       #stageTerm · #stageFull · #stageCam · .cam#cam(video#camVideo + canvas#camView)
                       #camBar(#camFlip, #camShot, #camClose) · #stageToggle
  nav.tabs             #tabChat · #tabTerm (#monitorLed, #termBadge)
  section.chat.panel#panelChat   #previewBar · .log#log (role=log) · #jump
  section.term.panel#monitor     barra (#monitorTitle, #monitorExpand, #monitorClose) · #monitorBody
  footer.dock#composer [data-mode=type|record|talk]
     #attachPreview(#attachImg, #attachClear)
     .dock__type:  #talkBtn · [#attachBtn + input#attachInput(file, image/*) + textarea#input(maxlength 12000, enterkeyhint=enter) + #inputExpand] · #inputCount · #actionBtn[data-mode=mic|send|stop]
     .dock__rec:   #recCancel · canvas#recWave · #recTime · #recSend
     .dock__live:  #talkPill[data-state] · #talkPillText · #talkMute · #talkEnd
#login (form#loginForm, #password, #loginBtn, #loginError, link a /ca.html)
#menuBackdrop + .sheet#menu[data-size=half|full]   (cabecera #menuHead con #menuGrip y #menuClose;
     contexto #ctxVal/#ctxFill, estilos #avatarStyles, ánimos #moods, gestos #gestures,
     #openSysBtn, #openConvBtn, #newChatBtn, #clearChatBtn, #logoutBtn)
#sysBackdrop + .sheet.sheet--sys#sys[data-size=full] (#sysBack, #sysClose, #sysHermes, #sysRestart,
     #sysModels, #sysJobs, #sysConfigBtn, pre#sysConfig)
#convBackdrop + aside.drawer#convDrawer (#convClose, #convNew, #convSearch, tabs [data-tab=own|other], #convList)
#toast · #gallery
```

Meta tags: `viewport width=device-width, initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content`; `theme-color #05060b`; `apple-mobile-web-app-capable yes`; `apple-mobile-web-app-status-bar-style black-translucent`; `apple-mobile-web-app-title`; manifest; íconos.

### Estética (tokens CSS)
```css
--bg:#05060b; --bg-2:#090c15; --panel:rgba(10,14,26,.88); --panel-2:#111729;
--line:rgba(0,240,255,.14); --line-2:rgba(0,240,255,.36);
--cyan:#00f0ff; --cyan-2:#8cfbff; --mag:#ff2a6d; --mag-2:#ff7aa2; --mag-deep:#6e0d33;
--yel:#fcee0a; --gold:#e3be6a; --gold-2:#f6dc96; --text:#e4efff; --muted:#8796b0; --faint:#4b5873; --ok:#39ff88;
--font: system-ui stack; --mono: ui-monospace stack; --display:"Cinzel" (woff2 local);
--safe-top: env(safe-area-inset-top,0px); --safe-bottom: env(safe-area-inset-bottom,0px);
--stage-h: clamp(200px, 34dvh, 400px); --cut:10px;
```
Estilo "netrunner": esquinas cortadas con `clip-path`, scanlines (`repeating-linear-gradient` en `.fx-scan` con `mix-blend-mode: overlay`), grilla en perspectiva bajo el avatar, esquinas HUD, logo en Cinzel dorado con aberración cromática (`::before/::after` con `attr(data-text)`), botón de acción amarillo, terminal verde `#39ff88`.

Grid de `.app`: `rows: auto auto auto minmax(0,1fr) auto`, `areas: hud / stage / tabs / panel / dock`. Escritorio (≥ 900 px): avatar + terminal a la izquierda, chat + dock a la derecha, sin pestañas. Horizontal en teléfono: avatar al costado. `data-stage=full`: `hud / stage / dock`.

### Altura en iPhone (importante)
- `.app { position: fixed; left:0; right:0; top: var(--app-top, 0); bottom: 0; height: var(--app-h, auto); }`.
- `fitViewport()` (en `visualViewport` resize/scroll, window resize, orientationchange, focusout): **solo si** hay un `input/textarea/select/contentEditable` enfocado **y** `visualViewport.height < screen.height * 0.75` (teclado abierto) fija `--app-h = vv.height` y `--app-top = vv.offsetTop`; si no, las quita. Motivos:
  - iOS no achica la página con el teclado: sin esto el dock queda tapado.
  - En la PWA instalada, `visualViewport.height` sin teclado viene **más chico** que la pantalla y dejaba una franja vacía abajo.
- Al `focusout`: `scrollTo(0,0)` (iOS deja la página corrida).
- HUD con `padding-top: calc(var(--safe-top) + 12px)`; dock con `padding-bottom: calc(8px + var(--safe-bottom))`.

### Estado y almacenamiento local
`localStorage` con prefijo (`<asistente>.`, valores en JSON): `tts` (voz on/off), `avatarStyle`, `camCorner`. Nada más se guarda en el cliente.

---

## 18. Frontend: conexión y chat (`main.js`)

- `init()`: `GET /api/me` → si autenticado `connect()`, si no `showLogin()`; si falla, reintenta cada 4 s con el avatar "durmiendo". Aviso si `!isSecureContext`.
- `connect()`: nunca dos sockets (si hay uno `CONNECTING/OPEN`, return). `onopen` → `hello {tts}`, ping cada 25 s. `onclose` → 4401/4403 = login; otro = estado "Sin conexión — reintentando", avatar a `sleeping` a los 6 s, cerrar turno en curso con error, reconectar con backoff `delay *= 1.8` hasta 12 s (inicial 1 s).
- `wakeUp()` en `visibilitychange` (visible), `pageshow` (persisted) y `online`: `resumeAudio()`; si no hay socket, conectar; si hay uno "abierto", mandar `ping` y, si no llega `pong` en 3 s, cerrarlo y reconectar (iOS deja sockets zombis al suspender).
- `send(msg)`: si `msg.image` → `photoFrame(msg)` binario; si no, JSON. Sin conexión → toast.
- `photoFrame(msg)`: separa `image` (data URL), genera `shot` (id aleatorio), guarda la data URL en un `Map shots` (máx 8) para mostrar la foto propia sin que vuelva por la red, arma `[uint32 BE largo][JSON][bytes]`.
- Render: burbujas de usuario (con miniatura si `shot` está en el mapa, o ícono "📷" si vino de otro dispositivo; desplegable "Lo que vio {ASISTENTE}" con el resumen de `photo`); respuestas con markdown seguro (`markdown.js`: escapa todo, solo links http(s), bloques ```monitor van a la terminal), separadores por día, "ir al último mensaje", metadatos (hora + botón escuchar + copiar + `stats`: `"0,9 s · 90 tok/s"` o `"3,1 s · 5,5 s con herramientas"`).
- `delta` va armando el texto en vivo; si no hay voz, la boca del avatar "habla" con un ritmo sintético (`0.18 + 0.32·|sin(9.5t)|·(0.6+0.4·sin(3.1t))`) mientras sigan llegando deltas (`fakeTalkUntil = ahora + 450 ms` en cada uno).
- `cue` → `applyCues`: `mood` → `avatar.setMood` + botones del menú; `action` → `avatar.play`.
- `audio` → `player.enqueue(data, text, cues)`; los cues se disparan cuando esa frase empieza a sonar; subtítulo (`#caption`) con la frase.
- `approval` → tarjeta con el comando y botones (una vez / esta sesión / siempre / no).
- Composer: `#actionBtn` es mic (vacío), enviar (con texto o foto adjunta) o detener (turno en curso). Enter = nueva línea; se envía con el botón (Ctrl/⌘+Enter en teclado físico; respetar `isComposing`). Autosize hasta `max-height` del CSS (~40% de `--app-h`), después scroll interno; con > 3 renglones aparece `#inputExpand` (`#composer[data-expanded]`: ~62% de la altura, oculta `#talkBtn`). `#inputCount` aparece desde el 80% del máximo; pegar algo más largo que el lugar libre avisa con un toast. Borrador en `localStorage` (`hmi.draft`, 400 ms de debounce), se restaura al cargar y se borra al enviar. Al enfocar en teléfono el escenario pasa a `compact` (salvo cámara, full o zen); al desenfocar vuelve.
- **Modo zen** (`#zenBtn` en el HUD, `.app[data-zen=on]`, guardado en `hmi.zen`): grid `hud / tabs / panel / dock` (escritorio: `hud hud / term chat / term dock`), solo se oculta el escenario; las pestañas y la terminal siguen igual. Cierra la cámara y pausa el avatar (`Avatar.setPaused`: el completo deja de pedir cuadros, los livianos pasan a un timer de 1 s). Teléfonos ≤ 400 px: el estado "en línea" muestra solo el punto.
- Nota de voz: `Recorder` (MediaRecorder; mimes en orden `audio/webm;codecs=opus`, `audio/mp4`, `audio/webm`, `audio/ogg;codecs=opus`), onda en `#recWave` con los últimos 400 niveles, corte automático a los 90 s, enviar como `audio` (base64) con `snapshot()`.
- Bucle `frame()`: con avatar completo o con voz/micrófono activos usa `requestAnimationFrame`; en modo ahorro e inactivo, `setTimeout(frame, 100)` (10/s). En cada cuadro: `loop.tick()` en conversación, niveles de entrada, auto-salida de conversación tras 180 s sin voz, `avatar.setMouthShape(player.mouthShape())`, `avatar.setMouthLevel(player.level())`.

---

## 19. Audio en el navegador (`audio.js`)

- iOS: `AudioContext` se crea **solo** dentro de un gesto (`pointerdown` once/capture). `unlockAudio()` crea/reanuda el contexto y reproduce un buffer silencioso de 1 muestra. `resumeAudio()` al volver.
- `navigator.audioSession.type` (Safari 17+): `"playback"` normalmente (suena con el teléfono en silencio y por el parlante); `"play-and-record"` mientras hay micrófono (contador `micOpened/micClosed`).
- `VoicePlayer`: grafo `BufferSource → Analyser(fftSize 1024, smoothing 0.45) → Gain → destination`. Cola de `{ready: Promise<AudioBuffer>, text, cues}` (decodifica en paralelo, reproduce en orden). `generation` invalida todo lo pendiente al `stop()`. `duck(level)` = `gain.setTargetAtTime(level, now, 0.04)`. `level()` = `min(1, rms·5.5)`.
- **Forma de la boca** (`mouthShape()`), calibrada con Piper:
  ```js
  // energía con preénfasis f² (kHz) por banda, desde getFloatFrequencyData (dB → potencia)
  low = band(200,600); f1 = band(600,1100); mid = band(1100,1700); hi = band(1700,3400); sib = band(4000,9000)
  voiced = low+f1+mid+hi+1e-12; level = this.level()
  if (level < 0.05) return {open:0, wide:0, round:0, teeth:0}
  sibR = sib/(voiced+sib); front = hi/voiced; openR = f1/(low+f1+1e-12)
  teeth = c01((sibR-0.45)/0.25)
  open  = c01(level*(0.25+1.3*openR)*(1-0.75*teeth))            // A
  wide  = c01((front-0.2)/0.25)*(1-c01((openR-0.4)/0.25))*(1-teeth) // E/I
  round = c01((0.25-front)/0.2)*(1-teeth)                          // O/U
  ```
  (Piper no entrega alineación de fonemas; esto lo reemplaza.)

---

## 20. Modo conversación (`conversation.js` + `main.js`)

`VoiceLoop`:
- `getUserMedia({audio:{echoCancellation, noiseSuppression, autoGainControl: true}})` **una sola vez** al entrar (en iOS abrir/cerrar el micrófono por turno cambia la sesión de audio: cortes, saltos de volumen, permisos repetidos).
- Dos analizadores: `meter` (nivel general, fftSize 1024) y `vad` detrás de `highpass 300 Hz → lowpass 3400 Hz`.
- Grabación en tramos con `MediaRecorder.start(250)`; cada tramo tiene su propio array de chunks. En silencio, el tramo se renueva cada 4 s → cuando empezás a hablar, el comienzo ya está grabado.
- Calibración: los primeros 700 ms, `noise = max(noise, rms)` (inicial 0,006).
- `tick()` por cuadro (dt máx. 100 ms):
  - umbral `thr = playback ? max(0.03, noise·4) : max(0.018, noise·3)`; arranque de voz tras `onset = playback ? 300 : 180` ms por encima.
  - en reposo, `voiced` decae a mitad de velocidad; si no hay playback, `noise = 0.995·noise + 0.005·v`.
  - hablando: fin de frase tras `endSilence = playback ? 650 : 1100` ms de silencio, o a los 30 s.
  - frase con < 350 ms de voz real = ruido → `reset()` (y `onspeechcancel`).
  - si no: detener el grabador, en `onstop` armar el Blob y llamar `onutterance(blob, mime, {duration, voicedMs, playback})`; abrir tramo nuevo.
- `setMuted` deshabilita las pistas; `setPlayback(on)` lo maneja main.js según el reproductor.

En `main.js`:
- `enterTalk()`: verifica soporte (HTTPS), `unlockAudio`, activa voz, `loop.start()`, dock `talk`, escenario grande, **Wake Lock** de pantalla.
- `onspeechstart` → si el asistente habla, `player.duck(0.2)` al instante.
- `onutterance` → `send voice {mime, data, spoken: frases que estaba diciendo (solo si hablaba), during, image: snapshot()}`; timeout de 15 s sin `voice_result` → restaurar volumen.
- `voice_result`: `ignore` → `duck(1)`; `stop`/`reply` → `player.stop()`, gesto `nod`.
- Píldora de estado: silenciado / "Te escucho…" / "Un momento…" / "{ASISTENTE} habla — hablale para interrumpirla" / "Pensando… (podés interrumpirla)" / "Te escucho, hablá cuando quieras".
- Tocar el avatar mientras habla o piensa la corta (`player.stop()` + `stop`).
- Salir: botón, app oculta (`visibilitychange`), o 180 s sin voz.

---

## 21. Cámara y fotos

- `camera.js`: `getUserMedia({video:{facingMode:{ideal: "environment"|"user"}, width:{ideal:1920}, height:{ideal:1080}}, audio:false})`, botón para cambiar de cámara. Vista previa dibujada en `<canvas id=camView>` con `requestVideoFrameCallback` (o rAF); el `<video>` queda de 2 px invisible. Motivo: un `<video>` sobre un canvas WebGL deja un rectángulo vacío en Chromium.
- Ventanita `.cam[data-corner=tl|tr|bl|br]` sobre el escenario: tocar = agrandar/achicar; arrastrar (umbral 8 px) = soltar en la esquina más cercana con animación FLIP; esquina guardada.
- `capture()`: canvas con lado mayor ≤ 1280 px → `toDataURL("image/jpeg", 0.85)`, con un destello CSS (`.is-flash`).
- Galería: `#attachInput` (file, `image/*`) → `shrinkImage(file, 1280, 0.85)` (`img.decode()` respeta la orientación EXIF) → vista previa sobre el dock con ✕; viaja con el próximo mensaje (texto, nota de voz o frase).
- `snapshot()`: primero la adjunta (y la limpia), si no una captura si la cámara está abierta.
- El disparador amarillo manda solo la foto (el servidor usa "¿Qué ves en esta imagen?").
- Medido: 1280 vs 768 px casi no cambia el tiempo total (lo que tarda es que el modelo escriba); se mantiene 1280 porque lee mejor textos. Descripción ~1,5–2 s con un VL de 8B.
- Al ocultar la app se detiene la cámara (iOS la corta igual) y se retoma al volver.

---

## 22. Avatar

### 22.1 Host intercambiable (`avatar.js` → `Avatar`)
`new Avatar(container, particlesCanvas, style)`, `STYLES = ["full", "eyes-wave", "eyes", "wave", "core"]`. Guarda `{mood, activity, monitor, compact}` y se los pasa a la implementación nueva en `setStyle(style)` (destruye la actual; si no tiene `destroy`, devuelve false y la app recarga la página). `<html data-avatar=…>` refleja el estilo (el CSS apaga animaciones infinitas del fondo en modo ahorro).

API común: `setMood(m)`, `setActivity(a)` (idle, listening, thinking, working, speaking, sleeping), `play(gesto)`, `setMonitor(on)` (mira hacia la terminal), `setMouthLevel(0..1)`, `setMouthShape({open,wide,round,teeth}|null)`, `setInputLevel(0..1)`, `setCompact(on)`, `onPoke()`, `onpoke` (callback), `destroy()`.

`full` = `PhotoAvatar` si hay WebGL, si no el vectorial (`avatar-svg.js`).

### 22.2 Tablas compartidas (`avatar-svg.js`)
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
Funciones auxiliares: `env(p, a=0.14, b=0.2)` = rampa de entrada en `[0,a]` y salida en `[1−b,1]` (smoothstep); `smooth(x)` = smoothstep en [0,1]; `TAU = 2π`.

Gestos (duración en s; `f(p)` con `p ∈ [0,1]` devuelve campos de NO_GESTURE; `start(a)` dispara efectos):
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
`Particles` (canvas `#particles` sobre el escenario): tipos `sparkle, heart, petal, sad, mote, dust`, `spawn(type, box, n, color)`, `step(dt)`.

### 22.3 Avatar fotográfico (`PhotoAvatar`, WebGL)
Un único quad a pantalla completa; **toda** la animación es deformación de una foto en el fragment shader. La foto es un retrato frontal del personaje (en el original, 417×626 escalada ×4 con un super-resolución; el shader trabaja en píxeles de la imagen original, así que cambiar la resolución no requiere remedir). Si cambiás la foto, hay que **medir a mano** los puntos de `FACE` (ej. con una grilla de ImageMagick sobre recortes ampliados) y ajustar las constantes literales del shader (cejas, rubor, visor, escaneo, viñeta, corte del cuello).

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

Contexto: `getContext("webgl2"|"webgl", {premultipliedAlpha:true, alpha:true, antialias:false, powerPreference:"low-power"})`. Textura RGB con mipmaps en WebGL2 (`LINEAR_MIPMAP_LINEAR`), `CLAMP_TO_EDGE`. DPR máx. 2.

Vertex shader: `attribute vec2 aPos; void main(){ gl_Position = vec4(aPos,0.,1.); }` con un TRIANGLE_STRIP `[-1,-1, 1,-1, -1,1, 1,1]`.

Fragment shader completo:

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

Lógica por cuadro (`update(dt)`, `dt ≤ 0,05 s`, nada si `document.hidden`):
- **Objetivo** `T = {...MOODS[mood], ...MOOD_FIX[mood], ...ACTIVITY[activity]}` con sobreescrituras: somnolencia tras 120 s en idle (`open .5, brow −.15, drop 5, headTilt −4, speed .6, power .6`); sorpresa temporal (2,4 s tras `setMood("surprised")` o al despertarla); toques (`smile .95`; rubor .9; 6 toques en < 0,9 s c/u = molesta 2,2 s: `browAng −.8, smile −.3`, acento de enojo). Gesto espontáneo de `IDLE_GESTURES[mood]` con probabilidad `1/(60·45)` por cuadro en idle.
- Suavizado: parámetros con `k = 1 − e^(−5dt)`; acento `1 − e^(−4dt)`.
- **Mirada**: puntero (si se movió hace < 2,5 s) → `(x, 0.7y)`; `thinking` → `(−0.6+0.15 sin(0.7t), −0.7)`; `working` o monitor → `(0.65+0.2 sin(2.1t), 0.3)`; si no, cada 1,5–4,5 s: 55 % al centro, si no aleatorio `x∈[−.7,.7], y∈[−.4,.3]`. Seguimiento `1 − e^(−9dt)`.
- **Parpadeo**: dura 0,17 s; próximo a los 2,2–5,5 s (15 % de las veces ×0,15 = doble parpadeo); no en `sleeping`. `openEye = clamp(open·g.open·(1 − 0.22·max(happy, g.happy)), 0, 1.2)`; `base = clamp((0.94 − openEye)/0.94)`; `close = 1 − (1 − base)·blinkMul`; `closeL = close + wink·(1 − close)`.
- **Cabeza**: `bob = sin(1.1·t·speed)·bob`; resorte del toque `vel += (−amt·60 − vel·9)dt` (cada toque suma 7 a vel); `rotDeg = headTilt·0.35 + 0.8 sin(0.7·t·speed) + 1.5·gz.x + 0.6·g.headRot + 0.5·g.rot + 1.2·amt`; `hx = 1.6·gz.x + 0.8·g.headDx + 0.4·g.dx`; `hy = 0.5·drop + 0.5·bob + 0.8·g.headDy + 0.3·g.dy − 1.2·amt + 1.2·gz.y`.
- **Boca**: `speech = shape ? shape.open·0.92 : clamp(1.1·mouthLevel)·0.9`; `mouthOpen → clamp(mouth + speech + g.mouthAdd)` con `1 − e^(−22dt)`; `wide/round/teeth` con `1 − e^(−18dt)`. `smile = g.smile != null ? lerp(p.smile, g.smile, g.w) : p.smile`.
- **Luces**: ping 1,1 s; `power = clamp(p.power·(1 + 0.4·haloBoost), 0.1, 1.6)`; `glow = clamp((0.25 + 0.25·pulso + 0.8·voz + 0.8·ping + 0.6·eyeFlare)·power, 0, 1.6)` con `pulso = 0.5+0.5 sin(2.2·t·speed)` y `voz = listening ? 0.6·inputLevel : mouthLevel`. Visor sube en `working` (`1 − e^(−6dt)`). Glitch 0,14 s al cambiar de ánimo.
- **Vista**: `full = {x: w/2, y: 0.47h, s: min(W/(0.98w), H/(0.9h))}`; `close = {x: 207, y: 262, s: max(H/120, W/w)}` (primer plano de los ojos cuando el escenario está compacto); interpolación por `compact` (`1 − e^(−6dt)`).
- Partículas: "mote" aleatorias (`dt·(working ? 2.5 : 0.6)·power`); "Zzz" dibujadas en el canvas de partículas al dormir.
- Interacción: `pointermove/pointerdown` en `window` alimenta la mirada; tocar el canvas = `onPoke()` (si dormía, sorpresa); "acariciar" (> 220 px de recorrido con el dedo) = contenta + rubor + corazones.
- `destroy()`: `dead=true`, cancelar rAF, desconectar ResizeObserver, quitar listeners de window, `WEBGL_lose_context.loseContext()`, quitar el canvas.
- Respeta `prefers-reduced-motion` (sin glitch ni gestos espontáneos).

### 22.4 Avatar de ahorro (`LiteAvatar`, canvas 2D)
- Estilos: `eyes-wave` (ojos + onda debajo), `eyes`, `wave`, `core`.
- **Ritmo adaptativo**: `busy()` es verdadero si la actividad es speaking/listening/thinking/working, hay boca o micrófono > 0, gesto, parpadeo, anillo reciente (< 1,2 s), rebote de toque, mirada en tránsito o algún parámetro/acento todavía lejos de su objetivo. Con `busy()`: rAF limitado a un cuadro cada `FAST_MS = 33` ms (en pantallas de 60/120 Hz se saltean cuadros); si no, `setTimeout(IDLE_MS = 160)` (~6 cuadros/s), y 1 s con la pestaña oculta. `dt` máx. 0,2 s.
- `LITE_FIX = { love: { happy: 0.85, browAng: 0 } }` (cariño = ojos contentos, sin párpado triste).
- Parámetros suavizados `open, happy, browAng, blush, power, speed` (`1 − e^(−6dt)`); boca `1 − e^(−18dt)`; entrada `1 − e^(−12dt)`; mirada `1 − e^(−10dt)` (thinking `(−.6,−.6)`, working/monitor `(.7,.25)`, si no aleatoria cada 2–5 s); parpadeo 0,16 s cada 2,5–6 s (15 %: 0,25 s); resorte de toque `vel += (−amt·90 − vel·10)dt`.
- Unidad `u = min(W/9, H/5.2, 64)`; centro desplazado por gestos (`headDx·0.12u + dx·0.1u`, `headDy·0.08u + dy·0.1u − amt·0.15u`), rotación `headRot·0.6°`.
- **Ojos**: elipses de `ancho 1.2u` × `alto 1.42u·open` (mín. 0.12u), separadas ±1.45u, desplazadas por la mirada (`0.55u`, `0.35u`); guiño en el derecho. Se dibujan en un **canvas aparte**; "contenta" se recorta con `destination-out` (elipse que borra desde abajo dejando un arco ^), enojo/tristeza con un polígono inclinado (`depth = 0.42·eh·|browAng|`; enojo baja hacia adentro, tristeza hacia afuera). Después se copian al canvas visible con `shadowBlur = 0.5u·glow` y `globalAlpha = glow` (si el glow se aplicara antes del recorte quedarían manchas oscuras). Rubor (rosado) si `blush > 0.45`.
- **Onda**: 72 puntos, envolvente `sin(πf)^1.5`, suma de 3 senos (`sin(9f+7.5t)·.55 + sin(17f−11t)·.3 + sin(4.5f+3.2t)·.35`) × amplitud × nivel (`max(voz, 0.7·micrófono)`); dos trazos (halo ancho y línea fina); al pensar/trabajar, una luz radial que va y viene.
- **Núcleo**: gradiente radial (r = 1.5u, respira y crece con la voz); anillo que sigue tu voz al escuchar; arco que gira al pensar/trabajar.
- **Anillo** de 1,1 s al cambiar de ánimo, tocarla o hacer un gesto; "Zzz" al dormir.
- Los gestos se reutilizan de `GESTURES` (se usan `headDx/headDy/headRot/dx/dy/happy/smile/wink/gazeX/gazeY/open/blush`); sus `start()` se ejecutan en try/catch (efectos que solo existen en el avatar completo).

---

## 23. Terminal (`monitor.js`)

- Registro continuo por turno (`.tsec`), incluido el historial al cargar. Cada `tool` crea/actualiza una línea (emoji, etiqueta, estado); `tool_detail` agrega la vista por `kind` (terminal con prompt `$`, salida monoespaciada con scroll horizontal y código de salida; búsqueda con resultados como links; web con título, URL y captura `/api/shot/...`; archivo con ruta y contenido; imagen; genérico).
- Bloques ```` ```monitor ```` de la respuesta se renderizan como markdown en la terminal (no se leen en voz alta).
- `onActivity`: en modo conversación, o cuando el asistente "muestra" algo, se abre sola (una vez por turno); si no, contador en la pestaña (`#termBadge`) y LED. En pantalla completa del avatar, chip `#stageTerm`.
- `reset()` en cada cambio de conversación.
- Botón para expandir a pantalla completa (`.term.is-expanded`, fixed, respeta safe areas).

---

## 24. Menú, conversaciones y panel Sistema (UI)

- **Hoja del menú** (`.sheet`): en teléfono arranca a media altura, calculada para empezar justo debajo del escenario (`--sheet-half`, entre 42 % y 70 % de la pantalla); si el escenario estaba compacto, se agranda al abrir y vuelve al cerrar. Cabecera con manija (tocar alterna media/completa) y ✕. Arrastrar la cabecera: hacia arriba agranda, hacia abajo cierra (por velocidad o si queda < 75 % de la media altura); el arrastre se sigue en `window` (si no, se pierde con el mouse rápido) y se ignora el click posterior. `user-select: none` en la cabecera. Tocar un ánimo/gesto/estilo con la hoja completa la baja a media. Fondo apenas oscurecido. Escritorio (≥ 900 px): panel lateral derecho, sin oscurecer.
- Contenido: medidor de contexto (%), estilo del avatar, ánimos (prueba manual), gestos, "Sistema", "Conversaciones", "Nueva conversación", "Borrar esta conversación" (segundo toque en < 3 s confirma), "Cerrar sesión".
- **Cajón de conversaciones**: buscador, pestañas "En la HMI" / "Telegram y otros", filas con título, canal, fecha relativa ("14:32", "ayer", día de la semana, "3 dic"), insignias (actual / activa en Telegram), vista previa, menú ⋯ con Renombrar (propias) o Ver / Retomar acá (externas) y Borrar (confirmación de 4 s; si es la activa de un canal, advierte que ese canal empieza de cero). Al final de cada pestaña, sin búsqueda activa: "Borrar las N que no están en uso" (confirmación con segundo toque en 4 s; manda `delete_inactive`). Vista previa de charlas externas en solo lectura con barra "Retomar acá / Borrar / Volver".
- **Idiomas** (`public/js/i18n.js`, `hmi/i18n.py`): el castellano del código es la clave. En JS, ``T("texto")`` o ``T`hace ${n} min` ``
  (clave `hace {0} min`) con `public/js/lang/<idioma>.js`; en Python, `T("texto {0}", x)` con `hmi/lang/<idioma>.json`; en los scripts,
  `L "castellano" "english"` (`deploy/lib.sh`). El servidor pone el idioma de la cuenta en `<html lang>` y al cambiarlo la app se
  recarga. Lo que falta se ve en castellano. No marcar con `T` estados internos ni nada que se compare o se guarde. **Al agregar un
  texto hay que sumar su traducción**: `tests/test_i18n.py` falla si no está. Las guías en inglés están en `docs/en/`,
  con el mismo nombre de archivo; `hmi/help.py` elige las del idioma de la cuenta.
- **Panel Sistema** (`public/js/system.js`, clase `SystemView`): cinco partes (estado general, modelos, versiones, tareas programadas y mantenimiento) armadas desde los mensajes `system` (cada 15 s mientras está abierto), `versions`, `speedtest` y `system_config`. Cada parte se reemplaza solo si cambió, para no cerrar lo desplegado ni perder el foco. Las confirmaciones van en el mismo renglón. Lo que el rol no puede hacer no se muestra (`can`).

---

## 25. Certificados (`scripts/make-certs.sh nombre SANs`)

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
`certs/` en 0700, claves en 0600. En iPhone, además de instalar el perfil, hay que activar la confianza total (Ajustes → General → Información → Ajustes de confianza de certificados); sin eso fallan micrófono y WSS.

Alternativa con nginx delante: HMI en `HMI_TLS=0 HMI_HOST=127.0.0.1 HMI_TRUSTED_PROXIES=127.0.0.1`; nginx con `proxy_http_version 1.1`, `Upgrade`/`Connection` (map de `$http_upgrade`), `X-Forwarded-For $remote_addr` (**reemplazar**, no agregar), `X-Forwarded-Proto $scheme`, `proxy_buffering off`, timeouts de 1 h, `client_max_body_size 16m`; server por defecto con `ssl_reject_handshake on` para nombres desconocidos.

---

## 26. Despliegue (stack de contenedores)

`deploy/compose.yaml`, una sola imagen (`deploy/Dockerfile`: Python 3.13 slim + Hermes Agent con su instalador
oficial, fijado por commit + la HMI) para cuatro servicios, más el proxy y Postgres:

| Servicio | Comando (`deploy/entry.sh`) | Redes | Notas |
|---|---|---|---|
| `guard` | `python -m hmi.docker_guard` | ninguna | root, único con `/var/run/docker.sock`; `HMI_HOME` de solo lectura para resolver enlaces |
| `hermes` | `hermes gateway run` | interna + salida | `HERMES_HOME=$HMI_HOME/hermes`; API en `:8642` para la app |
| `hmi` | `python server.py` | interna + salida + sandbox | publica `:8443`; rechaza pedidos desde la red sandbox |
| `equipo` | `python -m hmi.equipo_gateway` | ninguna | socket en el volumen `hmi-run` (`/run/hmi`), que ven los talleres |
| `proxy` | squid | sandbox + salida | la única salida de los talleres (`MODEL_HOSTS` permitidos) |
| `postgres` | postgres:17-alpine | sandbox | clave en `sandbox/pg-admin-password` (secreto de Compose), etiqueta `hmi.exec=1` |

- **Misma ruta adentro y afuera**: `HMI_HOME` se monta en la misma ruta en todos los servicios y `HOME=$HMI_HOME`.
  Las carpetas que Hermes le pasa a Docker para los talleres son rutas que existen en la máquina.
- **`HMI_STACK=1`**: OpenCode y `equipo` vienen en la imagen de trabajo (no se montan de la máquina) y el socket del
  equipo va en el volumen `hmi-run` (`settings.run_volume`): un socket unix sobre una carpeta compartida de macOS no
  anda; sobre un volumen de Docker, sí.
- **Hermes en la imagen**: se instala por etapas (`prerequisites venv python-deps products complete`, sin
  `repository`: no se baja la historia) con el mismo usuario que lo corre (`ARG HMI_UID/HMI_GID`: escribe bloqueos
  en su estado). Su entorno de dependencias queda en `/opt/hermes/seed/installs` y `entry.sh` lo enlaza en
  `$HERMES_HOME/installs`. PyTorch en su versión CPU y sin Triton (~1 GB que solo sirve con NVIDIA).
- **Reinicio de Hermes**: `HMI_HERMES_RESTART=docker restart hmi-hermes` (el guardián lo permite para servicios
  con `hmi.stack=1`).
- **Al arrancar**, la app aísla a todo subagente (`team_actions.isolate_profile`), incluidos los importados.
- **Vista previa entrando por IP** (`HMI_PREVIEW_PORTS`, por defecto `8450-8469`, publicados con el mismo número
  adentro y afuera): sin `HMI_PREVIEW_DOMAIN`, cada vista previa abierta toma un puerto (`preview.Leases`, 12 h; si no
  hay libres se reusa el más viejo). Un puerto es un origen propio para el navegador. "Abrir" da
  `https://<host>:<puerto>/?hmi_pv=<sesión>`: la primera petición pasa la sesión a una cookie `hmi_pv_<puerto>`
  (HttpOnly, Secure, SameSite=Strict) y redirige sin el parámetro. Las cookies no se separan por puerto, así que el
  proxy solo le pasa a la app las suyas: las guarda con el prefijo `pv<puerto>_` (renombra los `Set-Cookie`, sin
  `Domain`) y nunca le llega la de la HMI. La HMI, a su vez, rechaza POST y WebSocket con otro `Origin` (el puerto
  cuenta), así que el código de un proyecto no puede actuar sobre ella.
- **Tipo de proyecto**: si no se elige, sale del objetivo (`projects.guess_kind`: "Flask", "Django", "FastAPI").
  Sin `hmi-preview.json`, la vista previa sale de los archivos de ahora (`project_import.detect_server`), no del tipo con
  que se creó: una web estática a la que le sumaron un Flask levanta el servidor aunque el `index.html` de antes siga en
  la raíz. Al cerrar la tarea, `projects.update_kind` corrige el tipo y la sección «Tipo» del `AGENTS.md` (si nadie la
  cambió). Con `index.html` en la raíz se pide que la app esté en la raíz o entre las dependencias. La preparación instala
  `requirements.txt` o, si falta, el framework. Flask arranca con `flask --app app run --port $PORT`, así anda aunque
  `app.py` no lea `PORT`.
- `hmi/stack_init.py` prepara `HMI_HOME` (Hermes: modelo, API en `0.0.0.0:8642` con clave al azar,
  `kanban.auto_decompose: false`, `agent.reasoning_effort: false`, `security.allow_private_urls: false`,
  `display_name`; skills con la ruta de `equipo`; OpenCode del equipo; CA y certificado; cuenta del Dueño). Se
  puede correr de nuevo: no pisa claves, certificados ni cuentas.
- `./instalar` (sistema → Docker → imágenes → `hmi.installer` → `compose up` → firewall en Linux → doctor) y
  `./hmictl` (estado, arrancar, parar, reiniciar, logs, doctor, versiones, actualizar, volver, limpiar). `hmi/doctor.py`: carpeta y disco,
  Hermes, cada servidor de modelos, guardián (y que rechace un contenedor privilegiado), imagen de trabajo,
  aislamiento probado desde un taller contra la puerta de la red sandbox (22, 80, 443, 8443, 8642), salida por el
  proxy y vencimiento del certificado.
- `hmi/importer.py`: trae proyectos, subagentes (SOUL, memoria, rol) y datos de una instalación anterior; solo
  copia, nunca pisa, no trae la memoria del agente principal ni claves.

Para desarrollar sin contenedores: `python server.py` con un venv, como antes (`HMI_STACK=0`, por defecto).

---

## 27. Pruebas

- `pytest` + `pytest-asyncio`; `conftest.py` fija `HMI_DATA` a un directorio temporal y `HMI_VISION_URL=http://vision.invalid/v1` **antes** de importar `hmi`.
- Hermes simulado con `httpx.MockTransport` o `monkeypatch.setattr(runtime.hermes, "metodo", fake)`.
- Cobertura mínima que conviene tener: TagParser (etiquetas partidas, espacios), SentenceSplitter (primera frase corta, bloques de código), speakable, decide() (eco, palabras de corte, ruido), is_noise_transcript, auth (scrypt, vencimiento deslizante, limitador), parse_frame (binario), parse_image (magic bytes, tope), photo_message/split_photo ida y vuelta, que a Hermes **solo le llegue texto**, historial con fotos, rotación de sesión borrada (409 `session_deleted`), delete_inactive (nunca la actual ni la activa de cada canal, nunca cron), redact del panel y del monitor, job_action con ids inválidos, turn_stats (sin tps con herramientas o < 20 tokens).
- Pruebas visuales: Chromium headless por CDP (`--remote-debugging-port`, `--ignore-certificate-errors`, `--use-fake-ui-for-media-stream`, `--use-fake-device-for-media-stream`), cookie de sesión creada con `SessionStore(...).create("test")`, `Emulation.setDeviceMetricsOverride` 390×844 DPR 2 mobile (iPhone) y escritorio; capturas de cada pantalla y recolección de `Runtime.exceptionThrown`.

---

## 28. Decisiones de diseño (y por qué)

1. **Hermes en 127.0.0.1 y la HMI como única puerta**: el agente tiene terminal y archivos; exponerlo es dar una shell.
2. **La HMI no guarda conversaciones**: una sola fuente de verdad (Hermes), y Telegram y la app ven lo mismo.
3. **Un turno global**: Hermes procesa una sesión por vez; varios dispositivos son la misma persona.
4. **Gestos dentro del audio** (`\x00n\x00`): el gesto ocurre cuando lo dice, no cuando el texto llega (el texto llega mucho antes que la voz).
5. **Primera frase corta**: la voz empieza ~1 s antes.
6. **Visión en la HMI, descartando la imagen**: privacidad (nada en disco) y velocidad (Hermes no re-describe cada turno). Costo: el asistente no puede volver a mirar la foto, solo recordar el resumen; el prompt de visión prioriza lo que sirva después.
7. **Frames binarios para fotos**: sin base64 (−33 %), y el teléfono muestra su propia copia (`shot`).
8. **Micrófono abierto todo el modo conversación + VAD propio**: en iOS abrir/cerrar el micrófono por turno rompe el audio. Barge-in con "duck" inmediato y decisión en el servidor (con el texto real) para no cortar por eco.
9. **Avatar por deformación de una foto en shader**: se ve real sin modelos 3D ni redes; una sola textura y un quad. Modo ahorro en canvas 2D con ritmo adaptativo porque el WebGL a 60 fps gasta batería.
10. **Sin build en el frontend y CSP estricta**: cualquiera lo edita con un editor de texto; la CSP vuelve inútil una inyección de HTML.
11. **CA propia con nameConstraints**: HTTPS de confianza en la LAN sin exponer nada a internet, y una CA robada no sirve para otros sitios.
12. **El servidor decide las operaciones destructivas** (borrar actual, borrar inactivas): el estado del cliente puede estar atrasado unos segundos.

---

## 29. Avisos (Web Push)

- Claves VAPID generadas una vez (guardadas en `data/`, 0600); `pywebpush` en el servidor (`hmi/push.py`; necesita salida a internet hacia el servicio de push de Apple/Google).
- Service worker (`/sw.js`, permitido por `worker-src 'self'`) con `push` → `showNotification` y `notificationclick` → abrir/enfocar la app.
- Suscripción desde un botón (en iOS el permiso solo se puede pedir en un gesto del usuario y solo con la PWA instalada, iOS ≥ 16.4); suscripciones guardadas por dispositivo.
- Disparadores: tareas terminadas, trabadas o a revisar, y reuniones listas.

## 30. Equipo de subagentes (resumen; detalle en EQUIPO.md)

El equipo no forma parte de la especificación mínima de arriba: es una capa sobre el kanban de Hermes. Funcionamiento
para usuarios y requisitos de instalación: [EQUIPO.md](EQUIPO.md).

- **Tareas** (`team_actions.assign_task`): el pedido lleva las reglas (`opencode_rule`; `analysis_rule` primero en las
  tareas de análisis, `is_analysis`). `ensure_rules` las agrega a tareas viejas al reencolarlas. `release_triage` saca una
  tarea de `triage` con `kanban_db.specify_triage_task` (por el Python de Hermes, sin cambiar título ni cuerpo).
- **OpenCode** (`opencode_bridge`): `program()` y `review()` corren `opencode run` en un contenedor nuevo por llamada
  (`sandbox.run`), retomando la sesión guardada por tarea (`{task}` y `{task}:review`).
- **Memoria de trabajo** (`context_limits`): por modelo. Subagentes → `model.context_length` en su `config.yaml` (Hermes
  compacta al 75 % bajo 512K). OpenCode → `data/opencode-team.json` (copia con `limit.context`/`limit.output`), montada en
  el contenedor en lugar de la del usuario. Historial con fecha en `data/context-limits.json`.
- **Estadísticas** (`context_stats`): por ejecución del kanban (`task_runs`): resultado, minutos, último `prompt_tokens`
  de la sesión de Hermes del subagente, el mayor pedido de OpenCode en esa carpeta durante la ejecución, y el valor de
  memoria vigente (`value_at`). Agrupadas por valor.
- **Poderes** (`powers`): skills → `skills.disabled`; herramientas → `platform_toolsets.cli`. Costo de herramientas: el
  JSON de `tools.schemas.get_tool_definitions` (Python de Hermes, `hermes_py.run`) tokenizado con `/tokenize` del
  servidor; ahorro de cada una = total − total sin ella. `default_off` apaga privadas y conflictivas en cada alta.
- **WebSocket**: `team_powers {agent}` / `team_power_set {agent, kind: skill|tool, item, on}` → `team_powers {agent,
  powers, message?|error?}`; `team_context` / `team_context_set {kind: agents|opencode, model, value|null}` →
  `team_context {agents, opencode, min, step, compact_ratio, stats, message?|error?}`.
