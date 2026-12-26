# Instalación guiada por un agente de IA

> **Para el agente que lee esto** (Hermes, Claude Code, OpenCode u otro): esta es tu guía para instalar la HMI en
> una máquina Linux o macOS. Seguila en orden, verificá cada paso y reportale al humano lo que hiciste. Si sos
> humano, alcanza con `./instalar` (ver [Cómo se usa](GUIA.md#4-instalación)).

---

## 0. Reglas para el agente

1. **Verificá, no supongas.** Cada paso termina con una comprobación (`✔`). Si falla, pará, mostrale al humano
   el error y no sigas con lo que depende de eso.
2. **Todo se puede repetir.** `./instalar` no borra nada: si algo ya existe y anda, queda como está.
3. **Los secretos no pasan por vos.** La contraseña de la cuenta y la clave del servidor de modelos las escribe el
   humano en el archivo de respuestas (o te las da para que las escribas **solo ahí**). Nunca las muestres en el
   chat, en logs ni en commits, y borrá el archivo al terminar.
4. **Preguntá antes de** usar `sudo` (instalar Docker, la regla de firewall) y de instalar Homebrew o Colima en
   una Mac. El instalador muestra cada comando: leéselo al humano.
5. **No instales ni configures servidores de modelos.** Eso es del humano: la HMI solo necesita la dirección de
   uno que ya ande (`http://IP:puerto/v1`).
6. **No toques lo que no es de la instalación:** otro Hermes que tenga el humano (la HMI trae el suyo y nunca usa
   ese), sus proyectos o sus datos.

---

## 1. Datos que tenés que pedirle al humano

Pedí todo **en un solo mensaje**:

| Dato | Ejemplo | Obligatorio |
|---|---|---|
| Dirección del servidor de modelos (compatible con OpenAI) | `http://192.168.1.30:8080/v1` | sí |
| Clave de ese servidor, si pide | — | no |
| Nombre del agente principal | `Aurora` | no (Aurora) |
| Nombres o IPs por los que va a entrar | `miservidor.lan`, `192.168.1.10` | sí |
| Usuario y nombre del Dueño | `ana`, `Ana` | sí |
| Contraseña del Dueño (mínimo 8) | la escribe el humano | sí |
| Carpeta de la HMI | `~/hmi` | no (`~/hmi`) |

Si el servidor de modelos corre en la misma máquina, la dirección para la HMI es
`http://host.docker.internal:<puerto>/v1`; en Linux, además, tiene que escuchar en la red y no solo en `127.0.0.1`.

✔ `curl -s <dirección>/models` responde con una lista de modelos.

---

## 2. Archivo de respuestas

Escribilo fuera del repositorio (por ejemplo `~/hmi-respuestas.yaml`), con permisos `600`:

```yaml
nombre: Aurora
modelos: http://192.168.1.30:8080/v1
clave: ""
modelo: ""                  # vacío: el primero que ofrezca el servidor
entrar_por: [miservidor.lan, 192.168.1.10]
usuario: ana
tu_nombre: Ana
contrasena: "…"             # la escribe el humano
```

---

## 3. Instalar

```bash
git clone https://github.com/forkear/hmi-oss.git hmi && cd hmi
./instalar --respuestas ~/hmi-respuestas.yaml
```

Qué hace, en orden (si algo falla, el mensaje dice qué):

1. Detecta el sistema y deja Docker con Compose. En Linux usa el script oficial de Docker (apt/dnf) o `pacman`, y
   suma al usuario al grupo `docker`: **hay que cerrar sesión, volver a entrar** y correr `./instalar` de nuevo.
   En Mac usa el motor que haya o instala Colima con Homebrew.
2. Construye las imágenes: `hmi:<versión>` (app + su propio Hermes; unos minutos la primera vez) y `hmi-sandbox:1`
   (trabajo de los agentes, con OpenCode).
3. Prepara la carpeta (`~/hmi`): Hermes propio, skills, OpenCode del equipo, certificados y la cuenta del Dueño.
4. Arranca el stack y, en Linux, ofrece la regla de firewall y el servicio para actualizar desde la app (`sudo`).
5. Corre `./hmictl doctor`.

✔ `./hmictl doctor` termina con "Todo en orden".
✔ `./hmictl estado` muestra `hmi-app`, `hmi-hermes`, `hmi-guard`, `hmi-proxy` y `hmi-postgres` en marcha.

Borrá el archivo de respuestas: `rm ~/hmi-respuestas.yaml`.

---

## 4. Entregarle la instalación al humano

Decile:

- la dirección: `https://<uno de los nombres o IPs>:8443`;
- que en cada dispositivo instale una vez el certificado (`https://<…>:8443/ca.html` lo explica, también para
  iPhone);
- que entre con su usuario y contraseña, y que desde **Más → Cuentas y permisos** puede sumar a otras personas
  con su rol;
- que el día a día es `./hmictl` (estado, logs, doctor, reiniciar, actualizar).

---

## 5. Si algo falla

| Síntoma | Qué mirar |
|---|---|
| `doctor`: "Modelos … no responde" | Que el servidor esté prendido y escuche en la red; en la misma máquina, `host.docker.internal`. |
| `doctor`: "Aislamiento … llega a esta máquina" | En Linux: `sudo sandbox/install-firewall.sh <red>` (la red está en `deploy/.env`, `HMI_SANDBOX_SUBNET`; por defecto `172.31.250.0/24`). |
| `doctor`: "Hermes de la HMI … no responde" | `./hmictl logs hermes` |
| La app no abre | `./hmictl logs hmi`; que el puerto 8443 no lo use otro programa. |
| Docker: "permission denied" | El usuario no está en el grupo `docker` (cerrar sesión y volver a entrar). |
