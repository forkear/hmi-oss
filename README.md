# HMI — interfaz humano-máquina para Hermes Agent

**Español** · [English](docs/en/README.md)

App web (PWA) para hablar con un agente de IA que corre **en tu propia red**: chat por texto y voz, avatar animado, fotos desde la cámara, un equipo de subagentes que trabaja sobre proyectos y un mapa 3D en vivo de lo que está pasando. Los modelos, la voz y los datos se quedan en tus máquinas.

La HMI es un canal más de [Hermes Agent](https://github.com/NousResearch/hermes-agent): Hermes pone el cerebro (sesiones, herramientas, memoria, tareas, Telegram) y la HMI pone la cara, la voz y los paneles. El nombre del agente principal se toma del perfil de Hermes (`display_name`); si no tiene, el agente lo acuerda con vos en la charla.

> Documentación larga: [GUIA.md](GUIA.md) (armado paso a paso), [EQUIPO.md](EQUIPO.md) (cómo trabajan los subagentes, OpenCode, la memoria de trabajo y el entorno aislado), [INSTALAR-CON-IA.md](INSTALAR-CON-IA.md) (instalación guiada para que la haga un agente de IA), [TECNICO.md](TECNICO.md) (especificación para reconstruirlo) y [HOJA-DE-RUTA.md](HOJA-DE-RUTA.md) (lo que viene: probar el instalador en más máquinas, appliance, otras tecnologías). Hay también un documento técnico ilustrado en PDF: [docs/manual/HMI-documento-tecnico.pdf](docs/manual/HMI-documento-tecnico.pdf).

---

## Qué tiene

| Sección | Qué hace |
|---|---|
| **Chat** | Texto y voz (nota de voz o modo conversación manos libres), respuestas en markdown, avatar con ánimos y sincronía de labios, fotos desde la cámara o la galería. Varios dispositivos ven la misma charla en vivo. |
| **Terminal** | Cada herramienta que usa el agente (comandos, búsquedas, archivos) como una línea plegable, en vivo. |
| **Equipo** | Subagentes coordinados por el principal a través del tablero: crear agentes, asignar tareas, ver en vivo qué hace cada uno, detener, pausar y reanudar la cola. Cada tarea la hace OpenCode con la personalidad del agente y la HMI la verifica con pruebas. |
| **Proyectos** | Carpetas de trabajo del equipo (estáticos, Django, Flask, FastAPI) con vista previa por subdominio, flujos automáticos (revisar → corregir → reintentar) y repositorio Git por proyecto (clave de despliegue o token). |
| **Tareas** | La cola del kanban con su estado, la conversación de cada tarea y su historial. |
| **Estado** | Mapa 3D (Three.js) del agente principal, los subagentes, sus tareas y los servicios. Muestra quién trabaja, en qué tarea y con qué paso, hace cuánto se movió, y si quedó quieto, trabado o en bucle. Se puede navegar libremente o seguir automáticamente a los que trabajan. |
| **Memoria** | Lo que recuerda el agente principal (cómo trabaja la empresa, decisiones, notas por persona), en una lista con búsqueda. Se puede olvidar un recuerdo, con papelera de 30 días. |
| **Sistema / Voz** | Si todo funciona, tareas programadas, prueba de velocidad y versiones: actualizar OpenCode y Hermes, con vuelta atrás. Voces de Piper en más de 50 idiomas, un servidor de voz propio o ElevenLabs, y una voz por agente. |

### Control del equipo

Los modelos locales a veces se pierden. La HMI vigila a cada subagente:

- **Bucles:** la misma acción repetida (aviso a las 5, corte a las 8) o la misma secuencia de 2 a 6 comandos en círculo (aviso a las 3 vueltas, corte a las 5). Si el trabajo ya estaba hecho, la tarea vuelve a la cola una vez con la indicación de cerrarla.
- **Trabados:** tareas sin actividad por varios minutos o cuyo proceso ya no existe.
- **Programación con OpenCode, verificada:** los subagentes trabajan con OpenCode directo; la HMI corre cada tarea en un contenedor aislado y la verifica con código (sintaxis, tests y que la app cargue en el navegador sin errores), devolviéndole los errores al agente hasta que quede bien. Las auditorías van en solo lectura. (Los agentes de antes pueden seguir con Hermes + OpenCode.)
- **Servidor MCP:** la fábrica como herramientas para el agente principal, para tus otros asistentes (con una clave por cuenta y los permisos de su rol) y para los agentes de adentro (capturas, mirar imágenes, base de datos).
- **Reuniones que se escuchan después** y se deciden con la voz, y **avisos en el teléfono** (Web Push) aunque la app esté cerrada.
- **Memoria de trabajo y poderes:** sliders por modelo para el contexto de los subagentes y de OpenCode, con estadísticas de cómo anduvieron las tareas; y en la ficha de cada agente, qué skills y herramientas tiene y cuánto le ocupan.
- **Consumo y comparación de modelos:** cuántos tokens gasta cada agente, cada proyecto y cada modelo, con gráficos; qué modelo resuelve mejor las tareas; y cuánto piensa cada agente antes de contestar.
- **Cualquier servidor de modelos:** llama.cpp, Ollama, LM Studio, MLX o cualquier API compatible con OpenAI (también en la nube), varios a la vez; cada uno con su contexto y sus sesiones.
- **En español y en inglés:** la app, el instalador y estas guías. El idioma se elige al instalar, y después cada persona elige el suyo.
- **Entorno aislado:** el código de los proyectos (OpenCode, la terminal de los subagentes, las vistas previas) corre en contenedores Docker sin acceso a la máquina ni a la red local.

Todo esto, explicado en detalle: [EQUIPO.md](EQUIPO.md).

---

## Arquitectura

Todo corre en contenedores (`deploy/compose.yaml`); los modelos, no: son tuyos y la HMI se conecta a ellos.

```
 Celular / PC (PWA)
   │  HTTPS + WebSocket (puerto 8443)
   ▼
 ┌──────────────────────────── stack de la HMI (Docker) ────────────────────────────┐
 │ hmi      la app (FastAPI): charla, equipo, proyectos, reuniones, cuentas         │
 │ hermes   su propio Hermes Agent (versión fija): el agente principal y los         │
 │          subagentes. Nunca el Hermes que tengas para vos.                         │
 │ equipo   atiende el comando `equipo` de los agentes                               │
 │ guard    el único con el Docker de la máquina: solo deja crear contenedores       │
 │          de trabajo aislados (hmi/docker_guard.py)                                │
 │ proxy    la única salida a internet de los contenedores de trabajo               │
 │ postgres bases de datos para los proyectos que las pidan                         │
 └───────────────────────────────────────────────────────────────────────────────────┘
   │  contenedores de trabajo (uno por agente): terminal, OpenCode, tests, vistas previas
   │
   ▼  API compatible con OpenAI (http://IP:puerto/v1)
 Tus servidores de modelos: llama.cpp, Ollama, LM Studio, MLX, la nube… (uno o varios)
```

- **La HMI no instala ni configura servidores de modelos**: usás el que ya tengas (en la misma máquina, en otra
  de la red o en la nube) y le das su dirección. Podés sumar varios: cada agente trabaja en el que le asignes y
  trabajan tantos a la vez como sesiones tengan los servidores (ver [EQUIPO.md](EQUIPO.md#14-modelos-servidores-gratis-y-cuentas)).
- **Varias personas, un mismo agente principal**: cada una con su cuenta, su rol (Dueño, Líder, Desarrollador,
  Observador) y su charla; el agente es uno solo, con una memoria compartida. Los permisos los controla el sistema.
- **Hermes no se expone a la red**: la HMI es la única puerta, con usuario y contraseña.
- **Todo lo tuyo queda en una carpeta** (`~/hmi` por defecto): Hermes, proyectos, datos, certificados.

---

## Requisitos

- **Linux** (Debian, Ubuntu, Fedora, Arch…) o **macOS** (Apple Silicon o Intel). En Windows: WSL2 con Ubuntu.
- **Docker con Compose.** Si no lo tenés, el instalador lo instala (te muestra cada comando y te pregunta): en
  Linux con el gestor de tu distribución; en Mac usa el que haya (Docker Desktop, OrbStack, Colima, Podman,
  Rancher Desktop) o, si no hay ninguno, instala **Colima** (libre) con Homebrew.
- **Un servidor de modelos con API compatible con OpenAI**, que levantás vos (ver arriba).
- Unos 10 GB de disco para las imágenes, más lo que ocupen tus proyectos.

---

## Instalación

```bash
git clone https://github.com/forkear/hmi-oss.git hmi && cd hmi
./instalar
```

El instalador pregunta primero el idioma (español o inglés) y va paso a paso: deja Docker listo, construye las imágenes (la primera vez tarda unos minutos) y abre
un asistente con menús:

1. el nombre del agente principal (Aurora por defecto);
2. la dirección de tu servidor de modelos (la prueba y te deja elegir el modelo);
3. por qué nombres o IPs vas a entrar (para el certificado HTTPS);
4. tu cuenta de Dueño (usuario y contraseña).

Al final arranca todo, corre `./hmictl doctor` y te dice la dirección para abrirla en el teléfono o la compu.
Se puede correr de nuevo cuando quieras: no borra nada.

**El día a día:**

```bash
./hmictl               # todos los comandos y cómo está la HMI
./hmictl estado        # qué está corriendo
./hmictl doctor        # revisa todo y dice cómo arreglar lo que falle
./hmictl logs hermes   # mensajes de un servicio (hmi, hermes, equipo, guard, proxy, postgres)
./hmictl reiniciar     # reinicia el stack
./hmictl actualizar    # trae la versión nueva y reinstala (tus datos quedan)
./hmictl actualizar hermes   # prueba y pone la última versión de Hermes (./hmictl volver hermes la deshace)
./hmictl limpiar       # borra las imágenes viejas de la HMI
```

**Notas por plataforma:**

- **Linux**: el instalador ofrece una regla de firewall (pide `sudo` una vez) para que los contenedores de los
  agentes no vean los servicios de tu máquina. `./hmictl doctor` verifica que esté.
- **Mac**: dejá la carpeta de la HMI dentro de tu carpeta personal (es la que se comparte con los contenedores).
  Si tu servidor de modelos corre en la misma Mac (Ollama, LM Studio, oMLX), su dirección para la HMI es
  `http://host.docker.internal:<puerto>/v1`. Ningún motor de contenedores en Mac puede usar la GPU de Apple: por
  eso el modelo corre afuera, directo en la Mac.
- **Servidor de modelos en otra máquina**: tiene que escuchar en la red (no solo en `127.0.0.1`).

**¿Ya usabas una versión anterior que corría directo en la máquina?** Podés traer tus proyectos y subagentes
(solo copia, nunca toca el origen; la memoria del agente principal no se trae porque suele ser personal):

```bash
docker exec -it hmi-app python -m hmi.importer --desde <carpeta-vieja> --hermes <su-hermes> --a ~/hmi
```

---

## Certificados HTTPS

El navegador solo deja usar el micrófono y la cámara sobre HTTPS, así que la HMI trae su propia autoridad certificante local. **Las claves nunca van a git** (`.gitignore` excluye `certs/*.key` y `data/`). En una instalación nueva se generan con:

```bash
scripts/make-certs.sh <nombre> DNS:<host>.lan,IP:<ip-privada>
```

1. **La primera vez crea una CA propia** (`certs/ca.crt` + `certs/ca.key`). Está restringida por *name constraints* a nombres `.lan` / `.local` / `localhost` e IPs privadas, así que aunque se filtre su clave no sirve para hacerse pasar por otros sitios.
2. **Firma el certificado del servidor** (`certs/<nombre>.crt` + `.key`) por 800 días (iOS no acepta más de 825).
3. **Instalás la CA una sola vez en cada dispositivo.** La HMI la ofrece en `/ca.crt`, con instrucciones en `/ca.html`. En iOS hay que activarla además en *Ajustes → General → Información → Confianza de certificados*.

Con el instalador, todo esto lo hace él (en `~/hmi/certs`). Para renovar el certificado del servidor alcanza con volver a correr el script donde está `ca.key`; los dispositivos no necesitan nada nuevo. Si se pierde `ca.key`, el script crea una CA nueva y hay que volver a instalarla en cada dispositivo.

Detrás de un proxy (nginx) la HMI puede ir en HTTP local: `HMI_TLS=0`, `HMI_HOST=127.0.0.1`, `HMI_TRUSTED_PROXIES=127.0.0.1`.

---

## Configuración

Todo se configura con variables de entorno `HMI_*` (ver `hmi/config.py`). Lo que Hermes ya sabe (visión, embeddings, clave de su API) se lee de su configuración si no se indica otra cosa.

| Variable | Para qué | Por defecto |
|---|---|---|
| `HMI_HOST` / `HMI_PORT` | Dónde escucha | `0.0.0.0` / `8200` |
| `HMI_LANG` | Idioma de la instalación: `es` o `en` (cada cuenta puede elegir otro para la app) | `es` |
| `HMI_TLS`, `HMI_CERT`, `HMI_KEY` | HTTPS propio y sus archivos | `1`, `certs/server.crt`, `certs/server.key` |
| `HMI_TRUSTED_PROXIES` | IPs de proxies de confianza (`X-Forwarded-*`) | vacío |
| `HMI_DATA` | Carpeta de datos (contraseña, sesiones, estado) | `data/` |
| `HERMES_URL` | API de Hermes | `http://127.0.0.1:8642` |
| `HMI_HERMES_HOME` | El Hermes de la HMI (perfiles, kanban, memoria). Nunca es, por defecto, el `~/.hermes` personal de la máquina | `~/.local/share/hmi/hermes` |
| `HMI_HERMES_BIN` | El ejecutable `hermes` a usar | el del `PATH` |
| `HMI_STT_URL`, `HMI_STT_LANGUAGE` | Servicio de transcripción (también se elige en Más → Voz) e idioma | — , `es` |
| `HMI_PIPER_VOICE`, `HMI_VOICES`, `HMI_VOICE_LANGS` | Voz de Piper, carpeta de voces y, para recortar el catálogo, sus idiomas (`es,en`; vacío: todos) | `voices/` |
| `HMI_VISION_URL` / `_MODEL` / `_KEY` | Modelo de visión | el de Hermes |
| `HMI_EMBEDDINGS_URL` / `_MODEL` / `_KEY` | Embeddings para buscar en la memoria | los de Hermes |
| `HMI_PREVIEW_PORTS` (stack) / `HMI_PREVIEW_PUBLIC` | Vistas previas entrando por IP: un puerto por vista previa abierta | `8450-8469` |
| `HMI_PREVIEW_DOMAIN`, `HMI_PREVIEW_PORT`, `HMI_PREVIEW_APP_PORTS` | Vistas previas por subdominio (con dominio propio y nginx) | — |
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

- El código y los comentarios están en español rioplatense; los commits, en inglés. Todo texto que ve una persona va dentro de `T(…)` y con su traducción en `public/js/lang/en.js` o `hmi/lang/en.json`: si falta una, los tests fallan. Las guías en inglés están en `docs/en/`.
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
deploy/              stack Docker (compose), nginx con tu dominio (instalar-nginx.sh)
sandbox/             entorno aislado: imagen, proxy, firewall, setup.sh
tests/               pytest
docs/en/             estas guías en inglés
docs/manual/         documento técnico en PDF, en los dos idiomas, y sus fuentes HTML (build.sh)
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

