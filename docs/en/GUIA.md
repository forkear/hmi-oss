# How to use HMI

From installing it to using it every day. In the examples, `192.168.1.50` is the HMI machine and `192.168.1.20` the one running the model: replace them with yours.

## Contents

1. [What it is](#1-what-it-is)
2. [What you need](#2-what-you-need)
3. [The model](#3-the-model)
4. [Installation](#4-installation)
5. [In a virtual machine](#5-in-a-virtual-machine)
6. [Accounts and roles](#6-accounts-and-roles)
7. [Addresses and certificate](#7-addresses-and-certificate)
8. [On the phone](#8-on-the-phone)
9. [First steps](#9-first-steps)
10. [Screen by screen](#10-screen-by-screen)
11. [Everyday use](#11-everyday-use)
12. [Updating, backing up and going back](#12-updating-backing-up-and-going-back)
13. [Security and privacy](#13-security-and-privacy)
14. [Common problems](#14-common-problems)

---

## 1. What it is

A web app for working with a team of AI agents. You talk to one of them, the **main agent** (Aurora, unless you give it another name). It understands what you want, makes a plan, shows it to you and hands out the tasks among the other agents. You watch the progress, decide what matters and get the result.

There are three parts:

- **HMI**: the app and the programs that go with it, on a machine of yours.
- **The model**: the program that thinks. You choose it, and it can be on another machine or on the internet.
- **Your devices**: the phone, tablet or computer you use it from.

---

## 2. What you need

| | Minimum | Notes |
|---|---|---|
| System | Linux (Debian, Ubuntu, Fedora, Arch) or macOS | On Windows, WSL2 with Ubuntu. It can be a virtual machine. |
| Processor and memory | 4 cores and 8 GB | Enough for the app, the voice and a couple of agents at work. No graphics card is used. |
| Disk | 40 GB free | About 10 GB are for the installation. The rest is for your projects and updates. |
| Model | one compatible with the OpenAI API | See [the next section](#3-the-model). |
| Phone | iPhone with iOS 16.4 or later, or Android with Chrome | Optional: it also works in any desktop browser. |

---

## 3. The model

HMI doesn't include or install models: you give it the address of one that already works. Any of these will do:

| | For | Against |
|---|---|---|
| **On your network** (llama.cpp, Ollama, LM Studio, MLX) | nothing leaves your home, and there's no pay per use | you need a graphics card with 16 to 24 GB, or an Apple Silicon Mac with plenty of memory |
| **On the internet** (OpenRouter, DeepSeek, OpenAI, Anthropic and others) | no hardware needed | you pay per use, and what the agent reads leaves your network |
| **Both** | each agent uses the one you assign | |

The model should **be able to use tools** (*tool calling*) and have **a context of 64,000 tokens or more**. With less, agents lose their way in long tasks. If your server can handle two requests at once (in llama.cpp, `-np 2`), the chat doesn't wait behind a task.

Before installing, check that it answers:

```bash
curl http://192.168.1.20:8080/v1/models
```

Two things that often go wrong:

- **The server only listens on its own machine.** Start it so that it listens on the network (`--host 0.0.0.0`; in Ollama, the variable `OLLAMA_HOST=0.0.0.0`).
- **The model is on the same machine as HMI.** Then its address is `http://host.docker.internal:PORT/v1`, not `localhost`.

---

## 4. Installation

```bash
git clone https://github.com/forkear/hmi-oss.git hmi && cd hmi
./install
```

The installer shows every command that needs permissions and asks before running it. It does this:

1. **Docker.** If it's missing, it installs it. On Linux it may ask you to log out, log back in and run `./install` again. On a Mac it uses the engine you have or installs Colima.
2. **The images.** The first time it downloads and builds everything: it takes a few minutes.
3. **Your details.** The main agent's name, the model's address (tested right there), the names or IPs you'll use to get in, and your Owner username and password.
4. **Startup.** On Linux it offers two things with `sudo`: a firewall rule so that agents can't see the programs on your machine, and a small service for updating from the app. Accepting both is recommended.
5. **The check.** It runs `./hmictl doctor` and tells you which address to open.

Everything of yours stays in one folder, `~/hmi`: chats, projects, accounts and certificates. Running `./install` again doesn't delete it.

Other ways to install it: `./instalar` (in Spanish), `./install --folder DIR --port N` (folder and port), or without questions, using an answers file ([INSTALAR-CON-IA.md](INSTALAR-CON-IA.md)).

---

## 5. In a virtual machine

It's a good way to try it: it doesn't touch your system, and you can delete it whole if you're not convinced. VirtualBox, VMware, Proxmox, KVM, UTM or another will do.

1. **Create the machine** with 64-bit Debian or Ubuntu Server, 4 processors, 8 GB of memory and 40 GB of disk.
2. **Set the network to bridged mode.** This is the most important part: it gives the machine an IP on your network, so your phone can get in. With NAT, the default in VirtualBox and KVM, only the computer running it can.
3. **Give it a fixed IP.** A reservation in your router is enough. The certificate is valid for the IP you installed with.
4. **Log in to the machine** and install:

   ```bash
   sudo apt update && sudo apt install -y git curl
   git clone https://github.com/forkear/hmi-oss.git hmi && cd hmi
   ./install
   ```

5. **The model goes outside the virtual machine**, because the graphics card can hardly ever be used from inside. If it runs on the host computer, give HMI that computer's IP on your network (`http://192.168.1.20:8080/v1`), and make the server listen on the network.
6. **Open** `https://MACHINE-IP:8443` from another device.

Take a snapshot right after installing: if something goes wrong, you can return to that point.

An LXC container in Proxmox may work with *nesting* enabled, but it hasn't been tested. Use a virtual machine.

---

## 6. Accounts and roles

The Owner adds people in **More → Accounts and permissions**. Each has a username, a chat of their own and a role:

| Role | Can |
|---|---|
| **Owner** | do everything: models, agents, accounts, skills and the system |
| **Lead** | create projects, set their direction, hold meetings, approve and assign tasks |
| **Developer** | talk to the main agent, comment on tasks and request changes |
| **Viewer** | only look |

Permissions are enforced by the app on every request, not by the agent: talking the agent into something doesn't get around them.

- **The language** is each person's choice, in Accounts and permissions → *My account*. The main agent answers them in it. Tasks, meetings and reports, which belong to everyone, come out in the installation's language.
- **What the agent remembers about you** (how you like to be spoken to, what you do) can be seen and deleted in the same place. When it notes something down it tells you, and you can make it forget right then. It never uses it with anyone else.
- **Changing your password** closes your other sessions. **Removing** someone deletes their keys and their notes.
- **Who can type commands** in the projects' terminal is up to the Owner, in the same place: from Developers to nobody. Everyone else can still run the programs and answer them.

**Two-factor** is optional and worth turning on, especially for the Owner's account: as well as your password, logging in asks for a 6-digit code that only exists on your phone. Turn it on in Accounts and permissions → *Two-factor*.

1. Install an authenticator app on your phone, such as Google Authenticator.
2. **On a computer**, scan the QR code with that app. **On the phone itself** you don't need to: tap *Add to my authenticator app*. If nothing opens, copy the key and paste it into the app.
3. Type the code it shows and keep the 8 backup codes **somewhere other than that phone**: if you lose it, you log in with one of those. Each one works once.

If someone lost their phone and doesn't have the codes, it's sorted out on the machine, without stopping the agents:

```bash
./hmictl two-factor                  # who has it
./hmictl two-factor remove USER      # they log in with just their password
./hmictl two-factor require USER     # they link their phone the next time they log in
```

The last two close any sessions they have open.

---

## 7. Addresses and certificate

You don't need a domain. Right after installing, you get in through the machine's IP:

| | By IP (as it comes) | With your own domain (optional) |
|---|---|---|
| The app | `https://192.168.1.50:8443` | `https://hmi.home.lan` |
| A project's preview | `https://192.168.1.50:8450` to `8469` | `https://p-shop.home.lan` |

If the machine has a firewall, open those ports to your network.

**The certificate.** Browsers only allow the microphone and camera over a secure connection, so HMI creates its own certificate. The first time, the browser warns that it doesn't know it: you install it once on each device from `https://192.168.1.50:8443/ca.html`, which explains how. It's only valid for local network addresses.

**If the IP changes**, remake the certificate with the new one. The devices don't need anything:

```bash
docker exec hmi-app python -c 'import os, pathlib; from hmi.stack_init import certs; certs(pathlib.Path(os.environ["HMI_HOME"]), ["192.168.1.60"])'
./hmictl restart hmi
```

**From outside your home**, connect with a VPN to your network (WireGuard, Tailscale or another). Don't open the ports on your router.

### With nginx and your domain

If you already have nginx and a certificate that covers the domain, for example `*.home.lan`:

```bash
sudo deploy/instalar-nginx.sh --dominio hmi.home.lan \
     --cert /path/certificate.crt --key /path/key.key --vistas home.lan
./hmictl start
```

The script tests the configuration before applying it: if it fails, nothing is touched. Your DNS must point `*.home.lan` to the machine (in dnsmasq, `address=/home.lan/192.168.1.50`). Many home routers don't allow wildcards: in that case keep using the IP, everything works the same.

---

## 8. On the phone

It installs like any other app, with its own icon:

**iPhone** (with Safari)

1. Open `https://192.168.1.50:8443/ca.html`, download the certificate and install it in Settings → General → VPN & Device Management.
2. Turn it on in Settings → General → About → **Certificate Trust Settings**. Without this step neither the microphone nor the app will work.
3. Open HMI and tap Share → **Add to Home Screen**.

**Android** (with Chrome)

1. Download the certificate from `/ca.html` and install it in Settings → Security → Credentials → CA certificate.
2. Open HMI and choose **Install app** in Chrome's menu.

To get notifications with the app closed: **More → Notifications**. On iPhone this only works with the app installed on the home screen.

---

## 9. First steps

1. **Say hello.** If the agent answers, the model is properly connected. If not, see [Common problems](#14-common-problems).
2. **Test the model** in **More → Models → Test**. It checks whether it answers, how fast, and whether it can use tools.
3. **Add agents** in **Team**, or ask for one: "add a developer called Nova". One that programs is enough to start.
4. **Ask for something small and specific**: "make me a page with a clock and a button to change the background color". The agent creates the project, shows you the plan and waits for your go-ahead.
5. **Watch it work** in **Status**, and see the result in **Projects → Preview**.

The more specific the request, the better the result. Say what you don't want too, and when you'd call it finished.

---

## 10. Screen by screen

![Chatting with the main agent](../img/en/tel-charla.webp)

### Chat

- **Write**: Enter starts a new line and the button sends (on a keyboard, Ctrl or ⌘ + Enter). Anything you haven't sent is kept.
- **Talk**: a voice note, or **conversation** mode, hands-free: you talk, it answers and listens again. If you interrupt it, it stops talking.
- **Show**: a photo from the camera or the gallery. A model that can see describes it, and the image isn't stored.
- **Terminal**: what the agent does while it answers. Secrets are hidden.
- **Conversations**: search, rename, delete, or *Summarize and continue*, which opens a new one with the important parts of the last.
- **Its look** is chosen in More → the agent: the little robot, or four simple styles that use less battery.

### Projects

![A project's screen](../img/en/tel-proyecto.webp)

Each project is a folder with its history of changes. To create one, tap **New project** and say what you want, by talking or writing: HMI suggests the name, the type, who works on it and the priorities. You review it and create it. **Create and start** also drafts the first tasks for you to review. You can fill it in yourself, and if you have many projects, there's a search box at the top.

The type sets what it delivers:

| Type | What it delivers |
|---|---|
| **Static website, Flask, Django, FastAPI** | a website or an application, with a preview |
| **Console program** | a program, a command or a script, to run in a terminal inside the app |
| **Research and documents** | reports with their sources |
| **3D parts and drawings (CAD)** | parts in STL for printing, measurements, and drawings in SVG and DXF |
| **House plans** | sheets in PDF, DXF with dimensions and the 3D model |

From the project you can see files, PDFs and 3D models without leaving the app. You can download everything as a ZIP, call a team meeting, go over past ones, push it to a Git repository or change its type. The pencil at the top renames it. You can also [import one that already exists](EQUIPO.md#7-importing-an-existing-project).

**Not sure what to make?** In **What shall we do next?**, at the top of the list, the team proposes new projects. If you approve one, it sets it up and carries on by itself until it's finished: [how it works](EQUIPO.md#letting-the-team-propose-projects).

**For a program**, just say what it does and, if it matters to you, in which language: "a bubble sort in C that shows every step", "my own grep in Rust", "a Bash script that tells the weather".

![A program in C, in the app's terminal](../img/en/tel-consola.webp)

- **Run** compiles it and runs it. Add options next to it; if it asks you something, answer below. The examples the team leaves are one tap away.
- **If it fails**, *Ask the team to fix it* drafts the task with the error. Before delivering it, HMI compiles it and runs those examples.
- **Open the terminal** lets you type commands in the project's folder. On a phone, tap it to use it full screen. It closes when you leave and starts clean the next time, unless a program is running. Whatever you save in the project's folder stays.
- **Languages**: C, C++, Python, JavaScript, Bash, PHP, Ruby, Perl and Lua are included. Go, Rust, Java and C# (.NET) are downloaded the first time a project uses them: you see the progress, and the agents start when it's ready.
- **It runs isolated**, in a container that only sees that project's folder. It can reach the internet over http and https, but not your network. Programs with windows aren't supported.

**For a house**, just say which rooms you want and whatever else you know: "a two-story beach house, three bedrooms, the main one with its own bathroom, and the living room facing the sea". HMI places the rooms, doors, windows and stairs, and makes sure the measurements add up. It's a preliminary design to discuss with a professional, not a plan to build from.

![Plans for a house](../img/en/tel-planos.webp)

### Tasks

The work queue: what's being done, what's waiting, roughly how long it has left, and what needs your decision. The ones in progress are grouped by project.

To add one, tap **New task** and describe it, by talking or writing: it's split into parts, and each goes to the right agent on the project's team. You review it before assigning it.

In each task you see the request, the steps, the result and how it was checked. You can comment, request changes, pause it, give it to another agent or stop it.

### Team

It has three tabs:

- **Org chart**: the main agent at the top and the others grouped by role, by model or by project. Each with its role's icon, its model and what it's doing.
- **Performance**: tasks finished per day and how the agents compare: how many they did, how many came out right the first time, how long they take and how often they get stuck.
- **Tips**: what's worth a look, such as an agent that hasn't worked in a long time or a model that isn't answering. It changes nothing by itself.

Tap an agent to see what it's doing, its settings and its **History**: when it changed models and why. How they work is in [The team of agents](EQUIPO.md).

### Status

The whole system, live. Choose how you see it in **More → How Status looks**: a simple animation, a space one, or a **dashboard** with numbers and charts.

![The Status dashboard](../img/en/tablero.webp)

### More

| | |
|---|---|
| **The main agent** | its name, look, voice, model and memory |
| **Models** | your servers, the free ones and your accounts; test them and choose the context |
| **Skills** | what the agents know how to do; view them, turn them on and add your own |
| **Voice** | each agent's voice and how you're heard |
| **Notifications** | when to hear about tasks |
| **Accounts and permissions** | who gets in, your language, your password, two-factor, who uses the terminal and the keys for other assistants |
| **System** | whether everything works, temperature, disk space, versions and scheduled tasks |
| **Background** and **Glass** | the picture behind the app (Tron, Code, City or none) and how see-through the panels are, on each device. On Automatic, a slow phone switches to simple glass by itself |
| **Statistics** | how much each agent uses and which model does better |
| **Help and guides** | these guides, with search |

---

## 11. Everyday use

On the HMI machine, inside the folder you cloned. Every command also has a Spanish name, and both always work:

```bash
./hmictl                   # the commands, and how it's doing
./hmictl status            # what's running
./hmictl doctor            # checks everything and says how to fix it
./hmictl logs hmi          # the messages (hmi, hermes, guard, proxy, postgres)
./hmictl restart           # restart everything, or one service: ./hmictl restart hermes
./hmictl stop              # stop; and ./hmictl start to start
./hmictl two-factor        # who has it, and remove it if someone lost their phone
./hmictl clean             # delete old images (with --cache, also what Docker kept for building)
```

- **Restarting cuts off whatever is being done.** Check first that no tasks are running.
- **Disk space** can also be freed from the app, in **More → System → Free up space**. It never touches projects, chats or backups.

---

## 12. Updating, backing up and going back

**HMI.** Nothing updates by itself. From the app, in **More → System → Versions**, or with:

```bash
./hmictl update
```

First it makes a quick backup of what a new version could break: chats, accounts and settings. The last three are kept.

**Full backups**, with your projects:

```bash
./hmictl backup            # make one
./hmictl backups           # list them
./hmictl restore NAME      # go back to one
```

They're stored in `~/hmi-respaldos`, and the ones you make are never deleted automatically. Copy them to **another disk** now and then: they contain keys, so keep them somewhere safe.

**OpenCode**, the program the agents work with, is updated with a button on the same screen. It's tested before being used, and you can go back to the previous one.

**Hermes**, the main agent's program, is changed from the machine:

```bash
./hmictl update hermes
./hmictl rollback hermes   # the previous version, with the data from that moment
```

The new version is tested with a copy of your data before anything changes. Going back loses the chats and tasks made after the change; your projects aren't touched.

---

## 13. Security and privacy

**What leaves your network.** With a model of your own and the included voices, nothing you say. What goes out is what you choose:

- With an **online model**, whatever the agent using it reads and writes. The app shows this for each agent.
- With an **online voice service**, the text it speaks.
- When an agent **searches the web**, what it searches for.
- To **look for new versions and download voices**, ordinary requests, without your data.

HMI doesn't send usage statistics, and there's no account to create anywhere.

**How it's protected:**

- Project code runs in containers without special permissions, which can't see your machine or your network. Details in [The isolated environment](EQUIPO.md#12-the-isolated-environment).
- Passwords are stored in a form they can't be recovered from, and failed attempts are slowed down.
- Each person can add [two-factor](#6-accounts-and-roles): their password alone won't get anyone into their account.
- Risky commands from the main agent ask for permission.
- Images from the internet that show up in the chat only open if you tap them.

**What you should take care of:**

- Don't publish HMI on the internet: use a VPN.
- Turn on two-factor, at least for Owner accounts.
- Set a spending limit on your online model accounts. The agents use that key to work.
- Before turning on a skill written by someone else, read it. The app flags signs of danger, but finding none doesn't guarantee it's safe.

---

## 14. Common problems

Always start with `./hmictl doctor`: it checks everything and says how to fix what fails.

| What happens | What to do |
|---|---|
| The page doesn't open | `./hmictl status`. If it's running, check the IP, the firewall and, in a virtual machine, that the network is in bridged mode. |
| "Your connection is not private" | The certificate isn't installed on that device ([section 7](#7-addresses-and-certificate)). |
| The microphone or camera don't ask for permission | Same thing: the certificate is missing. On iPhone, it still has to be turned on in the trust settings. |
| The agent doesn't answer | Test the model in More → Models. Most often the server is off or only listens on its own machine ([section 3](#3-the-model)). |
| It answers very slowly | More → Models → Test shows the speed. A model that doesn't fit entirely in the graphics card is several times slower. |
| There's no sound | Tap the screen once: browsers don't play anything before that. Check that the voice is on at the top. The first voice downloads by itself after installing and needs internet. |
| A task is blocked | Open it: it says why. If it asked something, answer and tap **Unblock**. |
| An agent is working with another model | Its own stopped answering and it carried on with another. The reason is in Team → the agent → History. |
| Agents repeat themselves or lose their way | The model is too small for the task, or has too little context. Ask for smaller things or try another model. |
| The disk is almost full | More → System → Free up space, or `./hmictl clean --cache`. |
| I forgot my password | Another Owner account can change it in Accounts and permissions. If there isn't one: `./hmictl password`, on the machine. |
| I lost the phone I use for two-factor | Log in with a backup code. If you don't have them: `./hmictl two-factor remove USER`, on the machine. |
| It won't accept the two-factor code | It has to be the one showing right now, and each one works only once. Check that your phone sets its clock automatically. |
| A program was stopped because of the disk | It went over the 5 GB limit. What it wrote in the project's folder is still there: delete what you don't need. The limit is set with `HMI_DISK_CAP`: see the [technical guide](TECNICO.md#7-settings). |
| Docker: "permission denied" | Log out and back in: your user has only just been added to the `docker` group. |
