# Instalación guiada por un agente de IA

> **Para el agente que lee esto** (Hermes, Claude Code, OpenCode u otro): este documento es tu guía para instalar y dar de alta la HMI completa en una máquina Linux. Seguilo en orden, verificá cada paso antes de pasar al siguiente y reportale al humano lo que hiciste. Si sos humano, también te sirve, pero la guía larga es [GUIA.md](GUIA.md).

---

## 0. Reglas para el agente

1. **Verificá, no supongas.** Cada paso termina con una comprobación (`✔`). Si falla, pará, mostrale al humano el error y no sigas con los pasos que dependen de ese.
2. **Todo tiene que poder repetirse.** Antes de crear algo, fijate si ya existe (archivo, servicio, perfil, certificado). Si existe y funciona, dejalo como está y anotalo en el reporte.
3. **Los secretos no pasan por vos.** Claves de API, contraseñas y tokens los escribe el humano en los archivos indicados, o te los da para que los escribas **solo ahí**. Nunca los muestres en el chat, en logs ni en commits.
4. **Preguntá antes de:**
   - usar `sudo` (nginx, `loginctl enable-linger`, paquetes del sistema);
   - reiniciar servicios que ya estaban andando;
   - abrir puertos o exponer algo fuera de `127.0.0.1`;
   - pisar un archivo de configuración existente (hacé una copia `.bak` antes).
5. **Si sos Hermes:** no reinicies `hermes-gateway` vos mismo, porque te cortás a vos mismo a mitad del trabajo. Pedile al humano que lo haga y esperá su confirmación.
6. **No toques lo que no es de la instalación:** proyectos, repositorios o datos del humano que encuentres en la máquina.
7. **Las claves privadas nunca van a git:** `certs/*.key` y `data/` están en `.gitignore`; no lo cambies.

---

## 1. Datos que tenés que pedirle al humano

Pedí todo esto **al principio**, en un solo mensaje. Lo que no sepa, marcalo como opcional y seguí sin eso.

| Dato | Ejemplo | Obligatorio |
|---|---|---|
| Carpeta de instalación de la HMI | `~/hmi` | sí |
| Nombre de host y/o IP privada del servidor | `miservidor.lan`, `192.168.1.10` | sí |
| URL del LLM (API compatible OpenAI) y nombre del modelo | `http://192.168.1.20:11434/v1`, `modelo.gguf` | sí |
| Clave del LLM | — (la escribe el humano en `~/.hermes/.env`) | si el LLM la pide |
| Nombre del agente principal | el que quiera; si no, se acuerda en la charla | no |
| URL del modelo de visión | `http://192.168.1.30:1235/v1` | no |
| URL del servicio Whisper (transcripción) | `http://192.168.1.20:8000` | no (hay respaldo local) |
| Voz de Piper (`.onnx`) | `voices/es_AR-xxx.onnx` | no |
| ¿Va detrás de nginx? | sí / no | no |
| ¿Quiere el equipo de subagentes con OpenCode? | sí / no | no |

---

## 2. Comprobar la máquina

```bash
uname -a; cat /etc/os-release | head -3
python3 --version            # ✔ 3.11 o más
ffmpeg -version | head -1    # ✔ instalado (Whisper local de respaldo)
openssl version              # ✔ instalado (certificados)
git --version                # ✔ instalado
systemctl --user status >/dev/null && echo "systemd de usuario OK"
```

Si falta algo, decile al humano qué paquetes instalar (por ejemplo `sudo apt install python3-venv ffmpeg openssl git`). No lo instales sin permiso.

**Comprobá que el LLM responde** (y la visión y el STT si los hay):

```bash
curl -s "$LLM_URL/models" -H "Authorization: Bearer $LLM_KEY" | head -c 400
# ✔ devuelve JSON con el modelo
```

El LLM tiene que soportar **tool calling** y tener un contexto grande (64k o más).

---

## 3. Hermes Agent

