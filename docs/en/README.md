# HMI

[Español](../../README.md) · **English**

Your own team of artificial intelligence agents, at home or at work. You talk to a main agent, by text or by voice, and it shares out the work among other agents that program, research, write, design 3D parts or draw floor plans. You watch it all live from your phone or computer.

It runs on a machine of yours and uses the models you choose: the ones on your network, online ones, or both. It's free software, under the MIT license.

![HMI on a computer: the team's status](../img/en/tablero.webp)

| On the phone | A project | Plans for a house |
|---|---|---|
| ![Chatting with the main agent](../img/en/tel-charla.webp) | ![A project's screen](../img/en/tel-proyecto.webp) | ![The plans, inside the app](../img/en/tel-planos.webp) |

## What it does

- **You talk to it.** Text, voice notes or hands-free. It answers out loud, with a little robot that reacts.
- **It works as a team.** The main agent makes a plan, shows it to you and hands out the tasks. The ones that don't depend on each other run at the same time, as far as your models allow.
- **It has ideas too.** The team meets, votes on improvements and carries on by itself. Ask it for ideas and it proposes new projects: you choose which, and you can stop it whenever you like.
- **It checks what it delivers.** It runs the tests, opens the app in a browser and compares the result with what you asked for. If something fails, the agent fixes it.
- **It doesn't sit idle.** If a model runs out of quota or goes down, the task carries on with another of yours. If an agent keeps repeating itself, it's stopped and retried.
- **It does more than programs.** Websites and applications with a live preview, console programs in C, Python, Go, Rust, Java or C# with their terminal, reports with sources, parts for 3D printing, and house plans in PDF and DXF with their model.
- **It's isolated.** Project code runs in containers that can't see your machine or your network.
- **It's for several people.** Each with their own account, role, chat and language (Spanish or English).

## What you need

| | |
|---|---|
| **A machine that's always on** | Linux or macOS (on Windows, WSL2 with Ubuntu), virtual ones too. 4 cores, 8 GB of memory and 40 GB of disk. **No graphics card needed.** |
| **A language model** | One of your own, on that machine or another (llama.cpp, Ollama, LM Studio, MLX…), or an online one compatible with the OpenAI API. It should be able to use tools and have a context of 64,000 tokens or more. |
| **Docker** | If it's missing, the installer installs it. |

HMI doesn't include or install models: it connects to the one you point it at. For your own model, a 16 to 24 GB graphics card works well.

## Installation

```bash
git clone https://github.com/forkear/hmi-oss.git hmi && cd hmi
./install
```

The installer asks for your model's address and your account, and at the end tells you which address to open. The first time takes a few minutes. You can run it again without losing anything.

Step-by-step instructions, including for a virtual machine, are in the [user guide](GUIA.md#4-installation). If you'd rather have an AI agent do it, give it [INSTALAR-CON-IA.md](INSTALAR-CON-IA.md).

After that, for everyday use:

```bash
./hmictl              # all the commands
./hmictl doctor       # checks everything and says how to fix what fails
./hmictl update       # get the new version; your data stays
```

## Documentation

| | |
|---|---|
| [How to use it](GUIA.md) | Installing it, using it on the phone, every screen, backups and common problems |
| [The team of agents](EQUIPO.md) | Tasks, models, projects, meetings, skills and isolation |
| [How it works inside](TECNICO.md) | Architecture, code, settings and how to contribute |
| [What's next](HOJA-DE-RUTA.md) | The roadmap |
| [PDF manual](../manual/HMI-handbook.pdf) | The first two guides, for reading offline |

The guides are also inside the app, under **More → Help and guides**.

## Project status

This is a **beta** (0.9): it's used every day, but so far it has been installed on few machines. If something fails, report it along with what `./hmictl doctor` says.

It's made for your own network. **Don't publish it on the internet**: to use it from outside, connect through a VPN. Agents make mistakes, and house plans are preliminary designs: building needs a professional.

## License

[MIT](../../LICENSE). It's built on [Hermes Agent](https://github.com/NousResearch/hermes-agent), [OpenCode](https://github.com/sst/opencode), [Piper](https://github.com/OHF-Voice/piper1-gpl), [Whisper](https://github.com/openai/whisper), [three.js](https://threejs.org) and other free projects, each with its own license: the full list is in [THIRD-PARTY-LICENSES.md](../../THIRD-PARTY-LICENSES.md). Piper is under GPL-3.0; the rest of what's installed with the app is permissive.
