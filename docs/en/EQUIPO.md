# The team of agents

How the agents work, how to choose their models and what to do when something gets stuck. To install and use the app, see [How to use it](GUIA.md).

## Contents

1. [Who's who](#1-whos-who)
2. [A task, step by step](#2-a-task-step-by-step)
3. [Agents and their roles](#3-agents-and-their-roles)
4. [Models](#4-models)
5. [How many work at once](#5-how-many-work-at-once)
6. [When something gets stuck](#6-when-something-gets-stuck)
7. [Importing an existing project](#7-importing-an-existing-project)
8. [Direction and meetings](#8-direction-and-meetings)
9. [Skills](#9-skills)
10. [Voices](#10-voices)
11. [Usage](#11-usage)
12. [The isolated environment](#12-the-isolated-environment)
13. [Connecting other assistants](#13-connecting-other-assistants)

---

## 1. Who's who

| | What it does |
|---|---|
| **The main agent** | Talks to you. Understands the request, makes the plan, hands out the tasks and tells you how they're going. It doesn't program. |
| **The team's agents** | Do the tasks. Each has a role, a personality, a model and a voice. They work with OpenCode, a program specialized in writing code. |
| **HMI** | Sets the rules: runs each task in isolation, checks the result, shares out each model's turns and stops whatever gets stuck. |

The team's agents don't talk to each other directly. They coordinate through what each task leaves in writing, the plan, and the meetings.

---

## 2. A task, step by step

1. **The plan.** You tell the main agent what you want. If it takes several tasks, it makes a plan: who does what, what can run at the same time and what the parts must agree on. Before showing it to you, HMI compares it with what you asked for, so nothing is missing.
2. **Your go-ahead.** Nothing starts until you say yes.
3. **The queue.** Each task waits for the ones it needs first and for its model to have room.
4. **The work.** The agent gets the request, the project's direction, what earlier tasks left and your comments. You can follow it live.
5. **The check.** HMI does it with programs, not by taking the agent's word: the code has no errors, the tests pass, the app opens in a browser, a part measures what was asked, or the floor plans add up. If it fails, the agent fixes it, up to three times.
6. **The end.** You get a summary, a save in the project's history and a second comparison with what you asked for. If something doesn't match, you see it in the task.

| State | What it means | Do you need to do anything? |
|---|---|---|
| **Queued** | waiting for its turn, a model or another task | no |
| **Working** | an agent is doing it | no |
| **To review** | it finished and asks for your approval | yes: approve or request changes |
| **Blocked** | it couldn't go on, and says why | yes: answer and **Unblock** |
| **To be defined** | it got stuck twice on the same thing | yes: clarify the request and put it back in the queue |
| **Done** | finished and checked | no; if you want something different, **Request changes** |

---

## 3. Agents and their roles

They're added from **Team**, or by asking the main agent: it proposes, you confirm.

| Role | What for |
|---|---|
| **Developer** | programming and fixing |
| **Researcher** | searching the web and cross-checking, with sources |
| **Writer** | writing and correcting texts |
| **Computer security** | reviewing code and settings; it reports, it doesn't change anything |
| **Vision** | looking at screenshots and images and saying what looks wrong |
| **Architect** | laying out a house and delivering its plans and model |
| **3D designer** | modeling parts for printing, and scale models |
| **Custom** | whatever you write |

The role gives it the instructions of its specialty. You change it in the agent's page → **Settings**, along with its personality, its voice, its skills and how much it thinks before answering. Removing an agent keeps a copy for 30 days.

---

## 4. Models

They're all in **More → Models**, from three sources:

| | Where it runs | What you need |
|---|---|---|
| **Your servers** | on your network | the address. llama.cpp, Ollama, LM Studio, MLX and anything compatible with the OpenAI API will do |
| **Free from OpenCode** | on the internet | nothing; they have a quota shared among all of them |
| **Your accounts** | on the internet, paid | the key for OpenRouter, DeepSeek, Anthropic, OpenAI, Google, Groq, Mistral, xAI or OpenCode Zen |

Each agent's page has two fields:

- **Codes with**: the model it works with.
- **Looks with**: the one it uses to see images, if its own can't.

**Testing a model** (More → Models → the model) really checks whether it answers, how fast, whether it uses tools and whether it can see images.

**The context** is how much text it can keep in mind. You choose it in the model's page. More isn't always better: small models start repeating themselves after some 50,000 to 90,000 tokens. 64,000 is a good start. The same screen shows how tasks did with each value.

**A daily spending cap** can be set on each paid account. When it's reached, the agent carries on with one of your servers, or waits.

### If a model stops answering

It may run out of quota or credit, be turned off, or be loaded with too little context. HMI recognizes the reason, keeps what's done and carries on with another: one of your servers first, and if it was a free one, another free one. When the chosen model is back, the agent returns to it.

**Never the other way around**: an agent working with a model of yours never moves by itself to an online one or a paid one. Every change, with its reason, is in Team → the agent → **History**.

---

## 5. How many work at once

HMI works it out from what you have:

- On **each server of yours**, as many agents as requests it can handle at once, minus one on the main agent's server, so the chat doesn't wait.
- Agents using **online models** don't take up room on your servers: they work in parallel.

For example, with a single graphics card handling two requests, one agent works while you keep chatting. Add another server, or an agent with an online model, and two work at once.

If your server doesn't report how many requests it handles, write it down in **More → Models**, in the server's page. If two agents work on the same project at once, each does so on a copy and HMI merges the changes at the end.

---

## 6. When something gets stuck

HMI watches every step:

- **It repeats itself**: if it does the same thing five times in a row, it's stopped and told what not to repeat.
- **No sign of life** for ten minutes: it's stopped and resumed.
- **It failed**: it's retried automatically twice before asking for help.
- **The machine restarted**: tasks go back to the queue.

When it really needs you, the task is **blocked**, says why, and you get a notification. Open it, answer in a comment and tap **Unblock**. If the same problem comes back, it often helps to split the request into smaller parts, give an example or try another model.

---

## 7. Importing an existing project

In **Projects → Import**, from a folder on the machine (Owner only) or from a Git repository, public or private.

- **Your original isn't touched.** The team works on a copy, on a branch called `hmi`, with one commit per task.
- **What's yours is respected**: if there's an `AGENTS.md`, the agents follow it. Whatever was already failing doesn't hold tasks back.
- **`.env` files never go to git**, but agents can read them: use a development one, without real keys.

For the app to see a folder of yours, once, on the machine:

```bash
./hmictl importar-desde ~/code
```

It's read-only, and only for the app: the agents don't see it.

**To take the work with you**: in the project → **Settings → Code** there's the exact command if it came from a folder, or *Push now* if it came from a repository. *Bring in what's new* adds whatever you've changed yourself.

**Limits**: automatic previews only for static websites, Flask, Django and FastAPI. Up to 3 GB or 200,000 files. No submodules or Git LFS. Agents can't reach the databases on your network.

---

## 8. Direction and meetings

**The direction** is what the team should always know about a project: the goal, the priorities, what not to do and when it's finished. You write it in its Settings or tell the main agent. It guides every task and every meeting, and the agents can't change it.

**In a meeting** each agent tells what it did, proposes ideas and rates the others' from 1 to 5. You hear them, each with its own voice. At the end you decide which proposals become tasks, by tapping them or by talking ("approve one and three"). Minutes are kept, and you can listen to the meeting again.

**Automatic ones** are set up in the project and have no sound:

- **At fixed times**, on the days and hours you say.
- **When there's no work left**: the team meets, proposes, works and meets again, until there's nothing left to do.

The best proposals are approved automatically: by default, up to three per meeting, scoring 3.5 or more. You can change both values. The ones that fall short are left for you to decide. To avoid endless reviews, there's at most one audit per meeting, and none if there's no new code.

**The automatic flow** (project Settings) has another agent review each finished task and gets whatever it objects to fixed.

---

## 9. Skills

A skill is a text with instructions for doing something a certain way: your company's style, how a report is put together, how to use a tool. They're in **More → Skills**:

- **View them**: they're text, you can read them whole.
- **Turn them on or off** for the main agent, for everyone who programs, or in a single project.
- **Add your own**: write them there, upload them or bring them from a Git repository. They start turned off.

Before you turn one on, the app looks for signs of danger: reading keys, sending data out, deleting things, hiding text or asking to ignore the rules. It shows you the line, and you can ask your own model to explain the skill. **Finding no signs doesn't guarantee it's safe**: if someone else wrote it, read it.

Skills that come inside a project stay off until an Owner approves them. If one has the same name as one of yours, yours is used. And if it changes after being approved, it turns itself off.

---

## 10. Voices

Each agent has a voice, chosen in **More → Voice** or in its page:

| | Where it runs | What you need |
|---|---|---|
| **Piper** | in HMI, without internet | nothing: the catalog has over 180 voices in dozens of languages |
| **A voice server** | wherever you have it | its address; anything using OpenAI's format will do, such as Kokoro-FastAPI |
| **ElevenLabs** | on the internet, paid | your key |

Paid ones have a monthly character cap. If a service fails or reaches its cap, Piper speaks. Each Piper voice has **its own license**, linked in the list: some don't allow commercial use. The ones installed by default do.

**To hear you** it uses a Whisper that runs on the same machine. If you have a faster transcription server, choose it in More → Voice → *What listens to you*.

---

## 11. Usage

Models measure text in **tokens**, little pieces of words. **More → Statistics**, and each project and each agent, show how many were used:

- **Read** and **wrote**: new text.
- **Reread**: what's sent again at each step, which costs much less.
- **Cost**: in dollars, only for paid models with a known price. It's what HMI spent, not your whole account.

**To compare models**, look first at how many tasks went well the first time. The one that uses the least isn't always the one that works best. With fewer than eight tasks, the app warns that it's too soon to compare.

---

## 12. The isolated environment

An agent may install a package with malicious code, or run a command it read on a web page. That's why nothing it does runs directly on your machine:

- **One container per task**, without special permissions, with memory and processor limits. It sees the project's folder and nothing else.
- **A single way out to the internet**, through a proxy that doesn't let it reach your network. Your model servers are the exception.
- **A guard** is the only one that handles Docker. It only allows work containers with those rules to be created and refuses everything else.
- **A firewall** (on Linux) stops the containers from connecting to your machine. The installer offers it, and `./hmictl doctor` checks that it's there.

**What it doesn't prevent**: an agent can damage its own project's files (that's why every task is saved in the history), and it can read the key of the online model it works with. Use keys with a spending limit.

A project can ask for a **PostgreSQL** database: HMI creates one for it, separate from the others.

---

## 13. Connecting other assistants

HMI speaks **MCP**, so another assistant (Claude, OpenCode, your own Hermes) can see your projects and give the team work.

In **More → Accounts and permissions → Connect an assistant** you create a key. The assistant uses it at `https://YOUR-HMI/mcp`, with the header `Authorization: Bearer KEY`, and has the same permissions as your account. You delete the key in the same place.