La HMI es un canal de [Hermes Agent](https://github.com/NousResearch/hermes-agent). Probado con **Hermes 1.0.x**.

### 3.1 Instalar (si no está)

```bash
hermes --version   # si ya responde, saltá a 3.2
```

Instalalo siguiendo la documentación oficial de Hermes. No inventes el comando de instalación: leé el README de su repositorio.

### 3.2 Configuración mínima

En `~/.hermes/config.yaml` (hacé copia antes de editar), lo importante es:

```yaml
model:
  default: <nombre-del-modelo>
  provider: custom
  base_url: <URL del LLM>
  api_key: ${CLAVE_LLM}            # la clave real va en ~/.hermes/.env

auxiliary:                         # opcional: la HMI lo usa para describir fotos
  vision:
    base_url: <URL de visión>
    api_key: ${CLAVE_VISION}
    model: <modelo de visión>

memory:
  memory_enabled: true
  user_profile_enabled: true

kanban:                            # solo si va a haber equipo de subagentes
  review_dispatch: true
  max_in_progress: 1               # 1 si el equipo comparte una sola GPU con el agente principal
```

En `~/.hermes/.env` (lo completa el humano; permisos `600`):

```
API_SERVER_ENABLED=true
API_SERVER_KEY=<clave larga y aleatoria>
CLAVE_LLM=<...>
CLAVE_VISION=<...>
```

Si `display_name` del perfil principal está vacío, el agente acuerda su nombre en la charla, y después se cambia con `scripts/equipo nombre "Nombre"`.

### 3.3 Gateway como servicio

El gateway levanta el API server en `127.0.0.1:8642` y **también corre el despachador del kanban** (no hace falta ningún daemon aparte).

```bash
hermes gateway install      # instala el servicio de usuario (ver `hermes gateway --help`)
hermes gateway start
hermes kanban init          # crea el tablero si no existe (idempotente)
```

✔ Comprobación:

```bash
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8642/health   # ✔ 200
ss -ltnp | grep 8642                                                    # ✔ solo 127.0.0.1, nunca 0.0.0.0
```

---

## 4. La HMI

### 4.1 Código y dependencias

```bash
git clone <url-del-repo> <carpeta> && cd <carpeta>
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

✔ `.venv/bin/python -c "import fastapi, lancedb, piper; print('ok')"`

### 4.2 Voz (opcional)

Descargá una voz de Piper (`.onnx` + `.onnx.json`) en `voices/` y anotá su ruta para `HMI_PIPER_VOICE`. Sin voz, la HMI funciona igual en texto.

### 4.3 Certificados HTTPS

El navegador solo habilita micrófono y cámara sobre HTTPS.

```bash
ls certs/ca.crt certs/server.crt 2>/dev/null   # si ya existen y son de este host, no los regeneres
scripts/make-certs.sh server DNS:<host>.lan,IP:<ip-privada>
```

- ✔ `openssl x509 -in certs/server.crt -noout -subject -enddate -ext subjectAltName` muestra el host y la IP pedidos.
- `certs/ca.key` es la llave de la CA: decile al humano que la guarde en un lugar seguro. Si se pierde, para renovar hay que crear otra CA y volver a instalarla en cada dispositivo.

### 4.4 Contraseña

Usa `getpass`, así que **la tiene que escribir el humano** en una terminal:

```bash
.venv/bin/python server.py set-password
```

✔ existe `data/` con el hash (nunca leas ni muestres su contenido).

### 4.5 Skills de Hermes

```bash
scripts/install-skills.sh
```

✔ `ls ~/.hermes/skills/equipo/SKILL.md` existe y adentro aparece la ruta real de `scripts/equipo` (no `{{EQUIPO}}`).

### 4.6 Primer arranque (prueba)

```bash
.venv/bin/python server.py &      # en primer plano o en segundo plano, para probar
sleep 5
curl -sk https://127.0.0.1:8200/api/health
# ✔ {"ok":true,"hermes":true,"voice":...}
```

Si `"hermes":false`, revisá `HERMES_URL` y `API_SERVER_KEY`. Pará este proceso de prueba antes del paso siguiente.

### 4.7 Servicio systemd

Creá `~/.config/systemd/user/hmi.service` con las rutas reales:

```ini
[Unit]
Description=HMI (web + WebSocket)
After=network-online.target hermes-gateway.service

[Service]
WorkingDirectory=<carpeta>
ExecStart=<carpeta>/.venv/bin/python server.py
Environment=HMI_PIPER_VOICE=<ruta a la voz .onnx>
# Environment=HMI_STT_URL=<URL de Whisper>
# Detrás de nginx: HTTP solo local
# Environment=HMI_HOST=127.0.0.1
# Environment=HMI_TLS=0
# Environment=HMI_TRUSTED_PROXIES=127.0.0.1
Restart=on-failure
RestartSec=3
NoNewPrivileges=yes
PrivateTmp=yes

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now hmi
# Con permiso del humano, para que arranque sin iniciar sesión:
sudo loginctl enable-linger "$USER"
```

✔ `systemctl --user is-active hmi` dice `active` y el health del paso 4.6 da `ok`.

Todas las variables están en [README.md → Configuración](README.md#configuración) y en `hmi/config.py`.

---

## 5. Opcionales

Hacé solo los que el humano pidió.

| Qué | Cómo | ✔ |
|---|---|---|
| **nginx delante** | proxy a `127.0.0.1:8200` con WebSocket (`Upgrade`/`Connection`) y las variables de 4.7 | `curl -sk https://<host>/api/health` |
| **Vistas previas de proyectos** | `deploy/nginx-vista-previa.conf` (cambiá el dominio por el tuyo) + `sudo deploy/instalar-vista-previa.sh`; `HMI_PREVIEW_DOMAIN` | `nginx -t` OK |
| **OpenCode** (subagentes que programan) | `npm i -g opencode-ai`; en `~/.config/opencode/opencode.json` configurá un provider con el mismo LLM | `opencode --version` |
| **Entorno aislado del equipo** (obligatorio si hay subagentes) | Docker con el usuario en el grupo `docker`; `sandbox/setup.sh`. El firewall necesita root: **pedile al humano** que corra `sudo sandbox/install-firewall.sh` (no lo corras vos). Detalle en [EQUIPO.md](EQUIPO.md) | `docker ps` muestra `hmi-proxy`; `systemctl is-active hmi-sandbox-firewall` → `active` |
| **Memoria LanceDB** | `memory.provider: lancedb` en Hermes + un servicio de embeddings compatible OpenAI (según la documentación de Hermes) | el panel Memoria muestra nodos |
| **Whisper remoto** | `HMI_STT_URL` | health `"stt_remote":true` |

---

## 6. Dar de alta el equipo (si se pidió)

1. Mirá los roles disponibles: `scripts/equipo roles`.
2. Pedí el alta de un subagente: `scripts/equipo alta <nombre> --rol dev --descripcion "…"` (roles: `dev`, `research`, `writer`, `security`, `custom`). **La aprueba el humano** desde la HMI (Equipo → solicitudes); no la apruebes vos.
3. ✔ `scripts/equipo lista` muestra al subagente.
4. Prueba chica: `scripts/equipo tarea <nombre> --titulo "Prueba" --pedido "Respondé 'listo' y completá la tarea."`.
   - ✔ en 1–2 minutos `scripts/equipo parte` la muestra como terminada.
   - Si queda en cola, el despachador no corre: revisá que el gateway esté activo.
5. Con subagentes creados: `sandbox/setup.sh --aislar` y `systemctl --user restart hermes-gateway` (su terminal pasa al entorno aislado). En `~/.hermes/config.yaml`: `kanban.max_in_progress: 1` con una sola GPU y `kanban.auto_decompose: false`.
6. Contale al humano que en Más → Equipo → Memoria de trabajo elige la **memoria de trabajo** (64K es un buen comienzo) y que en la ficha de cada agente puede ver y cambiar sus **poderes** (las skills privadas ya vienen apagadas).
7. **Recomendado:** en el `config.yaml` de cada perfil de subagente (`~/.hermes/profiles/<nombre>/config.yaml`), `agent.max_turns: 60`. Con modelos locales evita que una tarea perdida gaste cientos de pasos.

---

## 7. Verificación final

Corré todo y armá el reporte con el resultado:

```bash
curl -s -o /dev/null -w "hermes %{http_code}\n" http://127.0.0.1:8642/health
curl -sk https://127.0.0.1:8200/api/health        # o http:// si HMI_TLS=0
systemctl --user is-active hermes-gateway hmi
ls ~/.hermes/skills/equipo/SKILL.md
git status --short certs data                       # ✔ vacío: nada sensible para commitear
```

Pasos para el humano (no los podés hacer vos):

1. Abrir `https://<host>:8200/ca.html` desde el teléfono, instalar la CA y, en iPhone, activarla en *Ajustes → General → Información → Confianza de certificados*.
2. Entrar con la contraseña, permitir micrófono y "Agregar a pantalla de inicio".
3. Mandar un mensaje de prueba y una nota de voz.

---

## 8. Reporte al humano

Terminá con un resumen corto:

- **Instalado y verificado:** lista de pasos con ✔.
- **Ya existía y no se tocó:** lo que encontraste hecho.
- **Falló o quedó pendiente:** con el error exacto y qué necesitás de él.
- **Archivos de configuración creados o modificados:** ruta y copia `.bak` si había.
- **Lo que tiene que hacer él:** CA en el teléfono, contraseña si no la puso, secretos en `.env`.

---

## 9. Problemas comunes

| Síntoma | Qué revisar |
|---|---|
| health `"hermes":false` | gateway activo, `API_SERVER_ENABLED=true`, `API_SERVER_KEY`, `HERMES_URL` |
| El teléfono no pide micrófono | la CA no está instalada o no está activada como de confianza |
| iPhone rechaza el certificado | regenerarlo con `make-certs.sh` (validez ≤ 825 días y SAN correcto) |
| Las tareas del equipo no arrancan | gateway caído (es el que despacha), o `max_in_progress` ocupado por otra tarea |
| Un subagente repite comandos sin cerrar | la HMI lo corta y lo reencola sola; si se repite, bajá `max_turns` o probá otro modelo |
| "Transcribiendo…" lento | `HMI_STT_URL` caído: usa Whisper local en CPU (más lento) |
| Fotos: "No pude ver la foto" | modelo de visión sin cargar o sin VRAM |

Más detalle en [GUIA.md](GUIA.md) (sección 14) y [TECNICO.md](TECNICO.md).
