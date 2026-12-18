# Asistente de IA local con cara y voz: guía completa

Cómo armar una app web (PWA) para hablar con un agente de IA que corre **en tu propia red**: chat por texto y voz, avatar animado que reacciona, fotos desde la cámara del celular, panel de sistema y conversaciones compartidas con Telegram. Todo local: los modelos, la voz y los datos quedan en tus máquinas.

> En los ejemplos uso nombres genéricos: `miservidor.lan` para la máquina donde corre todo, `192.168.1.20` para la máquina con GPU que corre el LLM, `192.168.1.30` para la de visión. Cambialos por los tuyos.

---

## Índice

1. [Qué es y cómo se ve](#1-qué-es-y-cómo-se-ve)
2. [Arquitectura](#2-arquitectura)
3. [Hardware y requisitos](#3-hardware-y-requisitos)
4. [Paso 1: los modelos (LLM, visión, transcripción)](#4-paso-1-los-modelos)
5. [Paso 2: Hermes Agent (el cerebro)](#5-paso-2-hermes-agent)
6. [Paso 3: la HMI (servidor web)](#6-paso-3-la-hmi)
7. [Paso 4: HTTPS y certificados (obligatorio para el micrófono)](#7-paso-4-https-y-certificados)
8. [Paso 5: servicio systemd](#8-paso-5-servicio-systemd)
9. [Paso 6: instalarla en el celular](#9-paso-6-instalarla-en-el-celular)
10. [Cómo funciona por dentro](#10-cómo-funciona-por-dentro)
11. [Funciones, una por una](#11-funciones-una-por-una)
12. [Seguridad](#12-seguridad)
13. [Operación diaria](#13-operación-diaria)
14. [Problemas comunes y soluciones](#14-problemas-comunes-y-soluciones)
15. [Ideas para seguir](#15-ideas-para-seguir)

---

## 1. Qué es y cómo se ve

Una app web que abrís en el celular o la compu y que se instala como app (ícono en la pantalla de inicio). Tiene:

- **Arriba**: nombre del asistente, título de la conversación, estado (en línea / Hermes no responde), voz on/off y menú.
- **Escenario**: el avatar. Puede ser una **foto animada con WebGL** (parpadea, mira, mueve la boca sincronizada con la voz, cambia de ánimo) o un **modo ahorro** con ojitos y/o una onda de voz dibujados en canvas 2D.
- **Pestañas Chat / Terminal**: el chat con las respuestas en markdown, y una "terminal" que muestra en vivo las herramientas que usa el agente (comandos, búsquedas, archivos).
- **Dock**: campo de texto, botón de foto de la galería, micrófono (nota de voz) y **modo conversación** (manos libres: hablás, contesta con voz, vuelve a escuchar).

El agente detrás es **Hermes Agent**, que ya trae memoria, herramientas, tareas programadas y conexión con Telegram. La HMI es "solo" un canal más de Hermes, con cara y voz.

---

## 2. Arquitectura

```
 Celular / PC (PWA)
   │  HTTPS + WebSocket (wss)
   ▼
 HMI  (Python, FastAPI + Uvicorn)            ← en miservidor.lan
   ├─ Hermes Agent API (127.0.0.1:8642)      ← mismo servidor, streaming SSE
   │     └─ LLM principal (llama.cpp / LM Studio / Ollama, API OpenAI)  ← máquina con GPU
   ├─ Piper TTS (en el mismo proceso, CPU)   ← la voz
   ├─ Whisper (STT) remoto en la máquina con GPU, con Whisper local de respaldo
   └─ Modelo de visión (API OpenAI, ej. Qwen-VL en LM Studio)   ← describe las fotos
```

Principios del diseño:

- **Hermes no se expone a la red.** Escucha solo en `127.0.0.1`. La HMI es la única puerta, con contraseña.
- **La HMI no guarda conversaciones.** Todo el historial vive en Hermes (sesiones). La HMI solo guarda: hash de la contraseña, hashes de las cookies de sesión y cuál es la conversación actual.
- **Un solo turno a la vez**, compartido entre dispositivos: si abrís la app en el celular y en la compu, ven la misma charla en vivo. El audio va solo al dispositivo que habló.
- **Sin frameworks en el frontend**: HTML + CSS + JavaScript con módulos ES, sin build. Fácil de tocar.

---

## 3. Hardware y requisitos

| Pieza | Mínimo razonable | Comentario |
|---|---|---|
| Servidor de la HMI + Hermes | Cualquier Linux (Debian/Ubuntu), 4 núcleos, 8 GB RAM | Piper corre bien en CPU. Whisper local (respaldo) usa CPU también. |
| LLM principal | GPU con 16–24 GB de VRAM | Un modelo MoE tipo 30–35B cuantizado (IQ4/Q4) da ~100 tokens/s. |
| Modelo de visión | GPU con ~8 GB libres | Un VL de 7–8B (Qwen-VL) alcanza. Puede ser la misma máquina si hay VRAM. |
| STT (Whisper) | La misma GPU, o CPU | Con GPU es casi instantáneo. |
| Celular | iPhone con iOS 16.4+ o Android con Chrome | En iPhone hay que instalar el certificado (ver paso 4). |

Software en el servidor: Python 3.11+, `ffmpeg`, `openssl`, `git`, systemd de usuario.

---

## 4. Paso 1: los modelos

Todos los modelos se usan con **API compatible con OpenAI** (`/v1/chat/completions`, `/v1/audio/transcriptions`). Cualquier servidor que la ofrezca sirve.

**LLM principal** (en la máquina con GPU), por ejemplo con llama.cpp:

```bash
llama-server -m modelo.gguf --host 0.0.0.0 --port 11434 -c 120000 -ngl 99 --api-key TU_CLAVE
```

Tips:
- Contexto grande (≥ 64k): el agente manda muchas herramientas y el historial.
- Que el modelo soporte **tool calling** bien. Los Qwen recientes andan muy bien.
- Ponele clave aunque sea red local.

**Visión**: LM Studio con un modelo `*-vl-*` cargado, servidor en un puerto (ej. 1235), con clave. Ojo: LM Studio descarga modelos inactivos; si la GPU está ocupada por otra cosa, después no puede volver a cargarlo ("Failed to load model"). Dejalo con "keep loaded" o asegurate de que haya VRAM.

**Transcripción (STT)**: cualquier servidor Whisper con API OpenAI (`faster-whisper-server`, `speaches`, etc.) en `/v1/audio/transcriptions`. Si se cae, la HMI usa Whisper local "base" en CPU.

Probá cada uno con `curl` antes de seguir:

```bash
curl http://192.168.1.20:11434/v1/models -H "Authorization: Bearer TU_CLAVE"
```

---

## 5. Paso 2: Hermes Agent

Hermes Agent es el agente: personalidad, memoria, herramientas (terminal, web, archivos), tareas programadas (cron) y gateways (Telegram, etc.). Instalalo siguiendo su documentación oficial y después:

**`~/.hermes/config.yaml`** (lo importante):

```yaml
model:
  default: nombre-del-modelo.gguf
  provider: custom
  base_url: http://192.168.1.20:11434/v1
  api_key: ${MI_CLAVE_LLM}          # la clave va en ~/.hermes/.env, no acá

auxiliary:
  vision:                           # la HMI lee este bloque para describir fotos
    base_url: http://192.168.1.30:1235/v1
    api_key: ${MI_CLAVE_VISION}
    model: qwen3-vl-8b-instruct

memory:
  memory_enabled: true
  user_profile_enabled: true
```

**`~/.hermes/.env`**:

```
API_SERVER_ENABLED=true
API_SERVER_KEY=una-clave-larga-y-aleatoria
MI_CLAVE_LLM=...
MI_CLAVE_VISION=...
```

Con eso Hermes levanta su **API server** en `127.0.0.1:8642` (compatible OpenAI + extras: sesiones, jobs, health). Corrélo como servicio de usuario (`hermes-gateway.service`) para que arranque solo.

Cosas a saber de Hermes (versión 0.23):
- La **memoria** son dos archivos: `~/.hermes/memories/MEMORY.md` (lo que aprende) y `USER.md` (tu perfil). Tienen límite de caracteres. **Borrar conversaciones no borra la memoria.**
- Las conversaciones son **sesiones**. Para chatear por la API con una sesión, primero hay que crearla: `POST /api/sessions {"id": "...", "source": "api_server"}`. Un id borrado no se puede reusar nunca (409 `session_deleted`).
- Las tareas programadas solo entregan resultados a los gateways (Telegram). Por la API se ve su `last_output` en `/api/jobs`.
- Endpoints útiles: `/health/detailed`, `/api/jobs`, `/api/jobs/{id}/run|pause|resume`, `/api/sessions`, `/v1/chat/completions` con el header `X-Hermes-Session-Id`.

---

## 6. Paso 3: la HMI

### Estructura del proyecto

```
hmi/
├── server.py              # arranque (uvicorn con TLS) y comando set-password
├── requirements.txt
├── hmi/
│   ├── config.py          # todo configurable por variables HMI_* / HERMES_*
│   ├── app.py             # FastAPI: rutas, login, WebSocket, CSP/CSRF
│   ├── auth.py            # contraseña (scrypt), cookies de sesión, límite de intentos
│   ├── hermes.py          # cliente de Hermes (streaming SSE, sesiones, aprobaciones)
│   ├── turn.py            # un turno: Hermes → texto en vivo → voz → gestos
│   ├── speech.py          # notas de voz y modo conversación (decide si responder)
│   ├── voice.py           # Piper (TTS), Whisper (STT), limpieza de texto para voz
│   ├── vision.py          # describe fotos y las descarta
│   ├── mood.py            # etiquetas de ánimo y gestos ([alegria], [saludar]…)
│   ├── monitor.py         # convierte herramientas de Hermes en vistas de "terminal"
│   ├── conversations.py   # listado, historial, borrar, retomar charlas de Telegram
│   ├── system.py          # panel Sistema: estado, jobs, config, velocidad, reinicio
│   └── runtime.py         # estado compartido, dispositivos conectados, salud
├── public/                # frontend estático
│   ├── index.html, manifest.webmanifest, ca.html
│   ├── css/app.css
│   ├── img/               # imagen del avatar, íconos
│   └── js/
│       ├── main.js        # la app: WebSocket, chat, menú, conversaciones, sistema
│       ├── audio.js       # reproducir voz, grabar, forma de la boca
│       ├── conversation.js# modo conversación: detector de voz continuo
│       ├── avatar.js      # avatar fotográfico WebGL (+ selector de estilos)
│       ├── avatar-lite.js # modo ahorro: ojitos / onda / núcleo
│       ├── avatar-svg.js  # respaldo vectorial si no hay WebGL
│       ├── camera.js      # cámara en vivo y capturas
│       ├── monitor.js     # pestaña terminal
│       ├── gallery.js     # ventanas de imágenes/videos
│       └── markdown.js    # markdown seguro
├── scripts/               # make-certs.sh, restart.sh, unidad systemd
├── tests/                 # pytest, con Hermes simulado
├── certs/                 # certificados (no se versionan)
├── voices/                # modelo de voz de Piper (.onnx + .json)
└── data/                  # contraseña, sesiones, estado (no se versiona, permisos 600)
```

### Instalación

```bash
git clone <tu-repo> ~/hmi && cd ~/hmi
python3 -m venv .venv
.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cpu   # para Whisper local, sin CUDA
.venv/bin/pip install -r requirements.txt
sudo apt install ffmpeg
```

`requirements.txt`:

```
fastapi>=0.115
uvicorn[standard]>=0.30
httpx>=0.27
pyyaml>=6
piper-tts>=1.3
openai-whisper>=20240930
```

### Voz (Piper)

Bajá una voz en español de Piper (archivos `.onnx` + `.onnx.json`, ej. `es_MX-…-high`) y apuntala con `HMI_PIPER_VOICE`. Se puede entrenar/afinar una voz propia, pero no hace falta.

### Configuración (variables de entorno)

| Variable | Por defecto | Qué es |
|---|---|---|
| `HMI_HOST` / `HMI_PORT` | `0.0.0.0` / `8200` | Dónde escucha |
| `HMI_TLS` | `1` | HTTPS propio. `0` si va detrás de nginx |
| `HMI_TRUSTED_PROXIES` | vacío | IP del proxy (ej. `127.0.0.1`) para confiar en `X-Forwarded-*` |
| `HMI_CERT` / `HMI_KEY` | `certs/server.crt/.key` | Certificado |
| `HMI_DATA` | `data/` | Datos de la HMI |
| `HERMES_URL` | `http://127.0.0.1:8642` | API de Hermes |
| `HERMES_API_KEY` | se lee de `~/.hermes/.env` | Clave de la API de Hermes |
| `HMI_STT_URL` | (tu servidor Whisper) | Transcripción remota |
| `HMI_PIPER_VOICE` | `voices/….onnx` | Voz |
| `HMI_VISION_URL/_MODEL/_KEY` | se lee de `auxiliary.vision` | Modelo de visión |
| `HMI_CONTEXT_WINDOW` | `120064` | Para mostrar el % de contexto usado |

### Contraseña

```bash
.venv/bin/python server.py set-password     # pide la contraseña; revoca todas las sesiones
```

---

## 7. Paso 4: HTTPS y certificados

**Sin HTTPS el navegador no da micrófono ni cámara.** Y en el iPhone el certificado tiene que ser de confianza. La solución: una **CA propia** que instalás una vez en cada dispositivo.

`scripts/make-certs.sh` hace:

1. Crea una CA (`certs/ca.crt` + `ca.key`) **restringida con nameConstraints** a `.lan`, `.local`, `localhost` e IPs privadas. Así, aunque alguien robara la clave de la CA, no podría falsificar sitios de internet.
2. Firma el certificado del servidor con:
   - SAN con todos los nombres e IPs por los que vas a entrar,
   - validez ≤ 825 días (iOS rechaza más),
   - `extendedKeyUsage=serverAuth` (iOS lo exige).

```bash
scripts/make-certs.sh server "DNS:miservidor.lan,DNS:miservidor.local,DNS:localhost,IP:192.168.1.10,IP:127.0.0.1"
```

La HMI sirve `/ca.crt` y una página `/ca.html` con instrucciones, enlazada desde el login.

**Opcional, nginx delante**: si ya tenés nginx con tu certificado, poné la HMI en `HMI_TLS=0`, `HMI_HOST=127.0.0.1`, `HMI_TRUSTED_PROXIES=127.0.0.1` y:

```nginx
map $http_upgrade $connection_upgrade { default upgrade; '' close; }
server {
    listen 443 ssl; http2 on;
    server_name asistente.miservidor.lan;
    ssl_certificate     /ruta/server.crt;
    ssl_certificate_key /ruta/server.key;
    client_max_body_size 16m;                      # audio e imágenes
    location / {
        proxy_pass http://127.0.0.1:8200;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;   # reemplaza, no agrega
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_buffering off;                       # streaming sin demoras
        proxy_read_timeout 1h; proxy_send_timeout 1h;   # WebSocket largos
    }
}
```

---

## 8. Paso 5: servicio systemd

`~/.config/systemd/user/asistente-hmi.service`:

```ini
[Unit]
Description=HMI del asistente (web + WebSocket)
After=network-online.target hermes-gateway.service

[Service]
WorkingDirectory=%h/hmi
ExecStart=%h/hmi/.venv/bin/python server.py
Environment=HMI_PIPER_VOICE=%h/hmi/voices/mi-voz.onnx
Restart=on-failure
RestartSec=3
NoNewPrivileges=yes
PrivateTmp=yes

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now asistente-hmi
sudo loginctl enable-linger $USER          # que arranque sin iniciar sesión
journalctl --user -u asistente-hmi -f      # logs
curl -sk https://127.0.0.1:8200/api/health # {"ok":true,"hermes":true,"voice":true,...}
```

Un `scripts/restart.sh` que primero corre lint + tests y recién después reinicia evita tirar el servicio con un error de sintaxis.

---

## 9. Paso 6: instalarla en el celular

**iPhone:**
1. Abrí `https://miservidor.lan:8200/ca.html` en Safari, bajá el certificado e instalá el perfil (Ajustes → General → VPN y gestión de dispositivos).
2. **Importante:** Ajustes → General → Información → Ajustes de confianza de certificados → activá la CA. Sin esto el micrófono y el WebSocket fallan.
3. Entrá a la HMI, iniciá sesión, Compartir → **Agregar a pantalla de inicio**.

**Android:** instalá la CA en Ajustes → Seguridad → Credenciales → Instalar certificado CA, y en Chrome "Instalar app".

Para que el iPhone ocupe toda la pantalla como app:

```html
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
```

y respetar `env(safe-area-inset-top/bottom)` en el CSS (ver problemas comunes).

---

## 10. Cómo funciona por dentro

### Login y sesión
- Contraseña con **scrypt** (n=2¹⁵) en `data/auth.json`.
- Cookie `HttpOnly`, `Secure`, `SameSite=Strict`, 30 días deslizantes. En disco solo se guarda el **SHA-256** del token.
- 5 intentos fallidos por IP → bloqueo de 60 s que se duplica hasta 1 h.

### El WebSocket (`/ws`)
Un solo socket por dispositivo, con reconexión exponencial (máx. 12 s) y ping cada 25 s. Al volver a la app (iPhone la congela en segundo plano) se reanuda el audio y, si el socket no responde en 3 s, se reemplaza.

Mensajes principales:

| Cliente → servidor | Servidor → cliente |
|---|---|
| `hello`, `chat {text}`, `audio {data}`, `voice {data, spoken, during}`, `stop`, `approve`, `speak`, `sessions`, `open_session`, `delete_session`, `delete_inactive`, `system`, `speedtest`, `job`, `restart_gateway` | `ready`, `turn_start`, `delta` (texto en vivo), `cue` (ánimo/gesto), `audio` (frase hablada), `tool` / `tool_detail` (terminal), `approval`, `turn_end` (con métricas), `transcript`, `voice_result`, `health`, `sessions`, `switched`, `error` |

Las fotos van en un **frame binario**: `[4 bytes largo del encabezado][JSON][bytes de la imagen]`. Sin base64: 33 % menos datos.

### Un turno, paso a paso
1. Llega tu mensaje (texto, audio transcripto o foto + texto).
2. Si hay foto: la HMI la manda al modelo de visión, recibe un resumen y **descarta la imagen** (ver abajo).
3. Se le pasa a Hermes por streaming (`/v1/chat/completions`, `stream: true`, header `X-Hermes-Session-Id`), con un **prompt de canal** que le explica que está en una app con voz y avatar: respuestas cortas, puede usar etiquetas de ánimo y gesto, y bloques especiales para mostrar cosas en la terminal.
4. El texto llega en pedacitos (SSE). Un parser en streaming saca las etiquetas (`[alegria]`, `[saludar]`, aunque vengan partidas entre dos pedazos) y las convierte en `cue` para el avatar.
5. El texto limpio se corta en frases. La **primera frase** se sintetiza con Piper apenas termina (≥ 4 caracteres) para que empiece a hablar enseguida. Las siguientes se agrupan (≥ 24 caracteres). Cada audio lleva marcas para que los gestos coincidan con la voz.
6. Si Hermes usa herramientas, llegan eventos `tool.progress` → la pestaña Terminal muestra el comando y su salida (con secretos ocultos).
7. Si Hermes pide aprobación para un comando peligroso, aparece un diálogo (una vez / esta sesión / siempre / no).
8. Al final, `turn_end` con el texto completo, el ánimo final y métricas: tiempo al primer token y tokens/segundo.

### Texto para voz
Antes de pasar a Piper: se quitan markdown, URLs, emojis, bloques de código y etiquetas. Los números y símbolos comunes se dejan en forma pronunciable.

### Boca sincronizada
Piper no da fonemas, así que la forma de la boca se **estima del espectro del audio** mientras suena: energía en bandas (200–600, 600–1100, 1100–1700, 1700–3400, 4000–9000 Hz) → abierta (A), ancha (E/I), redonda (O/U), dientes (S/CH). Más el volumen para la apertura.

---

## 11. Funciones, una por una

### Modo conversación (manos libres)
- El micrófono se abre **una vez** y queda abierto hasta "Terminar", ocultar la app o 3 minutos de silencio.
- Detector de voz continuo en el navegador: banda 300–3400 Hz, piso de ruido adaptativo, umbral más alto mientras el asistente habla (para no confundir su voz con la tuya).
- Graba en tramos para no perder el comienzo de la frase.
- Si hablás mientras el asistente habla, su volumen baja al 20 % al instante. El servidor transcribe y decide:
  - `ignore`: era eco o ruido → vuelve el volumen.
  - `stop`: dijiste "pará", "esperá" → se calla.
  - `reply`: le hablaste → se calla y responde lo nuevo.
- Usa `navigator.audioSession` en iPhone (Safari 17+) para que suene por el parlante y con el teléfono en silencio.
- Wake Lock para que la pantalla no se apague.

### Avatar y estilos (ahorro de batería)
En el menú, "Estilo":
- **Completa**: foto real animada en WebGL. Todo pasa en el *fragment shader* deformando la foto: parpadeo, mirada, boca con labios y dientes, cejas, giro de cabeza, color del ánimo en ojos/núcleos, escaneo, glitch. Las coordenadas de ojos/boca se miden a mano sobre la imagen.
- **Ojitos + onda / Ojitos / Onda / Núcleo**: canvas 2D liviano. ~30 cuadros/s solo cuando hay movimiento (habla, escucha, parpadeo, gesto); quieto, ~6–8 cuadros/s. En este modo también se apagan las animaciones CSS del fondo.
- 7 ánimos (neutral, alegría, cariño, tristeza, cansancio, enojo, sorpresa) y ~16 gestos (saludar, saltar, asentir, guiñar…), que el LLM elige con etiquetas como `[alegria]` o `[saludar]`.
- Se guarda por dispositivo (localStorage).

### Fotos: el asistente mira una vez y se queda con el resumen
- Botón de cámara: la cámara trasera queda en una ventanita sobre el avatar (arrastrable a cualquier esquina). Con la cámara abierta, cada mensaje lleva una captura.
- Botón de galería en el campo de texto: elegís una foto, se achica en el teléfono y va con el próximo mensaje.
- El teléfono reduce a **1280 px JPEG calidad 0,85** antes de mandar (bajar a 768 casi no acelera: lo que tarda es escribir la descripción).
- El servidor manda la foto al modelo de visión con un prompt: "describí en ≤ 120 palabras, en texto corrido, todo lo relevante; esto es lo único que va a quedar de la foto", más tu pregunta.
- A Hermes **solo le llega texto**:
  ```
  [Foto de la cámara: descripción automática, la imagen no se guarda]
  …resumen…
  [/Foto]

  ¿qué es esto?
  ```
- La imagen solo vive en memoria y se descarta. Nada en disco, nada en el caché de Hermes. El asistente puede recordar *de qué se trataba* la foto (el resumen queda en la conversación), pero no puede volver a mirarla.
- En el chat, debajo del mensaje, un desplegable "Lo que vio" muestra el resumen.

¿Por qué así y no mandarle la imagen a Hermes? Si el modelo principal no tiene visión, Hermes vuelve a describir las últimas imágenes **en cada turno** (lento) y las guarda 24 h en su caché, con la retención fija en su código.

### Voz (Piper)
- Menú → "Voz": las voces instaladas, cada una con ▶ para escucharla y "Usar" para elegirla (vale para todos tus dispositivos y suena una muestra al elegirla).
- Debajo, las voces oficiales de Piper en tu idioma que todavía no tenés: ▶ reproduce la muestra oficial y "Descargar" la baja del repositorio oficial, verificada, con barra de progreso.
- En español hay 8: México (claude, ald), Argentina (daniela), España (davefx, sharvard hombre/mujer, carlfm, dos mls). Pesan de 28 a 114 MB.

### Conversaciones
La línea fina sobre el campo de texto muestra cuánto de la ventana del modelo ocupa la conversación (se mide con lo que Hermes tiene guardado; el `usage` de un turno no sirve porque suma todas sus llamadas). Hermes la resume solo cerca del límite. **Resumir y seguir** (en el cajón, o tocando dos veces la línea) abre una conversación nueva con un resumen de la actual como contexto.
- Cajón lateral con dos pestañas: **las de la app** y **Telegram y otros canales**.
- Buscar, renombrar, borrar, y en las de Telegram: **ver** (solo lectura) o **retomar acá** (abre una nueva con un resumen de los últimos mensajes como contexto oculto).
- **"Borrar las N que no están en uso"**: limpia todas menos la actual (en la app) o menos la charla activa de cada canal (Telegram). Lo decide el servidor, no la lista del cliente, y pide un segundo toque para confirmar.
- Hermes pone título solo a cada conversación después del primer intercambio.

### Terminal (monitor de herramientas)
Muestra por turno lo que hace el agente: comandos y salida, búsquedas web, páginas visitadas, archivos leídos/escritos, imágenes. Los secretos (claves, tokens) se enmascaran antes de mostrar. Se puede abrir a pantalla completa. El agente además puede mandar bloques ```` ```monitor ```` con markdown para "mostrarte" algo ahí.

### Memoria (constelación 3D)
Menú → "Memoria de Aurora". La memoria del agente como un mapa 3D que se gira con el dedo y se acerca pellizcando:
- **Núcleo** (dorado): las entradas de `MEMORY.md` y `USER.md`, lo que el agente tiene siempre presente.
- **Recuerdos** (un color por categoría): la memoria larga del plugin LanceDB de Hermes.
- Lo que está **cerca** se parece en significado; las líneas unen los recuerdos más parecidos. Tocar un punto muestra el recuerdo completo, de dónde salió y sus relacionados.
- **Buscar** ilumina lo que el agente encontraría con esas palabras, aunque no coincidan textualmente ("billetera" encuentra "wallet").
- **Conversar sobre esto**: en la tarjeta de un recuerdo, abre una conversación nueva en la que el agente ya tiene ese recuerdo (y sus relacionados) como contexto: escribile o hablale y arranca desde ahí.
- **Olvidar**: en la tarjeta, "Olvidar" borra el recuerdo de donde esté (MEMORY.md, USER.md o LanceDB) y ofrece borrar también los fragmentos de charlas guardados donde aparece. Pide confirmación, deja "Deshacer" unos segundos y todo queda 30 días en la **papelera** (ícono 🗑 junto a los contadores) para restaurarlo. Las entradas de los .md se quitan con el mismo bloqueo que usa Hermes y solo si están idénticas a las que viste. El historial de conversaciones de Hermes es aparte (se borra desde Conversaciones).
- **En vivo**: cuando el agente usa su memoria en plena charla, los recuerdos que consultó se encienden y aparece "✦ Recordó «…»".
- Es solo lectura y funciona sin internet: Three.js está incluido en la app y los embeddings los calcula un servicio local (el mismo que usa LanceDB). Requiere que Hermes use el plugin LanceDB; sin él se ve solo el núcleo.

### Archivos que adjunta el agente
Cuando el agente produce un archivo (una captura de pantalla, un audio, un PDF…) Hermes lo anuncia con una línea `MEDIA:/ruta`. La app no muestra esa ruta: muestra el archivo debajo del mensaje (imagen que se agranda al tocarla, reproductor de audio o video, "Abrir PDF", "Ver texto" o "Descargar"), y la voz no la lee. Solo se sirven archivos que el agente adjuntó, debajo de la carpeta personal o /tmp, de hasta 50 MB, con un enlace propio que vence; nunca claves, credenciales, `.env`, wallets ni datos privados de la app, aunque el agente los adjunte.

### Equipo (subagentes)
Menú → "Equipo de Aurora". Aurora puede tener subagentes: perfiles de Hermes con su propio rol, memoria y carpeta (`~/equipo/<nombre>`) que trabajan tareas del tablero kanban de Hermes, una a la vez.
- **Ver**: cada subagente con su rol, modelo y en qué está; las tareas recientes con qué se pidió, qué entregó, errores y comentarios.
- **Dar de alta**: nombre + rol (desarrollador con OpenCode, investigador, redactor o personalizado); la descripción y la personalidad se pueden editar. Empieza sin memoria propia (no hereda la de Aurora).
- **Asignar tarea**: título, qué tiene que hacer y, opcional, con qué modelo de OpenCode. El despachador de Hermes la toma en menos de un minuto.
- **Revisar**: aprobar o pedir cambios (tareas en revisión), desbloquear, comentar, archivar; sobre una tarea hecha, "Pedir cambios" crea una tarea de seguimiento.
- **Dar de baja**: se borra su memoria y sus conversaciones; antes se guarda una copia completa 30 días en la papelera del equipo (y su carpeta, si se elige), desde donde se puede restaurar.
- **OpenCode**: modelo por defecto y prueba de modelos.
- A Aurora también se le puede pedir todo esto por chat: usa los mismos comandos de Hermes.
- **Cómo trabajan por dentro** (OpenCode con `equipo programar` y `equipo revisar`, por turnos, memoria de trabajo, poderes de cada agente, bucles, entorno aislado en Docker y el firewall): [EQUIPO.md](EQUIPO.md).
- **Reunión del equipo**: Equipo → "Hacer una reunión" (o "Reunión sobre este proyecto" en un proyecto). El agente principal la abre, cada subagente cuenta qué hizo y en qué se trabó, propone hasta 2 ideas (sin repetir las de otros) y después todos puntúan de 1 a 5 las propuestas de los demás. Se escucha: cada uno habla con su voz, y las frases aparecen cuando suenan. Al final quedan las propuestas ordenadas por puntaje, con los votos y el porqué de cada uno: **Aprobar** crea la tarea (podés cambiar quién la hace) y **Descartar** la saca. De cada reunión queda una **minuta** (no la charla): qué contó cada uno, qué tareas se repasaron y qué decidiste con cada propuesta. La siguiente reunión del mismo tema sigue desde ahí: cada agente cuenta solo lo nuevo, no se vuelve a proponer lo descartado y lo que quedó sin decidir aparece en Propuestas para resolverlo. Las minutas se ven al preparar la reunión, y se pueden olvidar. 
- **Rumbo del proyecto** (Ajustes del proyecto): objetivo, prioridades, qué no hacer y cuándo está terminado. Vive en el `AGENTS.md` del proyecto, que los agentes leen y no pueden tocar: orienta cada tarea y cada reunión. Se puede escribir o contárselo a Aurora con tus palabras (o voz) para que lo ordene. Lo más cómodo es charlarlo: al crear un proyecto Aurora te pregunta los límites, y si le decís "los límites ahora son…" o "quiero reuniones de lunes a viernes a las 9", lo guarda ella (se deshace pidiéndoselo); nunca lo cambia por su cuenta. Cada cambio queda en la historia ("Cómo fue cambiando"), con su motivo. Las reuniones automáticas piden que el rumbo tenga al menos "Fuera de alcance" o "Terminado cuando".
- **Reuniones automáticas** (Ajustes del proyecto): horarios y días; a esa hora, si no hay tareas trabajando, el equipo se reúne solo, sin voz, y si está ocupado espera a que se libere. Si nada cambió desde la última, se saltea. Las mejores propuestas (por defecto las 3 con puntaje 3,5 o más, hasta 6 tareas por día) se convierten en tareas; el resto queda para que lo decidas. Con dos reuniones seguidas sin nada nuevo, el proyecto queda en reposo hasta que algo cambie. Tiene tres pestañas: **Sala** (un cuadro por agente, como una videollamada: el que habla se ilumina con su voz y abajo van los subtítulos), **Transcripción** y **Propuestas**. En la reunión los agentes no usan herramientas ni sesiones de Hermes (hablan directo con el modelo principal) y nada queda guardado: al terminarla, o si se reinicia la HMI, se olvida.

### Panel Sistema
- **Estado de Hermes**: ok/caído, gateway, plataformas conectadas (Telegram, API), modelo, disco, versión. Se refresca cada 15 s.
- **Reiniciar gateway** (con confirmación, nunca en medio de una respuesta): `systemctl --user restart hermes-gateway.service`.
- **Velocidad de los modelos**: botón "Medir" que manda un prompt fijo directo al modelo y mide tiempo al primer token y tokens/s.
- **Tareas programadas**: lista de jobs de Hermes con próxima/última ejecución y botones ejecutar ahora / pausar / reanudar.
- **Configuración de Hermes**: el `config.yaml` en solo lectura, con todo valor cuyo nombre contenga key/token/secret/passw/credential/auth reemplazado por `•••`.
- Debajo de cada respuesta: "0,9 s · 90 tok/s" (o el tiempo total si usó herramientas, porque ahí los tok/s no significan nada).

### Menú que no tapa el avatar
En el teléfono el menú es una hoja a **media altura** que empieza justo debajo del avatar, así ves los cambios de ánimo/estilo mientras tocás. Manija para agrandar, ✕ para cerrar, arrastrar hacia abajo cierra. En escritorio es un panel lateral.

### Modo zen y campo de texto
- **Modo zen** (ícono de globo de texto arriba): oculta el avatar y deja la conversación, la terminal (pestaña TERMINAL en el teléfono, a la izquierda en escritorio) y los controles para hablar o escribir. Se recuerda en cada dispositivo; el avatar deja de animarse mientras tanto (ahorra batería). El mismo botón la vuelve a mostrar.
- **Escribir**: Enter hace un salto de línea; se envía con el botón (en teclado físico, Ctrl/⌘ + Enter). El campo crece con el texto hasta ~40% de la pantalla y, con textos largos, ⤢ lo agranda para leer y editar cómodo lo que pegaste.
- Hasta 12.000 caracteres por mensaje (`HMI_MAX_TEXT`); cerca del límite aparece un contador y, si pegás algo más largo, avisa que se cortó.
- Lo que estás escribiendo se guarda como borrador: no se pierde si se recarga la página o se cierra la app.

### Escritorio
≥ 900 px: avatar y terminal a la izquierda, chat a la derecha, sin pestañas. Modo "pantalla completa" del avatar (Fullscreen API donde existe).

---

## 12. Seguridad

- **Hermes solo en 127.0.0.1.** Nunca lo expongas: tiene terminal y acceso a archivos.
- **CSP estricta**: nada de scripts ni estilos inline (todo en archivos). Cualquier `style=""` o `onclick=""` queda bloqueado, a propósito.
- **CSRF**: todo POST exige `Origin` igual a `https://<Host>`. El WebSocket valida el Origin y la cookie (y la revalida en cada mensaje; cierra con 4401/4403).
- `Permissions-Policy`: `camera=(self)`, `microphone=(self)` (si ponés `camera=()` el navegador niega la cámara sin preguntar).
- Detrás de un proxy, confiar en `X-Forwarded-For` **solo** si viene de la IP del proxy; en nginx, *reemplazarlo* (no agregar) para que el cliente no lo pueda falsificar.
- `data/` y `certs/*.key` con permisos 600 y **fuera de git** (`.gitignore` desde el primer commit).
- El panel de configuración oculta secretos; las referencias `${VAR}` se ven tal cual (no son secretos).
- Comandos peligrosos del agente pasan por aprobación explícita.
- Para acceso desde afuera de casa: **VPN** (Tailscale/WireGuard), no abrir puertos.

---

## 13. Operación diaria

```bash
systemctl --user status asistente-hmi
journalctl --user -u asistente-hmi -f
scripts/restart.sh            # lint + tests + reinicio + salud (-y para no preguntar)
.venv/bin/python -m pytest -q # tests (Hermes simulado, no toca nada real)
```

- Los cambios en `public/` (HTML/CSS/JS) se ven sin reiniciar (se sirven con `Cache-Control: no-cache`). En el iPhone, cerrá la app del todo y abrila.
- Los cambios en Python requieren reinicio. **Reiniciar corta los WebSocket y cualquier respuesta en curso**: avisá si hay alguien usándola (`ss -Htn state established '( sport = :8200 )'`).
- No edites `data/*.json` con el servicio corriendo.
- Para probar sin tocar producción: copiá `data/` a una carpeta temporal y levantá otra instancia con `HMI_DATA=/tmp/prueba HMI_PORT=8299 .venv/bin/python server.py`. Ojo: comparte el mismo Hermes, así que borrar conversaciones ahí las borra de verdad.
- Pruebas visuales: Chromium headless por el protocolo DevTools (CDP), con una cookie de prueba y viewport de iPhone (390×844), sacando capturas de cada pantalla.

---

## 14. Problemas comunes y soluciones

| Síntoma | Causa | Solución |
|---|---|---|
| El micrófono o la cámara no piden permiso | No es HTTPS de confianza | Instalar la CA y, en iPhone, activarla en "Ajustes de confianza de certificados" |
| iPhone: el certificado no se acepta | Validez > 825 días o falta `serverAuth`/SAN | Regenerar con `make-certs.sh` |
| iPhone: franja vacía abajo en la app instalada | `visualViewport.height` viene más chico que la pantalla en modo app | Sin teclado, `.app` con `position: fixed; top: 0; bottom: 0`. Medir con `visualViewport` solo cuando el teclado está abierto |
| iPhone: con el teclado abierto se esconde el campo de texto | iOS no achica la página con el teclado | Ajustar la altura de la app a `visualViewport.height` + `offsetTop` mientras hay un campo enfocado, y `scrollTo(0,0)` al cerrar |
| iPhone: no suena la voz | El AudioContext se creó antes de un toque | Crearlo en el primer `pointerdown`; `navigator.audioSession.type = "playback"` |
| iPhone: tras volver a la app no responde | iOS congeló el WebSocket | En `visibilitychange`/`pageshow`: ping; si no contesta en 3 s, reconectar |
| "Transcribiendo…" para siempre | El STT local tiró una excepción no atrapada | Toda falla de STT debe responder un error al cliente, nunca colgar |
| El STT remoto lento demora todo | Timeout alto antes del respaldo | Timeout 15 s, conexión 3 s, después Whisper local |
| "not_found" al chatear con Hermes | Hermes ≥ 0.23 exige que la sesión exista | `POST /api/sessions` antes; si fue borrada, crear una con id nuevo |
| Fotos: "No pude ver la foto" | El modelo de visión no está cargado (LM Studio sin VRAM) | Liberar la GPU / "keep loaded"; probar con el botón "Medir" del panel Sistema |
| Fotos lentas y Hermes guarda imágenes | Hermes re-describe imágenes cada turno | Describir en la HMI y mandar solo texto (sección 11) |
| La cámara deja un hueco negro sobre el avatar WebGL | Un `<video>` encima de un canvas WebGL | Dibujar el video en un `<canvas>` con `requestVideoFrameCallback`, el `<video>` invisible |
| Brillo con manchas oscuras en los ojitos | `destination-out` recorta también el glow | Dibujar los ojos en un canvas aparte y aplicar el brillo al copiarlos |
| LM Studio da 400 en streaming | No acepta `stream_options` | Reintentar sin `stream_options` |
| Borré la conversación pero recuerda cosas | La memoria es aparte | Editar `~/.hermes/memories/MEMORY.md` / `USER.md` o pedirle que lo olvide |

---

## 15. Ideas para seguir

- **Avisos en el celular (Web Push)**: avisar cuando termina una tarea programada o una respuesta larga con la app cerrada. Funciona en iPhone con iOS 16.4+ **solo si la app está instalada en la pantalla de inicio**, y el permiso se pide desde un toque del usuario. Se necesita: claves VAPID, un *service worker*, guardar las suscripciones y `pywebpush` en el servidor (que necesita salida a internet hacia el servicio de push de Apple/Google).
- Dejar Telegram: que las tareas programadas entreguen a la app en lugar de a Telegram.
- Ver y editar la memoria de Hermes desde el panel Sistema.
- Partir `main.js` en módulos más chicos.

---

*Hecho con Hermes Agent, FastAPI, Piper, Whisper y modelos abiertos corriendo en casa.*
