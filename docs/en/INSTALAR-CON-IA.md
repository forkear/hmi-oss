# Installation guided by an AI agent

> **For the agent reading this** (Hermes, Claude Code, OpenCode or another): this is your guide to install HMI on a Linux or
> macOS machine. Follow it in order, verify each step and report to the human what you did. If you are a human, `./instalar`
> is enough (see [How to use it](GUIA.md#4-installation)).

---

## 0. Rules for the agent

1. **Verify, don't assume.** Each step ends with a check (`✔`). If it fails, stop, show the human the error and don't
   continue with anything that depends on it.
2. **Everything can be repeated.** `./instalar` deletes nothing: if something already exists and works, it stays as it is.
3. **Secrets don't go through you.** The account password and the model server's key are written by the human in the answers
   file (or given to you to write **only there**). Never show them in the chat, in logs or in commits, and delete the file
   when you finish.
4. **Ask before** using `sudo` (installing Docker, the firewall rule) and before installing Homebrew or Colima on a Mac. The
   installer shows each command: read it to the human.
5. **Don't install or configure model servers.** That's up to the human: HMI only needs the address of one that already
   works (`http://IP:port/v1`).
6. **Don't touch what isn't part of the installation:** another Hermes the human may have (HMI brings its own and never uses
   that one), their projects or their data.

---

## 1. What to ask the human for

Ask for everything **in a single message**:

| Item | Example | Required |
|---|---|---|
| Model server address (OpenAI-compatible) | `http://192.168.1.30:8080/v1` | yes |
| That server's key, if it needs one | — | no |
| Main agent's name | `Aurora` | no (Aurora) |
| Names or IPs they will use to get in | `myserver.lan`, `192.168.1.10` | yes |
| The Owner's username and name | `ana`, `Ana` | yes |
| The Owner's password (at least 8 characters) | the human writes it | yes |
| HMI's folder | `~/hmi` | no (`~/hmi`) |
| Language: Spanish or English | `en` | no (`es`) |

If the model server runs on the same machine, its address for HMI is `http://host.docker.internal:<port>/v1`; on Linux it
also has to listen on the network, not only on `127.0.0.1`.

✔ `curl -s <address>/models` answers with a list of models.

---

## 2. Answers file

Write it outside the repository (for example `~/hmi-respuestas.yaml`), with `600` permissions. The field names are in Spanish:

```yaml
nombre: Aurora              # the main agent's name
modelos: http://192.168.1.30:8080/v1
clave: ""                   # the model server's key
modelo: ""                  # empty: the first one the server offers
entrar_por: [myserver.lan, 192.168.1.10]   # names or IPs to get in
usuario: ana                # the Owner's username
tu_nombre: Ana              # and name
contrasena: "…"             # the password; the human writes it
```

---

## 3. Install

```bash
git clone https://github.com/forkear/hmi-oss.git hmi && cd hmi
./instalar --idioma en --respuestas ~/hmi-respuestas.yaml
```

What it does, in order (if something fails, the message says what):

1. Detects the system and gets Docker with Compose. On Linux it uses Docker's official script (apt/dnf) or `pacman`, and adds
   the user to the `docker` group: **you have to log out, log back in** and run `./instalar` again. On a Mac it uses the
   engine that's there or installs Colima with Homebrew.
2. Builds the images: `hmi:<version>` (the app + its own Hermes; a few minutes the first time) and `hmi-sandbox:1` (the
   agents' work, with OpenCode).
3. Prepares the folder (`~/hmi`): its own Hermes, skills, the team's OpenCode, certificates and the Owner's account.
4. Starts the stack and, on Linux, offers the firewall rule and the service for updating from the app (`sudo`).
5. Runs `./hmictl doctor`.

✔ `./hmictl doctor` ends by saying that everything is fine.
✔ `./hmictl estado` shows `hmi-app`, `hmi-hermes`, `hmi-guard`, `hmi-proxy` and `hmi-postgres` running.

Delete the answers file: `rm ~/hmi-respuestas.yaml`.

---

## 4. Hand the installation over to the human

Tell them:

- the address: `https://<one of the names or IPs>:8443`;
- to install the certificate once on each device (`https://<…>:8443/ca.html` explains it, for iPhone too);
- to log in with their username and password, and that under **More → Accounts and permissions** they can add other people
  with their role;
- that day to day it's `./hmictl` (estado, logs, doctor, reiniciar, actualizar).

---

## 5. If something fails

| Symptom | What to look at |
|---|---|
| `doctor`: the models don't respond | That the server is on and listening on the network; on the same machine, `host.docker.internal`. |
| `doctor`: the isolation check says a container reaches this machine | On Linux: `sudo sandbox/install-firewall.sh <network>` (the network is in `deploy/.env`, `HMI_SANDBOX_SUBNET`; `172.31.250.0/24` by default). |
| `doctor`: HMI's Hermes doesn't respond | `./hmictl logs hermes` |
| The app doesn't open | `./hmictl logs hmi`; that no other program uses port 8443. |
| Docker: "permission denied" | The user isn't in the `docker` group (log out and back in). |
