# Cómo funciona por dentro

Para quien quiera entender, modificar o colaborar con el código. Cada archivo empieza explicando qué hace y por qué: esta guía dice por dónde empezar.

## Índice

1. [Las piezas](#1-las-piezas)
2. [El código](#2-el-código)
3. [Un mensaje, de punta a punta](#3-un-mensaje-de-punta-a-punta)
4. [Una tarea, de punta a punta](#4-una-tarea-de-punta-a-punta)
5. [Los datos en el disco](#5-los-datos-en-el-disco)
6. [Seguridad](#6-seguridad)
7. [Configuración](#7-configuración)
8. [La interfaz](#8-la-interfaz)
9. [Idiomas](#9-idiomas)
10. [Desarrollo y pruebas](#10-desarrollo-y-pruebas)
11. [Decisiones de diseño](#11-decisiones-de-diseño)

---

## 1. Las piezas

Todo corre en contenedores (`deploy/compose.yaml`). Los modelos van aparte.

```
 Teléfono / compu
   │  HTTPS + WebSocket · 8443
   ▼
 ┌─ hmi-app ──────────┐   red interna    ┌─ hmi-hermes ────────────┐
 │ FastAPI: charla,   │ ───────────────► │ Hermes Agent: el agente │
 │ voz, proyectos,    │ ◄─── MCP 8790 ── │ principal, su memoria y │
 │ tareas, cuentas    │                  │ el tablero de tareas    │
 └───┬────────────────┘                  └─────────────────────────┘
     │ API de Docker filtrada
     ▼
 ┌─ hmi-guard ─┐   crea   ┌─ contenedores de trabajo ─┐      ┌─ hmi-proxy ─┐
 │ el único    │ ───────► │ hmi-w-…  OpenCode, tests, │ ───► │ única salida│ ──► internet y tus
 │ con Docker  │          │ navegador, vistas previas │      │ (squid)     │     servidores de modelos
 └─────────────┘          └────────────┬──────────────┘      └─────────────┘
                                       ▼
                                hmi-postgres (si un proyecto la pide)
```

| Servicio | Redes | Comentario |
|---|---|---|
| `hmi-app` | interna, salida, trabajo | la única con puertos abiertos: 8443, y 8450 a 8469 para vistas previas |
| `hmi-hermes` | interna, salida | nunca se expone: tiene terminal y archivos |
| `hmi-guard` | ninguna | recibe pedidos por un socket compartido con la app |
| `hmi-proxy` | trabajo, salida | deja pasar internet y los servidores de modelos; corta el resto de la red local |
| `hmi-postgres` | trabajo | una base y un usuario por proyecto |

La red de trabajo es interna: no tiene salida propia.

---

## 2. El código

```
server.py            arranque, cambio de contraseña y doble factor
hmi/                 el servidor (Python, FastAPI)
public/              la app (HTML, CSS y JavaScript, sin compilar)
sandbox/             la imagen de trabajo, el proxy y la regla de firewall
deploy/              imagen, compose, actualización, respaldos y nginx
hermes/skills/       lo que se le enseña al agente principal
scripts/             certificados, licencias y la terminal del equipo
tests/               pytest
docs/                guías en inglés, capturas y el manual en PDF
instalar · hmictl    instalador y comandos de todos los días
```

Los módulos de `hmi/`, por tema:

| Tema | Archivos |
|---|---|
| **Entrada** | `app.py` (rutas, WebSocket y sus mensajes), `auth.py`, `users.py` (cuentas y permisos), `runtime.py` (estado compartido), `config.py` |
| **Charla** | `turn.py`, `hermes.py`, `conversations.py`, `mood.py`, `monitor.py`, `summarize.py`, `context_meter.py`, `media.py` |
| **Voz e imágenes** | `voice.py`, `voices.py`, `voice_services.py`, `hearing.py`, `speech.py`, `vision.py`, `eyes.py`, `photo.py` |
| **Tareas** | `worker.py` (las corre), `opencode_bridge.py` (las comprueba), `crew.py`, `team.py`, `team_actions.py`, `planning.py`, `asked.py` (pedido contra resultado), `live.py`, `flows.py`, `eta.py` (cuánto falta), `plain.py` (errores en palabras simples), `team_stats.py` |
| **Proyectos** | `projects.py`, `project_import.py`, `preview.py`, `capture.py`, `deliverables.py`, `house*.py` (planos), `rumbo.py`, `gitsafe.py` |
| **Reuniones** | `meeting.py`, `meeting_live.py`, `meeting_schedule.py`, `proposals.py`, `minutes.py`, `ideas.py` (propone proyectos y pone en marcha el aprobado) |
| **Modelos** | `nodes.py` (tipos de servidor), `bench.py`, `model_down.py`, `model_log.py`, `main_model.py`, `effort.py`, `context_limits.py`, `services.py`, `usage.py`, `sharing.py` (reparto entre servidores) |
| **Aislamiento** | `docker_guard.py`, `sandbox.py`, `terminal.py`, `disk_guard.py`, `skill_check.py` |
| **Otros asistentes** | `mcp_server.py` |
| **Sistema** | `system.py`, `pulse.py` (Estado), `doctor.py`, `versions.py`, `app_update.py`, `cleanup.py`, `tidy.py`, `stack_init.py`, `installer.py` |

---

## 3. Un mensaje, de punta a punta

1. El navegador lo manda por el WebSocket (`/ws`): JSON con un `type`. Las fotos van en un mensaje binario: 4 bytes con el largo del encabezado, el encabezado en JSON y la imagen.
2. `app.py` comprueba la sesión y el permiso de ese `type` en `users.py`. Esto pasa con **cada** mensaje.
3. Si es audio, `speech.py` lo transcribe. Si trae una foto, `vision.py` la describe y la descarta: al agente le llega solo el texto.
4. `turn.py` se lo pasa a Hermes con el contexto que hace falta: quién habla, con qué rol y cómo está el equipo (`brief.py`).
5. La respuesta llega de a pedazos. `mood.py` separa las marcas de ánimo (`[alegria]`, `[saludar]`), que mueven al robotito, y el texto va a la pantalla.
6. Cada frase completa se convierte en voz y se manda. La primera, apenas termina, para que empiece a hablar enseguida.
7. Si el agente usa una herramienta, `monitor.py` la muestra en la Terminal con las claves tapadas.

El agente principal maneja el equipo con las herramientas de `mcp_server.py` y actúa **con el rol de la persona que le habla**.

---

## 4. Una tarea, de punta a punta

El tablero es el de Hermes (`hermes/kanban.db`). `worker.py` lo mira cada 5 segundos:

1. **Elige** las tareas listas cuyo modelo tiene lugar, una por agente.
2. **Prepara** la carpeta. Si otra tarea trabaja en el mismo proyecto, usa una copia (`git worktree`) que se une al terminar.
3. **Corre** OpenCode en un contenedor nuevo, con una clave que vale solo para esa tarea. Con ella el agente puede pedir capturas, mirar imágenes o crear una base de datos.
4. **Mira** los pasos: corta si repite la misma acción 5 veces o si pasan 10 minutos sin señales.
5. **Comprueba** según el tipo de proyecto: sintaxis, tests, que la app abra en Chromium sin errores, medidas de las piezas o reglas de los planos. Si falla, le devuelve los errores, hasta 3 vueltas.
6. **Compara** el resultado con lo que pidió la persona (`asked.py`), en dos pasadas: la segunda descarta las dudas que no se sostienen.
7. **Cierra** la tarea y guarda en git, o la bloquea con el motivo.

Si el modelo deja de responder, `model_down.py` reconoce la causa en el registro de OpenCode y elige otro. La tarea sigue sobre lo que ya estaba hecho.

**Para sumar un tipo de proyecto**: una entrada en `KINDS` (`projects.py`) con su nombre, las reglas para el agente y cómo se previsualiza; la comprobación en `opencode_bridge.py`; y, si entrega archivos especiales, `deliverables.py`.

**Para sumar un tipo de servidor de modelos**: un adaptador en `nodes.py` que diga contexto, lugares y cómo contar tokens.

---

## 5. Los datos en el disco

Todo está en `HMI_HOME` (`~/hmi`, por defecto):

| Carpeta | Qué guarda |
|---|---|
| `hermes/` | el agente principal: charlas, memoria y tablero. Nunca es el Hermes que tengas para vos |
| `equipo/proyectos/` | los proyectos, cada uno con su git |
| `data/` | cuentas, sesiones, agentes (`crew/`), skills, consumo (`usage.db`), minutas y ajustes |
| `certs/` | la autoridad certificante propia y el certificado |
| `voices/` · `sandbox/` | voces descargadas; sesiones de OpenCode y cachés |
| `importar/` | de donde se importan proyectos, si no elegís otra |

`deploy/.env` guarda la configuración de la instalación. La HMI no usa una base de datos propia: son archivos JSON y SQLite.

---

## 6. Seguridad

**De qué protege**: de código malicioso dentro de un proyecto, de una página que intente convencer a un agente, de una cuenta que quiera pasarse de su rol y de alguien de tu red sin cuenta. **No está pensada** para estar abierta a internet, ni para personas que no confían entre sí.

| Barrera | Dónde |
|---|---|
| **El guardián de Docker** acepta una lista corta de pedidos: contenedores con la imagen de trabajo, en la red aislada, sin privilegios, y con carpetas permitidas. Resuelve los enlaces simbólicos antes de decidir. | `docker_guard.py` |
| **Los contenedores** corren sin privilegios, con límites de memoria, procesador y procesos. El disco no lo puede limitar Docker en todos los sistemas: se vigila y se detiene al que se pasa. No cuenta lo que se guarda en Postgres. | `sandbox.py`, `disk_guard.py` |
| **El proxy** corta las direcciones locales; el firewall corta el camino a la máquina. | `sandbox/proxy/`, `sandbox/install-firewall.sh` |
| **Los permisos** se revisan en el servidor. Lo que no está en la tabla es solo del Dueño. | `users.py` |
| **Contraseñas** con scrypt; de la sesión se guarda solo la huella; los intentos fallidos se frenan. | `auth.py` |
| **Doble factor** (TOTP), opcional por cuenta. Cada código sirve una vez y los intentos se frenan por cuenta. Las claves de MCP entran sin él. | `twofactor.py`, `users.py` |
| **CSP estricta**: sin scripts ni estilos en línea. Los pedidos y el WebSocket comprueban el origen. | `app.py` |
| **Git en la máquina** sin ejecutar nada que traiga el proyecto: ni hooks ni configuración. | `gitsafe.py` |
| **Vistas previas** en otra dirección, así un proyecto no ve tu sesión. | `preview.py` |
| **Claves de MCP**: desde afuera solo valen las de cuentas; las de una tarea mueren con ella. | `mcp_server.py` |

Si encontrás una falla de seguridad, avisá en privado a quien mantiene el repositorio antes de publicarla.

---

## 7. Configuración

Casi todo se cambia desde la app. Lo que sigue va en `deploy/.env`, y se aplica con `./hmictl arrancar`:

| Variable | Para qué | Por defecto |
|---|---|---|
| `HMI_HOME` | la carpeta de los datos | `~/hmi` |
| `HMI_PORT` · `HMI_BIND` | puerto y dirección donde escucha | `8443` · `0.0.0.0` |
| `HMI_LANG` · `HMI_TZ` | idioma y zona horaria de la instalación | `es` · `UTC` |
| `HMI_PREVIEW_PORTS` | puertos de las vistas previas | `8450-8469` |
| `HMI_PREVIEW_DOMAIN` · `HMI_PREVIEW_PREFIX` | vistas previas por nombre, con nginx | vacío · `p-` |
| `HMI_TLS` · `HMI_BEHIND_PROXY` | `0` y `1` detrás de nginx | `1` · `0` |
| `HMI_IMPORT_DIR` | de dónde se importan proyectos | `HMI_HOME/importar` |
| `HMI_SANDBOX_SUBNET` | la red de los contenedores de trabajo | `172.31.250.0/24` |
| `HMI_DISK_CAP` | GB que puede ocupar un contenedor de trabajo; `0`: sin tope | `5` |
| `HMI_RESPALDOS` | dónde van los respaldos | `HMI_HOME-respaldos` |

Las demás variables `HMI_*` están en `hmi/config.py`.

---

## 8. La interfaz

Módulos de JavaScript servidos tal cual, sin compilar ni dependencias. La única librería es three.js, copiada en `public/vendor/`.

- `main.js` lleva la conexión, la charla y la navegación; `team.js` y los módulos que lo amplían (`settings.js`, `voices.js`, `skills.js`…), los paneles.
- **Estado** tiene tres vistas: `pulse-net.js` (simple), `pulse.js` con `pulse-fx.js` (espacial) y `pulse-dash.js` (tablero).
- **El robotito** está en `avatar-robot.js`; los estilos livianos, en `avatar-lite.js`.
- **Nada en línea**: la CSP bloquea `style=""` y `onclick=""`. Los colores que cambian van por clases o variables de CSS.
- **El servidor manda**: la app oculta lo que un rol no puede hacer, pero el que decide es el servidor.

---

## 9. Idiomas

El castellano del código es la clave: `T("Listo.")`, o `` T`Faltan ${n}` `` en JavaScript y `T("faltan {0}", n)` en Python. Las traducciones están en `public/js/lang/en.js` y `hmi/lang/en.json`. Los tests fallan si falta una.

Las guías en inglés están en `docs/en/`, con las mismas secciones y numeración.

---

## 10. Desarrollo y pruebas

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m pyflakes hmi tests
```

Los tests simulan Hermes, Docker y los modelos: no tocan una instalación real. Unos pocos necesitan `node`, y se saltean si falta.

Para probar un cambio en tu instalación: `deploy/actualizar.sh`, que arma las imágenes con el código que tengas en la carpeta y hace un respaldo antes.

- El código y los comentarios están en castellano; los mensajes de commit, en inglés.
- Cada cambio de comportamiento lleva su test y su traducción.
- Nada personal en el código: nombres, direcciones y claves van en la configuración.
- Si cambian las dependencias, corré `scripts/licencias.py`.
- El manual en PDF se arma con `python docs/manual/build.py`, a partir de las guías.

---

## 11. Decisiones de diseño

- **Comprobar con programas.** Un modelo dice «listo» aunque no lo esté. Las reglas importantes son código, no instrucciones.
- **Hermes para conversar, OpenCode para programar.** Antes cada agente era un Hermes que le daba órdenes a OpenCode: dos modelos en cadena, el doble de lugares donde trabarse.
- **El modelo describe, el programa calcula.** Un modelo sabe qué ambientes lleva una casa, pero no hace cerrar las medidas. Por eso ubicar y dibujar es del programa.
- **No se instalan modelos.** Cada equipo es distinto, y hay programas que ya lo hacen bien.
- **Nunca de tu red a internet sin preguntar.** Si un modelo tuyo falla, la tarea espera o usa otro tuyo.
- **Sin compilar la interfaz.** Se edita con cualquier editor, y lo que se lee es lo que corre.
- **El guardián, en vez de darle Docker a la app.** Tener acceso a Docker es tener la máquina entera.
