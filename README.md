# HMI — interfaz humano-máquina para Hermes Agent

App web (PWA) para hablar con un agente de IA que corre **en tu propia red**: chat por texto y voz, avatar animado, fotos desde la cámara, un equipo de subagentes que trabaja sobre proyectos y un mapa 3D en vivo de lo que está pasando. Los modelos, la voz y los datos se quedan en tus máquinas.

La HMI es un canal más de [Hermes Agent](https://github.com/NousResearch/hermes-agent): Hermes pone el cerebro (sesiones, herramientas, memoria, tareas, Telegram) y la HMI pone la cara, la voz y los paneles. El nombre del agente principal se toma del perfil de Hermes (`display_name`); si no tiene, el agente lo acuerda con vos en la charla.

> Documentación larga: [GUIA.md](GUIA.md) (armado paso a paso), [EQUIPO.md](EQUIPO.md) (cómo trabajan los subagentes, OpenCode, la memoria de trabajo y el entorno aislado), [INSTALAR-CON-IA.md](INSTALAR-CON-IA.md) (instalación guiada para que la haga un agente de IA), [TECNICO.md](TECNICO.md) (especificación para reconstruirlo) y [memorias/](memorias/README.md) (notas de trabajo, arquitectura, protocolo WebSocket, bitácora).

---

## Qué tiene

| Sección | Qué hace |
|---|---|
| **Chat** | Texto y voz (nota de voz o modo conversación manos libres), respuestas en markdown, avatar con ánimos y sincronía de labios, fotos desde la cámara o la galería. Varios dispositivos ven la misma charla en vivo. |
| **Terminal** | Cada herramienta que usa el agente (comandos, búsquedas, archivos) como una línea plegable, en vivo. |
| **Equipo** | Subagentes (perfiles de Hermes) coordinados por el principal a través del tablero kanban de Hermes: crear agentes, asignar tareas, ver en vivo qué hace cada uno, detener, pausar y reanudar la cola. |
| **Proyectos** | Carpetas de trabajo del equipo (estáticos, Django, Flask, FastAPI) con vista previa por subdominio, flujos automáticos (revisar → corregir → reintentar) y repositorio Git por proyecto (clave de despliegue o token). |
| **Tareas** | La cola del kanban con su estado, la conversación de cada tarea y su historial. |
| **Estado** | Mapa 3D (Three.js) del agente principal, los subagentes, sus tareas y los servicios. Muestra quién trabaja, en qué tarea y con qué paso, hace cuánto se movió, y si quedó quieto, trabado o en bucle. Se puede navegar libremente o seguir automáticamente a los que trabajan. |
| **Memoria** | Constelación 3D de la memoria de Hermes (archivos de memoria + LanceDB), con búsqueda. Solo lectura. |
| **Sistema / Voz** | Estado de Hermes y de los modelos, tareas programadas, prueba de velocidad, catálogo de voces de Piper. |

### Control del equipo

Los modelos locales a veces se pierden. La HMI vigila a cada subagente:

- **Bucles:** la misma acción repetida (aviso a las 5, corte a las 8) o la misma secuencia de 2 a 6 comandos en círculo (aviso a las 3 vueltas, corte a las 5). Si el trabajo ya estaba hecho, la tarea vuelve a la cola una vez con la indicación de cerrarla.
- **Trabados:** tareas sin actividad por varios minutos o cuyo proceso ya no existe.
- **Programación con OpenCode:** los subagentes programan a través de `equipo programar`, un puente que corre OpenCode, mira qué cambió, verifica (tests, sintaxis) y les dice cuál es el siguiente paso. Las revisiones y auditorías van por `equipo revisar` (OpenCode en solo lectura).
- **Memoria de trabajo y poderes:** sliders por modelo para el contexto de los subagentes y de OpenCode, con estadísticas de cómo anduvieron las tareas; y en la ficha de cada agente, qué skills y herramientas tiene y cuánto le ocupan.
- **Cualquier servidor de modelos:** llama.cpp, Ollama, LM Studio, MLX o cualquier API compatible con OpenAI (también en la nube), varios a la vez; cada uno con su contexto y sus sesiones.
- **Entorno aislado:** el código de los proyectos (OpenCode, la terminal de los subagentes, las vistas previas) corre en contenedores Docker sin acceso a la máquina ni a la red local.

Todo esto, explicado en detalle: [EQUIPO.md](EQUIPO.md).

---

## Arquitectura

```
 Celular / PC (PWA)
   │  HTTPS + WebSocket
   ▼
 HMI  (Python 3.11+, FastAPI + Uvicorn; frontend en JS sin build)
   ├─ Hermes Agent API (127.0.0.1)  ─ LLM local con API compatible OpenAI (llama.cpp, LM Studio, Ollama…)
   ├─ Kanban, perfiles y sesiones de Hermes (solo lectura, salvo por la CLI de Hermes)
   ├─ Piper TTS (en el mismo proceso, CPU)
   ├─ Whisper: servicio remoto compatible OpenAI, con Whisper local de respaldo
   ├─ Modelo de visión (API OpenAI): describe la foto y la imagen se descarta
   └─ OpenCode (opcional): lo usan los subagentes para escribir código
```

- **Hermes no se expone a la red**: escucha en `127.0.0.1` y la HMI es la única puerta, con contraseña.
- **La HMI no guarda conversaciones**: el historial vive en Hermes. En `data/` solo quedan el hash de la contraseña, las sesiones del navegador y el estado de la app.
- **Sin base de datos ni bundler**: módulos ES servidos tal cual; CSP estricta sin `unsafe-inline`.

---

## Requisitos

- Linux con Python 3.11+ y `ffmpeg` (para el Whisper local de respaldo).
- [Hermes Agent](https://github.com/NousResearch/hermes-agent) instalado y con su API server activo en la misma máquina.
- Un LLM con API compatible OpenAI (la máquina con GPU puede ser otra de la red).
- Para el equipo de subagentes: Docker (tu usuario en el grupo `docker`), OpenCode y `sudo` una vez para el firewall del entorno aislado (ver [EQUIPO.md](EQUIPO.md#11-qué-hace-falta-para-instalarlo)).
- Opcional: servicio de transcripción (Whisper), modelo de visión, servicio de embeddings para la memoria, nginx para las vistas previas.

---

## Instalación rápida

```bash
git clone <este-repo> hmi && cd hmi
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt          # + requirements-dev.txt para tests

# 1. Certificados HTTPS (ver abajo)
scripts/make-certs.sh server DNS:miservidor.lan,IP:192.168.1.10

# 2. Contraseña de acceso
.venv/bin/python server.py set-password

# 3. Skills de Hermes (el comando `equipo` para que el agente maneje al equipo)
scripts/install-skills.sh

# 4. Arrancar
.venv/bin/python server.py                          # https://miservidor.lan:8200
```

Para dejarlo como servicio hay una unidad de systemd de usuario de ejemplo en `scripts/`; ajustá rutas y variables a tu instalación. `scripts/restart.sh` reinicia de forma segura: primero corre lint y tests, y si algo falla no reinicia.

---

## Certificados HTTPS

El navegador solo deja usar el micrófono y la cámara sobre HTTPS, así que la HMI trae su propia autoridad certificante local. **Las claves nunca van a git** (`.gitignore` excluye `certs/*.key` y `data/`). En una instalación nueva se generan con:

```bash
scripts/make-certs.sh <nombre> DNS:<host>.lan,IP:<ip-privada>
```

1. **La primera vez crea una CA propia** (`certs/ca.crt` + `certs/ca.key`). Está restringida por *name constraints* a nombres `.lan` / `.local` / `localhost` e IPs privadas, así que aunque se filtre su clave no sirve para hacerse pasar por otros sitios.
2. **Firma el certificado del servidor** (`certs/<nombre>.crt` + `.key`) por 800 días (iOS no acepta más de 825).
3. **Instalás la CA una sola vez en cada dispositivo.** La HMI la ofrece en `/ca.crt`, con instrucciones en `/ca.html`. En iOS hay que activarla además en *Ajustes → General → Información → Confianza de certificados*.

Para renovar el certificado del servidor alcanza con volver a correr el script donde está `ca.key`; los dispositivos no necesitan nada nuevo. Si se pierde `ca.key`, el script crea una CA nueva y hay que volver a instalarla en cada dispositivo.

Detrás de un proxy (nginx) la HMI puede ir en HTTP local: `HMI_TLS=0`, `HMI_HOST=127.0.0.1`, `HMI_TRUSTED_PROXIES=127.0.0.1`.

---

## Configuración

Todo se configura con variables de entorno `HMI_*` (ver `hmi/config.py`). Lo que Hermes ya sabe (visión, embeddings, clave de su API) se lee de su configuración si no se indica otra cosa.

| Variable | Para qué | Por defecto |
|---|---|---|
| `HMI_HOST` / `HMI_PORT` | Dónde escucha | `0.0.0.0` / `8200` |
| `HMI_TLS`, `HMI_CERT`, `HMI_KEY` | HTTPS propio y sus archivos | `1`, `certs/server.crt`, `certs/server.key` |
| `HMI_TRUSTED_PROXIES` | IPs de proxies de confianza (`X-Forwarded-*`) | vacío |
| `HMI_DATA` | Carpeta de datos (contraseña, sesiones, estado) | `data/` |
| `HERMES_URL` | API de Hermes | `http://127.0.0.1:8642` |
| `HMI_HERMES_HOME` | El Hermes de la HMI (perfiles, kanban, memoria). Nunca es, por defecto, el `~/.hermes` personal de la máquina | `~/.local/share/hmi/hermes` |
| `HMI_HERMES_BIN` | El ejecutable `hermes` a usar | el del `PATH` |
| `HMI_STT_URL`, `HMI_STT_LANGUAGE` | Servicio de transcripción e idioma | — , `es` |
| `HMI_PIPER_VOICE`, `HMI_VOICES`, `HMI_VOICE_LANGS` | Voz de Piper, carpeta de voces e idiomas del catálogo | `voices/` |
| `HMI_VISION_URL` / `_MODEL` / `_KEY` | Modelo de visión | el de Hermes |
| `HMI_EMBEDDINGS_URL` / `_MODEL` / `_KEY` | Embeddings para buscar en la memoria | los de Hermes |
| `HMI_PREVIEW_DOMAIN`, `HMI_PREVIEW_PORT`, `HMI_PREVIEW_APP_PORTS` | Vistas previas de proyectos por subdominio | — |
| `HMI_SESSION_DAYS`, `HMI_MAX_TEXT`, `HMI_CONTEXT_WINDOW` | Duración de sesión, largo de mensaje, contexto del modelo | `30`, `12000`, … |
| `HMI_SANDBOX` | Entorno aislado del equipo: `docker` u `off` (solo para tests: sin él, el código corre en la máquina) | `docker` |
| `HMI_SANDBOX_IMAGE`, `HMI_SANDBOX_NETWORK`, `HMI_SANDBOX_STATE` | Imagen, red interna y carpeta de estado del entorno aislado | `hmi-sandbox:1`, `hmi-sandbox`, `~/.local/share/hmi-sandbox` |

---

## El equipo desde la terminal

`scripts/equipo` es la CLI que usa el agente principal (vía la skill `equipo` de Hermes) y que también podés usar vos:

```bash
scripts/equipo parte                         # en qué anda cada uno
scripts/equipo tarea dev --titulo "…" --pedido "…"   # asignar
scripts/equipo detener t_xxxx --motivo "…"   # frenar a un agente
scripts/equipo memoria                       # memoria de trabajo (contexto) y estadísticas
scripts/equipo poderes dev                   # skills y herramientas de un subagente
scripts/equipo pausar --todas                # pausar la cola (reanudar con `reanudar`)
scripts/equipo nombre "Nombre"               # nombre del agente principal
scripts/equipo --help
```

---

## Desarrollo

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q          # tests con Hermes simulado
.venv/bin/python -m pyflakes hmi tests
```

- Idioma de la interfaz, los mensajes y los comentarios: español rioplatense con voseo. Commits en inglés.
- Frontend sin dependencias de build: Three.js va copiado en `public/vendor/three/` (`scripts/build-three.sh` lo actualiza y verifica).
- Nada personal en el código: nombres, hosts y credenciales van por variables de entorno o por la configuración de Hermes.

### Estructura

```
server.py            arranque (serve | set-password)
hmi/                 backend: app.py (HTTP + WebSocket), hermes.py, turn.py, voice.py, vision.py,
                     team*.py (equipo y kanban), projects.py, flows.py, pulse.py (mapa Estado),
                     live.py (ver en vivo y bucles), opencode_bridge.py, sandbox.py (contenedores),
                     context_limits.py + context_stats.py (memoria de trabajo), powers.py (poderes), memory.py…
public/              index.html, css/, js/ (un módulo por pantalla), vendor/three/
hermes/skills/       skills que se instalan en Hermes (scripts/install-skills.sh)
scripts/             certificados, reinicio seguro, CLI del equipo, systemd
deploy/              nginx para las vistas previas de proyectos
sandbox/             entorno aislado: imagen, proxy, firewall, setup.sh
tests/               pytest
memorias/            notas de arquitectura, protocolo, frontend y bitácora
```

---

## Seguridad

- **Acceso:** contraseña con hash, cookies de sesión `HttpOnly` + `Secure` guardadas como hash y límite de intentos de login.
- **Exposición:** Hermes solo en `127.0.0.1`; la HMI es la única puerta.
- **Navegador:** CSP estricta, sin scripts ni estilos inline.
- **Fotos:** se describen con el modelo de visión y se descartan; a Hermes solo le llega el texto.
- **Pantallas en vivo:** los secretos (tokens, claves) se tapan antes de mostrarse.
- **Equipo aislado:** el código de los proyectos corre en contenedores Docker sin privilegios, con salida solo por un proxy y sin poder conectarse a la máquina (firewall). Los subagentes nacen sin las skills privadas del principal. Ver [EQUIPO.md](EQUIPO.md#10-entorno-aislado-docker-y-firewall).
- **Fuera de git:** `data/`, las claves de `certs/` y las voces descargadas.

---

## Licencia

La HMI es software libre con licencia **MIT** (ver [LICENSE](LICENSE)). Usa software de terceros, cada uno con su
licencia: la lista completa, con los textos, está en [THIRD-PARTY-LICENSES.md](THIRD-PARTY-LICENSES.md) y dentro de la
app en Más → Licencias. Casi todo es permisivo (MIT, BSD, Apache, MPL); la excepción es Piper (la voz), GPL-3.0. La
lista se regenera con `.venv/bin/python scripts/licencias.py` cuando cambian las dependencias.

