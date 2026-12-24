# Asistente de IA local con cara y voz: guía completa

Una app web (PWA) para hablar con un agente de IA y su equipo de subagentes, **en tu propio hardware**: chat por texto y voz, avatar animado que reacciona, fotos desde la cámara del celular, un equipo que programa tus proyectos, y varias personas con su cuenta y su rol. Los modelos, la voz y los datos quedan en tus máquinas.

> En los ejemplos uso nombres genéricos: `miservidor.lan` para la máquina donde corre todo, `192.168.1.20` para la máquina con GPU que corre el LLM, `192.168.1.30` para la de visión. Cambialos por los tuyos.

---

## Índice

1. [Qué es y cómo se ve](#1-qué-es-y-cómo-se-ve)
2. [Arquitectura](#2-arquitectura)
3. [Requisitos](#3-requisitos)
4. [Los modelos (tu parte)](#4-los-modelos-tu-parte)
5. [Instalación](#5-instalación)
6. [Cuentas y roles](#6-cuentas-y-roles)
7. [Cómo entrar: direcciones, HTTPS y certificados](#7-cómo-entrar-direcciones-https-y-certificados)
8. [El equipo de agentes, aislado](#8-el-equipo-de-agentes-aislado)
9. [Paso final: instalarla en el celular](#9-paso-final-instalarla-en-el-celular)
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
   │  HTTPS + WebSocket (wss), puerto 8443
   ▼
 Stack de la HMI (Docker)                     ← en miservidor.lan (Linux o Mac)
   ├─ hmi      la app (FastAPI): charla, voz, fotos, equipo, proyectos, cuentas; corre y verifica las tareas
   │           de los agentes (OpenCode directo) y ofrece su servidor MCP (/mcp)
   ├─ hermes   su propio Hermes Agent, solo para el agente principal (versión fija; nunca el que tengas para vos)
   ├─ equipo   el comando `equipo` de los agentes
   ├─ guard    el único con el Docker de la máquina: solo crea contenedores de trabajo aislados
   ├─ proxy    la única salida a internet de esos contenedores
   └─ postgres bases de datos para los proyectos
        │
        ▼  API compatible con OpenAI
 Tus servidores de modelos (uno o varios)     ← la misma máquina, otra de la red, la nube
   LLM principal · visión (opcional) · transcripción (opcional, si no hay usa Whisper local)
```

Principios del diseño:

- **Los modelos son tuyos.** La HMI no instala ni configura servidores de modelos: le das la dirección de uno que
  ya ande y lo usa. Con varios, cada agente trabaja en el que le asignes.
- **Hermes no se expone a la red.** Vive en una red interna del stack; la HMI es la única puerta, con usuario y
  contraseña.
- **La HMI no guarda conversaciones.** El historial vive en Hermes (sesiones). La HMI guarda cuentas (hash de la
  contraseña), sesiones del navegador y el estado de la app.
- **Una charla por persona, un mismo agente**: cada uno ve su charla en vivo en todos sus dispositivos (el audio va
  solo al que habló); el agente principal es uno solo, con una memoria compartida.
- **Sin frameworks en el frontend**: HTML + CSS + JavaScript con módulos ES, sin build. Fácil de tocar.

---

## 3. Requisitos

| Pieza | Mínimo razonable | Comentario |
|---|---|---|
| Máquina de la HMI | Linux (Debian, Ubuntu, Fedora, Arch) o macOS; 4 núcleos, 8 GB RAM, ~10 GB de disco | La voz (Piper) y el Whisper local de respaldo corren en CPU. En Windows: WSL2 con Ubuntu. |
| Servidor del LLM principal | El que tengas | GPU NVIDIA con 16–24 GB (llama.cpp, Ollama, LM Studio…), una Mac con Apple Silicon (MLX, LM Studio, Ollama) o una API en la nube. Que maneje bien *tool calling* y tenga contexto amplio (≥ 64K). |
| Visión, transcripción | Opcionales | Cualquier servidor con API compatible con OpenAI. |
| Celular | iPhone con iOS 16.4+ o Android con Chrome | Hay que instalar el certificado una vez (sección 9). |

Docker con Compose lo instala el instalador si falta.

---

## 4. Los modelos (tu parte)

Levantá el servidor que quieras y anotá su dirección (`http://IP:puerto/v1`) y su clave, si tiene. Probalo antes:

```bash
curl http://192.168.1.20:8080/v1/models -H "Authorization: Bearer TU_CLAVE"
```

- **En la misma máquina que la HMI**: para la HMI la dirección es `http://host.docker.internal:<puerto>/v1`. En
  Linux, el servidor tiene que escuchar en la red (`--host 0.0.0.0` o la IP de la máquina), no solo en `127.0.0.1`.
- **En una Mac**: ningún motor de contenedores usa la GPU de Apple, así que el modelo corre directo en la Mac y la
  HMI se conecta a él.
- **Contexto y sesiones**: la HMI los lee del servidor cuando los informa (llama.cpp, Ollama, LM Studio); si no,
  los anotás en Más → Modelos. Ahí también sumás más servidores.

---

## 5. Instalación

```bash
git clone https://github.com/forkear/hmi-oss.git hmi && cd hmi
./instalar
```

Paso a paso, preguntando antes de cada comando con permisos:

1. **Sistema y Docker**: en Linux lo instala con el gestor de tu distribución; en Mac usa el motor que tengas
   (Docker Desktop, OrbStack, Colima, Podman, Rancher Desktop) o instala Colima con Homebrew.
2. **Imágenes**: la de la app con su propio Hermes, y la de trabajo de los agentes (con OpenCode).
3. **El asistente** (menús con flechas): nombre del agente principal, dirección del servidor de modelos (la prueba
   y te deja elegir el modelo), nombres o IPs para el certificado, y tu cuenta de Dueño.
4. **Arranque**: levanta el stack; en Linux ofrece la regla de firewall que cierra la máquina a los contenedores
   de los agentes.
5. **Nginx (opcional)**: si la máquina tiene nginx, pregunta si querés la HMI en tu dominio con tu certificado
   (por ejemplo `https://hmi.casa.lan`); Enter lo saltea y queda con su propio certificado en el puerto 8443.
   Ver [§7](#detrás-de-nginx-con-tu-dominio-y-tu-certificado).
6. **`./hmictl doctor`**: revisa todo y dice cómo arreglar lo que falle.

Se puede correr de nuevo cuando quieras (por ejemplo, después de `git pull`): reconstruye las imágenes y conserva
tu configuración, tus cuentas y tus proyectos.

Todo lo tuyo queda en `~/hmi`: `hermes/` (el Hermes de la HMI), `equipo/proyectos/`, `data/`, `certs/`, `voices/`.

**Idioma**: lo primero que pregunta es español o inglés (o `./instalar --idioma en`). Queda como idioma de la instalación: el
instalador, `./hmictl` y la app para quien no elija otro. Se cambia con `HMI_LANG` en `deploy/.env` y `./hmictl arrancar`.

**Sin preguntas** (por ejemplo, para que lo instale un agente de IA): `./instalar --respuestas archivo.yaml`
(ver [INSTALAR-CON-IA.md](INSTALAR-CON-IA.md)).

**Voces**: se descargan desde la app (Menú → Voz).

---

## 6. Cuentas y roles

El Dueño suma personas en **Más → Cuentas y permisos**, cada una con su rol:

| Rol | Puede |
|---|---|
| **Dueño** | todo: ajustes, servidores de modelos, agentes, cuentas, el sistema |
| **Líder** | crear proyectos, rumbo, reuniones, aprobar, pausar, detener o eliminar tareas, asignar tareas, responder pedidos del agente principal |
| **Desarrollador** | hablar con el agente principal, comentar tareas y pedirles cambios, ver proyectos y vistas previas |
| **Observador** | solo mirar |

Los permisos los controla el sistema: cada pedido de la app se revisa antes de hacer nada, así que convencer al
agente no sirve para saltearlos. Además, **la app no muestra los botones que el rol no puede usar** (el servidor le
manda la tabla de permisos al entrar). Todos le hablan al mismo agente principal (que sabe quién le habla y con qué
rol), cada uno en su charla.

**Lo que el agente principal sabe de cada persona es de esa persona.** Cómo quiere que le digan y que le
respondan, sus gustos y su rol: cuando alguien lo cuenta charlando, la HMI lo anota sola en sus notas (y el agente
también puede anotarlo con `equipo persona`). Se le pasan al agente cuando esa persona le habla, nunca con otra.
Cada uno las ve y las borra en Cuentas y permisos → *Lo que Aurora sabe de vos*. El perfil único de "el usuario" de
Hermes (USER.md) está apagado; en instalaciones de antes, su contenido pasa a las notas de la única cuenta, o queda
guardado aparte si había varias (no se sabe de quién era).

**Cambiar el rol de alguien vale enseguida**: sus pantallas abiertas se reacomodan solas y le aparece un aviso, sin
cerrarle la sesión. Cambiarle la contraseña o darlo de baja sí cierra sus sesiones; en ese caso la app se recarga y
muestra el ingreso limpio.

---

### El idioma de cada persona

En **Más → Cuentas y permisos → Idioma de la app** cada uno elige el suyo; vale en todos sus dispositivos y no cambia el de los
demás. Es aparte del idioma en que hablás por micrófono (**Más → Voz**). La app, sus avisos y
estas guías están en los dos idiomas. El agente principal le contesta a cada uno en el suyo; las reuniones, las tareas y los
informes, que son de todos, salen en el idioma de la instalación. Lo que ya estaba escrito no se traduce.

## 7. Cómo entrar: direcciones, HTTPS y certificados

**No hace falta un dominio, ni DNS, ni nginx.** Recién instalada, se entra por la IP de la máquina:

| | Por IP (de fábrica) | Con dominio propio (opcional) |
|---|---|---|
| La app | `https://IP:8443` | `https://hmi.casa.lan` |
| La vista previa de un proyecto | `https://IP:8450` a `8469` (un puerto por cada una abierta) | `https://hp-<proyecto>.casa.lan` |
| Certificado | lo crea el instalador; se instala una vez por dispositivo | el tuyo, que cubra `*.casa.lan` |
| DNS | nada | un comodín `*.casa.lan` que apunte a la máquina |

Si la máquina tiene firewall, abrí el 8443 y del 8450 al 8469 para tu red.

**La IP tiene que ser fija** (una reserva en el DHCP del router alcanza): el certificado vale para las IPs y nombres que
elegiste al instalar. Si cambia, rehacelo con los nuevos; los dispositivos que ya tienen la CA no necesitan nada:

```bash
docker exec hmi-app python -c 'import os, pathlib; from hmi.stack_init import certs; certs(pathlib.Path(os.environ["HMI_HOME"]), ["192.168.1.50", "hmi.local"])'
./hmictl reiniciar hmi
```

**En una máquina virtual**, la red tiene que ser en **puente** (bridge / adaptador puente), para que tenga una IP de tu red. Con
NAT, que es lo que viene en VirtualBox y en KVM (libvirt), el teléfono no llega.

**Desde afuera de tu casa**, con una VPN a tu red (WireGuard, Tailscale u otra). No publiques la HMI en internet.

### HTTPS y certificados

El navegador solo deja usar el micrófono y la cámara sobre HTTPS de confianza. El instalador crea una **autoridad
certificante propia**, limitada a nombres y redes locales (aunque se filtrara su clave, no sirve para hacerse pasar
por otros sitios), y el certificado del servidor para los nombres e IPs que elegiste. Lo único que hacés vos es
instalar la CA una vez en cada dispositivo (sección 9).

### Detrás de nginx, con tu dominio y tu certificado

Si ya tenés nginx con un certificado (por ejemplo `*.casa.lan` de tu propia CA, o uno público), la HMI puede quedar
en `https://hmi.casa.lan` sin certificado propio: nginx pone el HTTPS y la HMI escucha solo en `127.0.0.1`. Una vez,
como administrador:

```bash
sudo deploy/instalar-nginx.sh --dominio hmi.casa.lan \
     --cert /ruta/al/certificado.crt --key /ruta/a/la/clave.key \
     --vistas casa.lan --prefijo hp-        # vistas previas: https://hp-<proyecto>.casa.lan
./hmictl arrancar
```

El **DNS comodín** se pone en lo que resuelva los nombres de tu red, con la IP de la máquina:

| | |
|---|---|
| MikroTik (RouterOS 7) | `/ip dns static add name=casa.lan match-subdomain=yes type=A address=192.168.1.50` |
| dnsmasq | `address=/casa.lan/192.168.1.50` |
| Otros (Pi-hole, AdGuard Home, Unbound…) | un registro o reescritura para `*.casa.lan` |

Muchos routers hogareños no permiten comodines. Si el tuyo no puede, quedate con la IP: funciona todo igual.

El script arma la configuración (`/etc/nginx/sites-available/hmi.conf`), la prueba con `nginx -t` antes de aplicarla
(si falla, no toca nada), redirige http → https y deja en `deploy/.env` `HMI_BIND=127.0.0.1`, `HMI_TLS=0`,
`HMI_BEHIND_PROXY=1`, `HMI_PREVIEW_DOMAIN` y `HMI_PREVIEW_PREFIX`. Hace falta que el nombre (y, para las vistas
previas, `*.casa.lan`) resuelva a la máquina, y que el certificado los cubra. La IP real de cada persona se toma de
nginx, pero solo si viene de él (por la red de salida del stack); un contenedor de trabajo no la puede falsificar. Si
ya tenés otra HMI en el mismo dominio, usá otro prefijo para las vistas previas.

---

## 8. El equipo de agentes, aislado

Cada subagente trabaja en su propio contenedor (terminal, OpenCode, tests, vistas previas), con solo las carpetas
de los proyectos y la suya, sin acceso a tu máquina ni a tu red (sale a internet por el proxy). Los crea el
**guardián**, que rechaza cualquier contenedor con privilegios, dispositivos o carpetas fuera de la HMI.
Detalles en [EQUIPO.md](EQUIPO.md).

---

## 9. Paso final: instalarla en el celular

**iPhone:**
1. Abrí `https://miservidor.lan:8443/ca.html` en Safari, bajá el certificado e instalá el perfil (Ajustes → General → VPN y gestión de dispositivos).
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
- Una cuenta por persona: usuario y contraseña con **scrypt** (n=2¹⁵) en `data/users.json`, con su rol.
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

### Voz: idiomas, voces y servicios
Más → **Voz**:
- **En qué idioma hablás**: así te escucha la app por el micrófono. Es por cuenta: en una misma casa uno puede hablar en castellano y otro en inglés. También puede detectarlo sola (falla más con frases cortas).
- **La voz de cada agente**: una para cada uno, de cualquier origen, la misma para todas las personas. También desde la ficha del agente.
- **Voces de Piper**: las que vienen incluidas y corren acá, sin internet. El catálogo oficial tiene más de 180, en 56 idiomas; ▶ reproduce una muestra antes de bajarla.
- **Con qué te escucha** (solo el Dueño): el Whisper de la HMI o un servidor de transcripción tuyo, con una prueba antes de guardarlo.
- **Servicios de voz** (solo el Dueño): un servidor tuyo con el formato de OpenAI, la cuenta de OpenAI o la de ElevenLabs. Cómo funcionan, el tope de gasto y qué sale de tu red: [EQUIPO.md, sección 21](EQUIPO.md#21-voces-idiomas-y-servicios).

El idioma de los menús se elige aparte (ver [El idioma de cada persona](#el-idioma-de-cada-persona)). El agente principal contesta en ese idioma; las reuniones, las tareas y los informes, que son de todos, salen en el de la instalación.

### Conversaciones
La línea fina sobre el campo de texto muestra cuánto de la ventana del modelo ocupa la conversación (se mide con lo que Hermes tiene guardado; el `usage` de un turno no sirve porque suma todas sus llamadas). Hermes la resume solo cerca del límite. **Resumir y seguir** (en el cajón, o tocando dos veces la línea) abre una conversación nueva con un resumen de la actual como contexto.
- Cajón lateral con las conversaciones que tuviste en la app.
- Buscar, renombrar y borrar.
- **"Borrar las N que no están en uso"**: limpia todas menos la actual. Lo decide el servidor, no la lista del cliente, y pide un segundo toque para confirmar.
- Hermes pone título solo a cada conversación después del primer intercambio.

### Terminal (monitor de herramientas)
Muestra por turno lo que hace el agente: comandos y salida, búsquedas web, páginas visitadas, archivos leídos/escritos, imágenes. Los secretos (claves, tokens) se enmascaran antes de mostrar. Se puede abrir a pantalla completa. El agente además puede mandar bloques ```` ```monitor ```` con markdown para "mostrarte" algo ahí.

### Memoria
Menú → "Memoria". Lo que el agente principal tiene presente, en una lista:
- **Núcleo**: las entradas de `MEMORY.md` (cómo trabaja la empresa: tecnologías, formas de trabajar, decisiones que se repiten). Lo que cada persona contó de sí queda en sus **notas por persona**, aparte, para no mezclar a uno con otro.
- **Recuerdos**: la memoria larga de Hermes (plugin LanceDB), si está activo.
- **Buscar** filtra por texto (sin importar acentos).
- **Olvidar** borra un recuerdo de donde esté. Pide confirmación, deja "Deshacer" unos segundos y todo queda 30 días en la **papelera** para restaurarlo. Las entradas de los .md se quitan con el mismo bloqueo que usa Hermes y solo si están idénticas a las que viste.
- **En vivo**: cuando el agente usa su memoria en plena charla aparece "✦ Recordó «…»".

### Archivos que adjunta el agente
Cuando el agente produce un archivo (una captura de pantalla, un audio, un PDF…) Hermes lo anuncia con una línea `MEDIA:/ruta`. La app no muestra esa ruta: muestra el archivo debajo del mensaje (imagen que se agranda al tocarla, reproductor de audio o video, "Abrir PDF", "Ver texto" o "Descargar"), y la voz no la lee. Solo se sirven archivos que el agente adjuntó, debajo de la carpeta personal o /tmp, de hasta 50 MB, con un enlace propio que vence; nunca claves, credenciales, `.env`, wallets ni datos privados de la app, aunque el agente los adjunte.

### Equipo (subagentes)
Menú → "Equipo de Aurora". Aurora puede tener subagentes, cada uno con su rol, personalidad, voz y carpeta (`~/equipo/<nombre>`), que trabajan tareas del tablero. Con el motor **OpenCode directo** (el de los nuevos) cada tarea la hace OpenCode con la personalidad del agente y la HMI la verifica con pruebas; los de antes pueden seguir con Hermes + OpenCode o pasarse todos de una desde la portada del Equipo. Detalles en [EQUIPO.md, sección 19](EQUIPO.md#19-arquitectura-3-opencode-directo-verificación-mcp-episodios-y-avisos).
- **Ver**: cada subagente con su rol, modelo y en qué está; las tareas recientes con qué se pidió, qué entregó, errores y comentarios.
- **Dar de alta**: nombre + rol (desarrollador con OpenCode, investigador, redactor o personalizado); la descripción y la personalidad se pueden editar. Empieza sin memoria propia (no hereda la de Aurora).
- **Importar un proyecto que ya existe** (Proyectos → *Importar uno que ya existe*): desde una carpeta de la máquina o clonando un repositorio. El equipo trabaja en una copia, en la rama `hmi`, y tu original no se toca. Cómo funciona, cómo te llevás el trabajo y sus límites: [EQUIPO.md, sección 20](EQUIPO.md#20-importar-un-proyecto-que-ya-existe).
- **Asignar tarea**: título, qué tiene que hacer y, opcional, con qué modelo de OpenCode. El despachador de Hermes la toma en menos de un minuto.
- **Revisar**: aprobar o pedir cambios (tareas en revisión), desbloquear, comentar, archivar; sobre una tarea hecha, "Pedir cambios" crea una tarea de seguimiento.
- **Reasignar**: una tarea que no está trabajando (en cola, pausada, frenada o bloqueada) se le pasa a otro agente con **⇄ Reasignar** en su ficha. Conserva la carpeta, lo hecho y los comentarios (queda la nota "Reasignada de X a Y"), y el agente nuevo trabaja con su modelo. Si está trabajando, primero se frena. Solo entre agentes del mismo motor y, si es de un proyecto, del equipo del proyecto. También por chat: "pasale la tarea X a María".
- **Dar de baja**: se borra su memoria y sus conversaciones; antes se guarda una copia completa 30 días en la papelera del equipo (y su carpeta, si se elige), desde donde se puede restaurar.
- **Modelos** (Más → Modelos): el modelo predeterminado y la prueba de modelos, más tres orígenes para elegir en la ficha de cada agente: **tus servidores** de la red (llama.cpp, Ollama, LM Studio…), los **gratis de OpenCode** (sin configurar nada; corren en internet, así que el código de la tarea pasa por sus servidores) y **tus cuentas** en proveedores de internet (OpenRouter, DeepSeek, Anthropic, OpenAI, Google, Groq, Mistral, xAI, OpenCode Zen): pegás la clave una vez y aparecen todos sus modelos. La clave queda en el `auth.json` de OpenCode del equipo (solo la lee el dueño del archivo), la pantalla no la vuelve a mostrar, y OpenCode la usa dentro del entorno aislado de las tareas: como cualquier agente que programa con una clave, una tarea maliciosa podría leerla, así que usá claves con límite de gasto. Solo el Dueño agrega o quita cuentas.
- A Aurora también se le puede pedir todo esto por chat: usa las herramientas MCP de la HMI.
- **Desde otro asistente** (tu Hermes, Claude, OpenCode): Cuentas y permisos → *Conectar un asistente (MCP)* crea una clave; el asistente usa `https://<la HMI>/mcp` con los permisos de tu rol.
- **Avisos en el teléfono**: Más → Avisos de tareas → *Activar los avisos acá* (en iPhone, con la app instalada en la pantalla de inicio).
- **Volver a escuchar una reunión**: al preparar una reunión, en Reuniones anteriores → *Escuchar esta reunión*. Las propuestas pendientes se pueden decidir con la voz.
- **Cómo trabajan por dentro** (OpenCode con `equipo programar` y `equipo revisar`, por turnos, memoria de trabajo, poderes de cada agente, bucles, entorno aislado en Docker y el firewall): [EQUIPO.md](EQUIPO.md).
- **Reunión del equipo**: Equipo → "Hacer una reunión" (o "Reunión sobre este proyecto" en un proyecto). El agente principal la abre, cada subagente cuenta qué hizo y en qué se trabó, propone hasta 2 ideas (sin repetir las de otros) y después todos puntúan de 1 a 5 las propuestas de los demás. Se escucha: cada uno habla con su voz, y las frases aparecen cuando suenan. Tiene tres pestañas: **Sala** (un cuadro por agente, como una videollamada: el que habla se ilumina y abajo van los subtítulos), **Transcripción** y **Propuestas**. Los agentes no usan herramientas ni sesiones de Hermes en la reunión: hablan directo con el modelo principal. Al final quedan las propuestas ordenadas por puntaje, con los votos y el porqué de cada uno: **Aprobar** crea la tarea (podés cambiar quién la hace) y **Descartar** la saca. De cada reunión queda una **minuta**: qué contó cada uno, qué tareas se repasaron y qué decidiste con cada propuesta. La siguiente reunión del mismo tema sigue desde ahí: cada agente cuenta solo lo nuevo, no se vuelve a proponer lo descartado y lo que quedó sin decidir aparece en Propuestas para resolverlo. Las minutas se ven al preparar la reunión, y se pueden olvidar. 
- **Rumbo del proyecto** (Ajustes del proyecto): objetivo, prioridades, qué no hacer y cuándo está terminado. Vive en el `AGENTS.md` del proyecto, que los agentes leen y no pueden tocar: orienta cada tarea y cada reunión. Se puede escribir o contárselo a Aurora con tus palabras (o voz) para que lo ordene. Lo más cómodo es charlarlo: al crear un proyecto Aurora te pregunta los límites, y si le decís "los límites ahora son…" o "quiero reuniones de lunes a viernes a las 9", lo guarda ella (se deshace pidiéndoselo); nunca lo cambia por su cuenta. Cada cambio queda en la historia ("Cómo fue cambiando"), con su motivo. Las reuniones automáticas piden que el rumbo tenga al menos "Fuera de alcance" o "Terminado cuando".
- **Reuniones automáticas**: en la página del proyecto, el botón **Automáticas**, al lado de "Reunión sobre este proyecto", dice cómo están y las configura (también en Ajustes; Líder y Dueño). Tienen dos modos. **En horarios fijos**: a esa hora y esos días, si no hay tareas trabajando, el equipo se reúne solo, sin voz, y si está ocupado espera a que se libere; si nada cambió desde la última, se saltea, y con dos reuniones seguidas sin nada nuevo el proyecto queda en reposo hasta que algo cambie. **Cuando no haya trabajo**: apenas el proyecto se queda sin tareas para hacer (y nadie trabaja), se reúnen, votan, las mejores pasan a tareas y trabajan, así hasta terminar el proyecto; si una reunión no propone nada, el proyecto queda terminado, y si propone cosas que no llegan al puntaje, queda en reposo esperando tu decisión (nunca se repite en bucle). En los dos, las mejores propuestas (por defecto las 3 con puntaje 3,5 o más) se convierten en tareas, sin tope por día; el resto queda para que lo decidas.

### Ayuda dentro de la app
Más → **Ayuda y guías**: estas mismas guías (qué es, cómo se usa, el equipo de agentes, la hoja de ruta y las licencias), con su índice, un buscador que lleva al párrafo exacto y el manual ilustrado en PDF. Están en el idioma que cada uno eligió para la app, y son los archivos del proyecto tal cual, así que siempre están al día con la versión instalada. **Cómo funciona por dentro** (la guía técnica) la ve solo el Dueño. Algunas pantallas (Modelos, Memoria de trabajo, Cuentas y permisos, Reuniones automáticas) tienen un **?** que abre la ayuda justo en la parte que las explica.

### Panel Sistema
- **Arriba, si todo anda**: Hermes, sus conexiones (la app, Telegram) y el espacio en disco. Si algo falla, dice qué. Se refresca cada 15 s.
- **Modelos**: "Medir velocidad" manda un texto fijo directo al modelo y muestra los tokens por segundo y cuánto tarda en empezar.
- **Versiones**: qué OpenCode y qué Hermes hay, si salió algo nuevo, y cómo actualizar o volver atrás (ver "Actualizar OpenCode y Hermes").
- **Tareas programadas**: las de Hermes, con próxima y última ejecución, y botones para ejecutar ahora, pausar o reanudar.
- **Mantenimiento** (Dueño): reiniciar Hermes (pide confirmación, nunca en medio de una respuesta) y ver su configuración en solo lectura, con las claves ocultas.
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
./hmictl                 # todos los comandos y cómo está la HMI
./hmictl estado          # qué está corriendo
./hmictl arrancar        # y ./hmictl parar
./hmictl doctor          # revisa todo (Hermes, modelos, guardián, aislamiento, certificado)
./hmictl logs hmi        # mensajes de un servicio: hmi, hermes, equipo, guard, proxy, postgres
./hmictl reiniciar       # todo; o un servicio: ./hmictl reiniciar hermes
./hmictl actualizar      # trae la versión nueva de la HMI y reinstala (tus datos en ~/hmi quedan)
./hmictl versiones       # qué versiones de OpenCode y Hermes hay puestas, y cuáles se publicaron
./hmictl limpiar         # borra las imágenes viejas de la HMI (con --cache, también la caché de Docker)
./hmictl importar-desde ~/codigos   # la carpeta de donde se importan proyectos (la app la ve solo de lectura)
```

- **Reiniciar corta las respuestas en curso** y, si es Hermes, las tareas que estén trabajando: hacelo con el
  equipo quieto. Cuando cambia cuántos agentes trabajan a la vez, la app ofrece reiniciar Hermes.
- **Copia de seguridad**: alcanza con copiar `~/hmi` con el stack parado (`./hmictl parar`).
- **Espacio en disco**: cada actualización deja imágenes viejas. `./hmictl limpiar` borra solo las de la HMI y nunca
  algo en uso. Con `--cache` vacía además la caché de construcción de Docker, que es de toda la máquina: no toca
  datos, solo hace más lenta la próxima construcción.

### Actualizar OpenCode y Hermes, y volver atrás

La HMI viene con las versiones con las que se probó y **nada se actualiza solo**. En **Más → Sistema → Versiones** se ve
qué hay puesto, si salió algo nuevo y qué trae.

- **OpenCode**: el Dueño toca **Actualizar**. Se baja la versión nueva, se comprueba su firma y se prueba con una tarea
  chiquita sobre una copia de sus datos. Si pasa, queda activa; si no, seguís con la que tenías y te dice por qué. Para
  volver, está el botón **Volver a…**. No se puede cambiar mientras un agente está programando.
- **Hermes**: guarda las charlas, la memoria y el tablero, y va dentro de la imagen, así que se cambia en la máquina:

```bash
./hmictl actualizar hermes           # la última versión (o una puntual: … hermes v1.0.8)
./hmictl volver hermes               # la anterior, con los datos de ese momento
```

  Arma la versión nueva mientras la HMI sigue andando y la prueba con una copia de tus datos, sin red. Recién ahí
  pregunta, corta alrededor de un minuto, guarda una copia y cambia; si no arranca, vuelve sola. Hacen falta 6 GB libres.
  **Volver a la anterior pierde las charlas, la memoria y las tareas de después del cambio** (quedan guardadas en
  `~/hmi/respaldos/hermes-descartado`); tus proyectos no se tocan.

- **Desarrollo**: `python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt` y
  `.venv/bin/python -m pytest -q` (Hermes simulado, no toca nada real).

---

## 14. Problemas comunes y soluciones

| Síntoma | Causa | Solución |
|---|---|---|
| El micrófono o la cámara no piden permiso | No es HTTPS de confianza | Instalar la CA y, en iPhone, activarla en "Ajustes de confianza de certificados" |
| iPhone: el certificado no se acepta | Validez > 825 días o falta `serverAuth`/SAN | Rehacer el del servidor (sección 7) |
| iPhone: franja vacía abajo en la app instalada | `visualViewport.height` viene más chico que la pantalla en modo app | Sin teclado, `.app` con `position: fixed; top: 0; bottom: 0`. Medir con `visualViewport` solo cuando el teclado está abierto |
| iPhone: con el teclado abierto se esconde el campo de texto | iOS no achica la página con el teclado | Ajustar la altura de la app a `visualViewport.height` + `offsetTop` mientras hay un campo enfocado, y `scrollTo(0,0)` al cerrar |
| iPhone: no suena la voz | El AudioContext se creó antes de un toque | Crearlo en el primer `pointerdown`; `navigator.audioSession.type = "playback"` |
| iPhone: tras volver a la app no responde | iOS congeló el WebSocket | En `visibilitychange`/`pageshow`: ping; si no contesta en 3 s, reconectar |
| "Transcribiendo…" para siempre | El STT local tiró una excepción no atrapada | Toda falla de STT debe responder un error al cliente, nunca colgar |
| El STT remoto lento demora todo | Timeout alto antes del respaldo | Timeout 15 s, conexión 3 s, después Whisper local |
| "not_found" al chatear con Hermes | Hermes ≥ 0.23 exige que la sesión exista | `POST /api/sessions` antes; si fue borrada, crear una con id nuevo |
| Fotos: "No pude ver la foto" | El modelo de visión no está cargado (LM Studio sin VRAM) | Liberar la GPU / "keep loaded"; probar con "Medir velocidad" en Más → Sistema |
| Fotos lentas y Hermes guarda imágenes | Hermes re-describe imágenes cada turno | Describir en la HMI y mandar solo texto (sección 11) |
| La cámara deja un hueco negro sobre el avatar WebGL | Un `<video>` encima de un canvas WebGL | Dibujar el video en un `<canvas>` con `requestVideoFrameCallback`, el `<video>` invisible |
| Brillo con manchas oscuras en los ojitos | `destination-out` recorta también el glow | Dibujar los ojos en un canvas aparte y aplicar el brillo al copiarlos |
| LM Studio da 400 en streaming | No acepta `stream_options` | Reintentar sin `stream_options` |
| Borré la conversación pero recuerda cosas | La memoria es aparte | Pedirle que lo olvide, o editar `~/hmi/hermes/memories/MEMORY.md` / `USER.md` |

---

## 15. Ideas para seguir

Lo que viene (instalador probado en máquinas limpias, una imagen de máquina virtual lista para usar,
.NET y otras tecnologías) está en [HOJA-DE-RUTA.md](HOJA-DE-RUTA.md).

---

*Hecho con Hermes Agent, FastAPI, Piper, Whisper y modelos abiertos corriendo en casa.*
