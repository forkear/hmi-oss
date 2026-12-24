# How the team of subagents works

What happens inside when the main agent (Aurora, in the examples) hands work to a subagent: who does what, how a local model's
working memory is looked after, what each one can and can't touch, and what it takes to install it on another machine.

> In short: the subagents work with **OpenCode**, each with its own memory, and HMI verifies what they deliver. As many work at
> once as your model servers allow; on a single GPU, **one at a time**. All the projects' code runs **inside Docker
> containers**, with no access to your machine or your network.

The `equipo` command, its subcommands and its options are in Spanish; so are the agents' internal instructions, although they reply and write in the language of the installation.

## Contents

1. [The pieces](#1-the-pieces)
2. [A task, step by step](#2-a-task-step-by-step)
3. [A task's states and the flow](#3-a-tasks-states-and-the-flow)
4. [`equipo programar` and `equipo revisar`](#4-equipo-programar-and-equipo-revisar-agents-on-the-hermes--opencode-engine)
5. [Taking turns: one GPU, one subagent at a time](#5-taking-turns-one-gpu-one-subagent-at-a-time)
6. [Working memory (context)](#6-working-memory-context)
7. [Powers: each agent's skills and tools](#7-powers-each-agents-skills-and-tools)
8. [Loops and stuck tasks](#8-loops-and-stuck-tasks)
9. [Tasks that depend on others](#9-tasks-that-depend-on-others)
10. [Isolated environment (Docker) and firewall](#10-isolated-environment-docker-and-firewall)
11. [What it takes to install it](#11-what-it-takes-to-install-it)
12. [Where everything is kept](#12-where-everything-is-kept)
13. [Meetings: balancing the proposals](#13-meetings-balancing-the-proposals)
14. [Models: servers, free ones and accounts](#14-models-servers-free-ones-and-accounts)
15. [The Docker guard](#15-the-docker-guard)
16. [The visual reviewer: thinks with one model, looks with another](#16-the-visual-reviewer-thinks-with-one-model-looks-with-another)
17. [The meeting on screen, and finished projects](#17-the-meeting-on-screen-and-finished-projects)
18. [The main agent coordinates, it doesn't code](#18-the-main-agent-coordinates-it-doesnt-code)
19. [Architecture 3: direct OpenCode, verification, MCP, episodes and notifications](#19-architecture-3-direct-opencode-verification-mcp-episodes-and-notifications)
20. [Importing a project that already exists](#20-importing-a-project-that-already-exists)
21. [Voices: languages and services](#21-voices-languages-and-services)
22. [Usage, models and how much each agent thinks](#22-usage-models-and-how-much-each-agent-thinks)

---

## 1. The pieces

| Piece | What it is | What it does |
|---|---|---|
| **Main agent** | Hermes's main profile | Talks with you, creates projects, hands out tasks, follows progress and tells you about it. Uses HMI's tools through MCP (section 19). |
| **Subagents** | HMI records (`~/hmi/data/crew/<name>`: description, personality, server and model), each with a role (development, security, research, writing, vision) | With **direct OpenCode** (the recommended engine, section 19): OpenCode does each task with the agent's personality and HMI verifies it with tests. Older ones can stay as Hermes profiles that ask OpenCode for the code. |
| **Hermes's kanban** | The task board (`~/hmi/hermes/kanban.db`) | Queue, dependencies, who works on what. Tasks for agents with direct OpenCode are picked up by HMI's worker; those for Hermes profiles, by Hermes's dispatcher. |
| **OpenCode** | An agent specialized in code | Writes and reads the projects' code, in an isolated container. |
| **HMI** | This app | Shows you everything, runs and verifies the agents' tasks, shares out each server's slots and makes sure nobody stays stuck. |
| **Model server** | llama.cpp (or another OpenAI-compatible one); it can be on another machine | Everyone's "brain". There can be several: each agent chooses which one it thinks on. |

## 2. A task, step by step

1. **Someone creates it**: you from HMI, the main agent by chat, or a team meeting. HMI adds the **rules** on how to work (see 4)
   and the folder to work in (the project's, with its git).
2. **It queues** on the kanban. If it depends on another one, it waits for that one to finish.
3. **HMI's worker picks it up** (agents with direct OpenCode) when that agent's server has a free slot, or Hermes's dispatcher
   does (Hermes profiles).
4. **Work**: with direct OpenCode, OpenCode receives the agent's personality, the request, what the previous tasks left and the
   comments, and reads the project's direction (`AGENTS.md`) by itself. A Hermes profile, instead, calls `equipo programar` or
   `equipo revisar` as many times as needed.
5. **It's verified with code** (direct OpenCode): syntax, tests and, if the project shows something, that the app starts and
   loads in the browser without errors. If it fails, the agent fixes it (up to 3 rounds).
6. **It finishes**: the task is closed with the summary and the verification as a comment (or is blocked, with the reason). HMI
   makes a commit in the project's repository and lets you know (on your phone too, section 19).

Meanwhile, HMI watches every step: if the subagent repeats the same thing, it stops it (see 8).

## 3. A task's states and the flow

| State | What it means | Do you have to do anything? |
|---|---|---|
| **Queued** | Waiting for its turn, or for another task it depends on to finish. | No |
| **Preparing** | It's an analysis task: OpenCode is reading the code and putting together the report for the agent (see 4). It starts when nobody is working. | No: it's released by itself |
| **Working** | An agent is doing it. | No |
| **Blocked** | It stopped: the agent asked something, or HMI stopped it because of a loop (see 8). | If HMI stopped it for the first time, no: it retries once by itself. If the agent asked something, yes: answer and unblock it. |
| **To be defined** | It got stuck **twice** for the same reason and Hermes set it aside (`triage`). Neither it nor the ones that depend on it move forward. | **Yes**: "Back to the queue", with a note if you like |
| **To review** | The agent finished and asks for your approval. | Yes: approve or request changes |
| **Done** | Finished (HMI makes the commit in the project). | No |

```
The task is created
   ├─ is it an analysis? ──► Preparing (OpenCode reviews) ─┐
   └─ if not ──────────────────────────────────────────────┤
                                                           ▼
                                           Queued ──► Working ──► Done
                                                           │
                                     gets stuck or repeats │
                                                           ▼
                                                        Blocked
                                     1st time: HMI retries it by itself
                                     (if it's an analysis, it goes through Preparing)
                                                           │
                                       2nd time for the same reason
                                                           ▼
                                                     To be defined ──► you: "Back to the queue"
                                                                       (if it's an analysis, it goes through Preparing)
```

**A real case**: two security audits had been stuck for hours because the agent was reading the code by hand. With the
pre-review, each one finished in 1 or 2 minutes, and the chain that depended on them (consolidating the report, the fixes,
updating NOTAS.md) went on by itself. The last audit was an old one, created before the pre-review existed: it started without a
report, went back to reading by hand, the reread detection stopped it after 6 minutes (it used to be 25 or more), and since it
had already got stuck the day before it ended up "To be defined". When sent back to the queue it went through "Preparing" and
finished in 5 minutes.

## 4. `equipo programar` and `equipo revisar` (agents on the Hermes + OpenCode engine)

These are two HMI commands (`scripts/equipo`) that **call OpenCode**: "program" and "review". They are the go-between: they put
together the request for OpenCode, run it, and give the subagent back a short answer with the **NEXT STEP** (`SIGUIENTE PASO`),
so the subagent never has to read all the code itself.

| | `equipo programar` | `equipo revisar` |
|---|---|---|
| OpenCode mode | write (`build` agent) | read only (`plan` agent) |
| What for | creating or changing code, styles, configuration, tests | understanding, reviewing or auditing code |
| What it returns | which files changed, the verification (syntax, tests) and the next step | a REPORT and the next step |

**How OpenCode runs:**

- **Each call opens a new process** (a container that is deleted when it finishes). OpenCode doesn't stay running in the background.
- **The conversation is kept per task.** The second call in the same task resumes the previous session, so it remembers what it
  did. Programming and reviewing keep separate conversations. A new task starts from scratch.
- The subagent waits for the answer: it isn't a live chat, it's request → result.

**The rules each task carries:**

- Every task carries the *mandatory rule*: the code is written by OpenCode with `equipo programar`; no writing code by hand and
  no calling `opencode` directly.
- **Analysis tasks** (the ones that start with review, audit, analyze, inventory…, and the security agent's tasks that aren't
  about programming) carry another rule **first**: the code is read by OpenCode with `equipo revisar`; no reading the project
  file by file, and no trying things out with hand-made Python scripts.
- If an old task doesn't carry the rules (for example, Hermes created it when splitting another one), HMI adds them when
  unblocking or requeuing it.

**Automatic pre-review (analysis tasks):** with a local model, the written rule isn't enough: the security agent ignored it and
went back to reading the code by hand. That's why the first step isn't left to the agent:

1. The analysis task is created on hold and shows as **"Preparing"** (it doesn't count as something waiting for your decision).
2. When nobody is working (it's the same GPU) and whatever it waits for has finished, HMI asks OpenCode, with `equipo revisar`,
   for the full analysis the task requests.
3. The REPORT is left as a comment ("REVISIÓN PREVIA") and the request gains a note: *write the deliverable with this report; if
   something specific is missing, `equipo revisar` just that*. The OpenCode session is the same, so it remembers what it read.
4. The task goes back to the queue by itself. If the review fails, it goes back anyway, with its usual rule.

It happens when the task is created, when it's unblocked or sent back to the queue, and before the automatic retry after a loop.
One review at a time; the state is kept in `data/prereview.json`.

**Why it matters:** in the real data, the development subagent (which always used `equipo programar`) got stuck 1 time in 109
runs; the security one, which read everything by hand, 10 out of 19. Reading by hand fills up the coordinating model's memory
and, past a certain point, it starts repeating the same command.

## 5. Taking turns: one GPU, one subagent at a time

With a single server with 2 sessions, **one task at a time** is worked on (the other session is left for chatting with the main
agent). HMI's worker counts the slots of **each server**, adding up the tasks of both engines; Hermes's uses
`kanban.max_in_progress` (HMI works it out, section 14). The main agent, the subagents and OpenCode share the same GPU; if several
worked at once, they would all go much slower or run out of memory. The tasks line up and, when one finishes, the next one starts.

With more GPUs (or a cloud model) that number can go up.

**Server settings we recommend** (llama.cpp, a 24 GB GPU, a 35B-A3B-type model at 4 bits):
`-c 163840 -np 2 -fa on --cache-type-k q8_0 --cache-type-v q4_0 --temp 0.6 --top-p 0.95 --top-k 20 --min-p 0
--presence-penalty 0.5`. Keeping the K part of the context memory at 4 bits makes the model "remember worse" in long chats; at 8
bits it's more faithful, and lowering the total context to 2 × 80K takes less room than 2 × 128K at 4 bits. Measured: reading
context doesn't change and the reply is ~15-20 % slower (the repetition penalty lowers the hits of speculative decoding).

**Server sessions (llama.cpp):** even though they take turns, the server should have **2 sessions** (`-np 2`), not a single
larger one:

- While OpenCode works, the subagent waits. With 2 sessions, the subagent's conversation stays loaded in one of them and goes on
  instantly when OpenCode finishes. With only 1, OpenCode pushes it out and the server has to reread the subagent's whole
  conversation (tens of seconds per call).
- The main agent (when you talk to it), the meetings and Hermes's summaries also use the server.
- More context per session doesn't help: a small local model degrades long before filling it (see 6).
- Optional: with `--kv-unified` (recent llama.cpp) the sessions share a single pocket of memory instead of having fixed halves.

## 6. Working memory (context)

Each one has its own working memory: they don't add up or compete, because they don't run at the same time.

| | What it takes at startup (measured) | What fills it afterwards |
|---|---|---|
| **Subagent** (Hermes) | ~21K tokens: tools ~15K (6.6K are the kanban's), Hermes's instructions ~4K, skills ~2K, personality and memory ~1K | the request, the commands and their output, OpenCode's answers |
| **OpenCode** | ~7.5K tokens (its instructions and tools) | the code it reads, the commands and the changes |

**Summarizing (compacting):** when the conversation gets close to the limit, each one replaces it with a summary and goes on.
Some detail is lost, but it isn't cut off.

- **Hermes** compacts at **75 %** of the memory it believes it has (with models under 512K it doesn't allow doing it earlier, even
  if the configuration says 50 %).
- **OpenCode** compacts when what's left free is less than its reserve for replying (`limit.output`).

**Why a lot of memory isn't a good idea with a local model:** the loops appeared between **50 and 90 thousand tokens**, with
plenty of room left. If the subagent believes it has 128K, it only summarizes at ~96K: already inside the zone where the model
repeats itself.

**The sliders** (More → *Working memory*):

- One for each model the subagents use and one for each OpenCode model. The limit goes **per model**: an outside model with 1M of
  context has its own (there the limit helps you spend less, because every reread token is paid for).
- Below each slider: how much it is and at how many tokens it summarizes.
- **Subagents:** stored as `model.context_length` in the `config.yaml` of each subagent that uses that model.
- **OpenCode:** stored in a **copy of OpenCode's configuration just for the team** (`data/opencode-team.json`, with
  `limit.context`). Your `~/.config/opencode/opencode.json` isn't touched: the copy is mounted for OpenCode inside the container
  (without a container, it goes through `OPENCODE_CONFIG`). With little memory, the reserve for replying shrinks by itself (a
  quarter of the memory at most, 4K minimum).
- It takes effect from the next task.

**Changes on the model server** (quantization of the context memory, temperature…): write them down with
`equipo memoria --servidor "what you changed"` and the statistics start a new group with that note, so before and after can be
compared even if the slider doesn't move.

**Statistics** (More → *Team statistics*): at the top, the configuration of **now** with its numbers; below, charts comparing each
period (every change of memory or of the server opens one) and a strip with one colored square per task. In detail: for each
combination of values, how many runs there were, what percentage finished well, how many were stopped by a loop or failed, the
average time, and how far the subagent's and OpenCode's conversations got. Every change starts a new group: to compare properly,
leave each value for about 20 tasks.

**To start with:** 64K leaves the subagent about 27K free for the task before summarizing (it summarizes at 48K). If you see it
summarizes too much and loses the thread, try 80K (it summarizes at 60K); if there are still loops, lower it.

By chat: `equipo memoria` (view) and `equipo memoria --subagentes 80K --opencode 64K` (change, main agent only).

## 7. Powers: each agent's skills and tools

Each subagent on the Hermes engine is a profile cloned from the main one, so it's born with **all** its skills and tools. On each
agent's page (Team → the agent → *Powers*) each one is switched on and off, showing how much room it takes and what the agent
will no longer be able to do.

- **Tools** (browser, web search, running Python, desktop control…): they weigh the most in the memory at startup. Each one shows
  how much is saved by turning it off (measured with the server's tokenizer). Terminal, files and skills can't be turned off:
  without them it can't work. They are stored in the profile's `platform_toolsets.cli`.
- **Skills**: for each one, Hermes only puts a line in the index (name and description); it reads the whole thing if it uses it.
  Turning them off saves little, but the agent gets less confused and doesn't see what isn't its business. They are stored in
  `skills.disabled`.
- **Private ones, off by default** in every new subagent: accounts (mail, social media, Google), the main agent's own projects,
  the home network, passwords. They are detected by category and by their description (`~/` paths, "Use when <name> asks…",
  wallet, wifi, inbox…). Turning them on asks for confirmation.
- **The ones that clash with the rules**, also off: those that teach how to call OpenCode, Claude Code or Codex directly, how to
  configure Hermes, or the one for coordinating the team (that's the main agent's).
- **From its class**: the ones recommended for the role are marked; turning them off asks for confirmation.
- For a specialist (for example, a programmer in another language), add another agent and give catalog skills only to that
  profile: `hermes -p <name> skills install …`.

By chat: `equipo poderes <agent>` (view) and `equipo poderes <agent> --apagar browser --prender pdf` (off / on).

## 8. Loops and stuck tasks

- **HMI watches** every step the subagent takes. The same action repeated: warning at 5, stop at 8. The same sequence of 2 to 6
  steps going in circles: warning at 3 laps, stop at 5.
- **Rereads**: the long loop of analysis tasks. The agent reads 15 or 20 files or fragments, the chat fills up, it's summarized,
  the agent forgets what it read and reads the same again. Each lap is long and not identical, so the previous check doesn't see
  it. HMI counts how many different reads repeat in the latest things it did: 6 read twice, warning; 6 read 3 times, stop.
  (Replayed over real sessions: it would have stopped the security agent at step 57 of 204, and wouldn't have cut any of the
  development agent's 112 sessions.)
- **First stop**: the task goes back to the queue **once**, with a new session and a note on what not to repeat. If it's an
  analysis, it goes through the pre-review first.
- **Second stop**: Hermes sets the task aside as **"to be defined"** (`triage`). It does so with any task that gets blocked twice
  for the same reason. From there nobody picks it up by themselves, nor the ones that depend on it.
- **"Back to the queue"**: the button on a "to be defined" task. If you write a comment first, it stays as a note for the agent.
  (Hermes has no command for this that doesn't pass the task through an LLM that rewrites it; HMI uses the same internal function
  without changing anything.)
- On the agent's page, a "to be defined" task counts as something that **is waiting for your decision** (the **!** badge), not as
  "queued".

## 9. Tasks that depend on others

In Tasks (and among each project's active ones) the tasks are grouped into **flows**: the one that goes first on top and, below it
and indented, the ones waiting for it, joined by a line. If a flow has something waiting for your decision, the whole flow goes to
the top, so you can see what's holding it up.

## 10. Isolated environment (Docker) and firewall

The concrete fear: an npm or pip package with malicious code, or a command an agent runs because it read it on a page. Running as
your user, it would reach your keys, Hermes's memory, `~/.ssh` and your network.

**What runs in containers** (`hmi-sandbox:1` image, unprivileged, with memory, CPU and process limits):

- **OpenCode** and its verifications: one container per call, deleted when it finishes. It only sees that project's folder.
- **The subagents' terminal**: Hermes's terminal, files and `execute_code` run in one container per subagent, with the team's
  folders.
- **Previews with a server** (Django, Flask, Node…), their dependency installation and their migrations. They turn themselves off
  after 30 minutes without use.
- **Static previews** run nothing on the server: HMI delivers the files and the JavaScript runs in your browser, at an **address of
  its own** (`p-<project>--<session>.<domain>`), so it can't see your HMI session or other projects.
- **PostgreSQL** (if a project asks for it with `equipo base-de-datos`): one database and one user per project.

**The network:** the containers are on an internal network with no way out of its own. Everything goes out through `hmi-proxy`,
which lets them reach the internet (HTTP/HTTPS) and the model servers on your network, and cuts off the rest of the local network.

**The firewall** (`sudo sandbox/install-firewall.sh`, once): from the internal network, the machine is visible through the Docker
bridge's IP, and a container could connect that way to its SSH or to HMI. The script installs one rule: *any new connection coming
from the containers' network towards this machine is dropped*. What the machine asks of a container (the preview) keeps working,
because those are replies. It also leaves a service (`hmi-sandbox-firewall`) that applies it again on every boot. It needs `sudo`
because it touches the firewall. To undo it: `sudo systemctl disable --now hmi-sandbox-firewall` and remove the rule
(`sudo iptables -D INPUT -s 172.31.250.0/24 -m conntrack --ctstate NEW -j DROP`).

## 11. What it takes to install it

`./instalar` installs it with the rest of HMI (see [README.md](README.md#installation)): the work image with OpenCode, the internal
network, the proxy, the Docker guard, the `equipo` command for the main agent and, on Linux, the firewall rule (it asks for `sudo`
once). Subagents created afterwards are born isolated.

What you provide:

| What | What for | How |
|---|---|---|
| A **model server** with 64K or more of context per session | subagents and OpenCode | yours (llama.cpp, Ollama, LM Studio, MLX, the cloud); with 2 sessions or more, the chat doesn't wait behind a task |
| **More servers** (optional) | several agents at once | More → Models, and on each agent's page, "Codes with" |

The board configures itself: `kanban.max_in_progress` according to the servers' sessions (section 14) and
`kanban.auto_decompose: false` (otherwise Hermes splits by itself the tasks that get stuck, without the team's rules).

Afterwards, in More → Working memory, choose the memory (64K is a good start) and check each agent's powers.

## 12. Where everything is kept

| File | What it stores |
|---|---|
| `~/hmi/hermes/profiles/<agent>/config.yaml` | model, memory (`model.context_length`), disabled skills, tools, isolated terminal |
| `data/usage.db` | usage: tokens per call, with their agent, project and model (section 22) |
| `data/context-limits.json` | the memory chosen per model and the history of changes (for the statistics) |
| `data/opencode-team.json` | the copy of OpenCode's configuration for the team |
| `data/prereview.json` | pre-reviews: waiting, in progress, done or failed |
| `data/agent-roles.json` | the role each agent was added with |
| `data/project-members.json` | who works on each project |
| `~/.local/share/hmi-sandbox/` | the team's OpenCode sessions, npm/pip caches, the `equipo` command's socket |
| `data/backups/` | copies of the profiles' configuration before bulk changes |

Code: `hmi/opencode_bridge.py` (programming and reviewing), `hmi/sandbox.py` (containers), `hmi/context_limits.py` and
`hmi/context_stats.py` (memory and statistics), `hmi/powers.py` (powers), `hmi/team_actions.py` (adding agents, task rules, "to be
defined"), `hmi/live.py` and `hmi/app.py` (loops).

## 13. Meetings: balancing the proposals

In a meeting, each agent proposes ideas from their specialty. With two agents who review (security, quality) and one who codes, the
meetings mostly proposed audits; each audit brought fixes and then "re-audit to confirm". In a test project, only a third of 26
tasks was product. That's why meetings have rules (`hmi/proposals.py`), for any project:

- **At most one review or audit per meeting** (two if the direction's priorities mention security, quality or review), and **none if
  there was no new code since the previous meeting** (commits that don't come from a review). Each agent is told before proposing;
  if they still propose one too many, it's left out and shown below, under "Left out to keep the balance", with the reason. Features
  that bring the goal closer go first.
- **Type of each proposal**: Feature, Quality or Security. The title decides it (review, audit, tests, document…); what the agent
  says only breaks ties, because models tend to call an audit a "feature". Above the proposals, the meeting's counter.
- **Which priority it serves**: each proposal says so ("Serves: …"). If the direction has no priorities, the main agent says so
  when opening, the screen points it out, and at the end it's left with a note to ask you about them in the next chat (one
  question) and save them with `equipo rumbo-cambio`.
- **Similar ones**: if a proposal resembles another one from the same meeting or a project task from the last 30 days, it's marked
  "similar", saying to which. When voting, a similar one is worth 1 or 2.

## 14. Models: servers, free ones and accounts

Everything is on a single screen, **More → Models**, with three sources:

- **Your servers**: the machines on your network that run models (each one is a **node**; also `equipo nodos` by chat). They are
  added **only once** and serve everything: the main agent's model, coding (HMI writes them into OpenCode by itself, with all their
  chat models; not the embedding ones) and, if they have a model that sees images, looking. Removing a server also removes it from
  OpenCode (unless it has the default model).
- **Free from OpenCode**: they work without configuring anything; they run on the internet.
- **Your accounts**: OpenRouter, DeepSeek, Anthropic, OpenAI, etc. You paste the key once (it's kept in the team's OpenCode
  `auth.json`) and all its models appear.

On each OpenCode agent's page there are two fields: **Codes with** (any model from the three sources) and **Looks with** (the vision
model used by the `mirar` tool). What you see on the page is what is used: the server an agent works on comes from its "Codes with",
and if it's an internet model it takes no slot on any server at home (it doesn't wait for a turn).

The servers used by Hermes (main agent) and OpenCode appear by themselves; others on the network can be added.

What HMI needs to know about a node (context per session, how many sessions it serves, whether it can count tokens) isn't in the
OpenAI-compatible API, so each type of server has its **adapter** (`hmi/nodes.py`):

| Server | Recognized by | Context per session | Sessions | Counting tokens |
|---|---|---|---|---|
| **llama.cpp** | `/props` | reported (`n_ctx`) | reported (`/slots`, also how many are busy) | exact (`/tokenize`) |
| **Ollama** | `/api/tags` | the model's `num_ctx` (or its maximum) | declared | estimated |
| **LM Studio** | `/api/v0/models` | the context it's loaded with | declared | estimated |
| **MLX / oMLX** | `owned_by` mlx | declared | declared | estimated |
| **Any OpenAI-compatible API / cloud** | `/v1/models` | declared | declared | estimated |

- **Declared**: what a server doesn't report is written down on its card ("Declare context and sessions") or with
  `equipo nodos --declarar URL --contexto 64K --sesiones 2`. It's kept in `data/nodes.json` (readable only by its owner, because it
  may contain keys; keys are never shown in the app).
- **Working memory goes per node + model**: two machines with the same model (for example, two 3090s with Qwen) each have their own
  value, and the statistics tell them apart too.
- Whatever uses the working memory, the chat's context meter and the measuring of powers goes through the adapters: nothing talks to
  llama.cpp directly any more.

### Who works where, and how many at once

- **Each subagent chooses its model** on its page (Settings → *Codes with*); the server is that model's. It applies from its next
  task. (The ones still on Hermes choose server and model under *Where it thinks*, or with
  `equipo nodos --asignar AGENT --servidor URL [--modelo M]`.) Those on internet models work without waiting for any server.
- **How many work at once** comes from the sessions of the servers they use: on each server, as many as it has sessions, **minus one
  on the main agent's server**, so that the chat with people doesn't wait behind a task. With a single GPU with 2 sessions: 1
  subagent at a time; with a second GPU and a subagent on it: 2.
- HMI writes it into its Hermes (`kanban.max_in_progress`, and at most one task per agent). Hermes reads it on startup: when it
  changes, the servers screen offers **Restart Hermes now** (it cuts off the tasks being worked on, so it's best done with the team
  idle).
- **Example**: Qwen on the GPU PC (2 sessions, one for the chat) and another Qwen on a second machine (1 session). If the programmer
  thinks on the first and the security agent on the second, both work at once (2). If both think on the first, they take turns (1).
  A **vision** server doesn't add up: the agents only use it to look at images, not to think.
- **Where to see it**: the Team's front page says "up to N at a time", and More → Models shows the detail per server, with the steps
  to add more.
- **Known limit**: Hermes counts the total, not each server. If two agents share a one-session server and the total is greater than 1
  because of another server, they may start together: the server handles them one at a time and the second one waits (slower, but it
  doesn't fail). Spreading the agents across servers avoids it.
- **Statistics per server**: with more than one server in use, Statistics shows minutes per task and how many finished well on each
  server + model, to compare hardware.
- The restart uses `HMI_HERMES_RESTART` (in the stack, `docker restart hmi-hermes`, through the guard): always HMI's Hermes, never one
  the user has for themselves.

## 15. The Docker guard

In the stack, neither the app nor Hermes has the machine's Docker: having that access is the same as having the whole machine (you can
create a privileged container or mount `/`). They ask the **guard** for the work containers (`hmi/docker_guard.py`, `guard` service),
which serves the Docker API and only lets this through:

- querying (containers, images, networks, events);
- creating **work** containers: `hmi-sandbox` image, `hmi-sandbox=1` label, on the isolated network or with no network, unprivileged,
  without devices, without sharing processes, network or IPC with the machine, without publishing ports, and mounting only HMI
  folders: `equipo/`, `sandbox/` and the work folders Hermes sets up are writable; the rest, read only; `data/` and `certs/`, never. A
  symbolic link leading outside is rejected;
- handling (starting, executing, copying, deleting) only work containers;
- restarting the stack's services and running `psql` on the projects' database.

Everything else (building images, creating networks, pulling images, `docker run` of anything) comes back with a 403 and is recorded in
`./hmictl logs guard`. `./hmictl doctor` checks that it rejects a privileged container. Since each connection carries a single checked
request, a second one can't be "slipped in" on the same connection.

## 16. The visual reviewer: thinks with one model, looks with another

The **Vision** type of agent looks at screenshots of the team's apps and at images, and delivers a report of what it sees (what looks
wrong, what can't be read, what breaks on a small screen). It doesn't touch the code unless asked.

**Brain and eyes apart.** It thinks with its usual model (the text one, with a lot of context) and hands the images to a separate vision
model through a tool. The vision model only receives an image and a question, so a small one with little context is enough (an 8B Qwen-VL
with 8K works well). In a Hermes profile this is stored as `auxiliary.vision` (`provider: custom`, `base_url`, `model`).

- **Which models see:** HMI finds out when querying each server (LM Studio: type `vlm`; llama.cpp: `/props` → `modalities.vision`;
  Ollama: `capabilities` from `/api/show`) or, if the server doesn't say, from the name (VL, LLaVA, Gemma 3, MiniCPM-V, Pixtral…).
- **When it's added** it gets the first vision model on the network as its eyes. You change it on its page ("Looks with") or by chat
  (`equipo nodos --ojos AGENT --servidor URL`). Any other agent can have eyes too: the section appears on its page when there's a model
  that sees.
- **`equipo captura`** (in the task's project folder): in a work container it prepares the environment if needed, starts the app (or
  serves the files, if it's static) and headless Chromium takes two screenshots: phone (390 px) and desktop (1366 px). `--ruta /page`
  for another page, `--completa` for the full-length page on the phone. They are kept in `<project>/.capturas/` (out of git; the latest
  24 are kept).
- **Its tasks** carry the visual rule (screenshots → one specific question at a time → a `revision-visual.md` report with the
  screenshots marked `MEDIA:`), not the `equipo revisar` one, and don't go through OpenCode's pre-review.

---

## 17. The meeting on screen, and finished projects

- **Muting doesn't stop it**: the *Mute* button lowers the volume to zero but the meeting goes on at the same pace (you see who is
  speaking and the subtitle). *Turn on voice* brings the sound back from the current sentence. *Stop* does stop it.
- **Deciding on proposals**: each one you approve or discard leaves the list and is summed up below under "Decided". When none are left
  undecided (and the approved ones already have their task), the meeting closes by itself and returns to the previous screen.
- **A new meeting is new**: "Meeting about this project", or the Team's card when nothing is left to decide, closes the previous
  finished meeting and shows the preparation of a new one. What was left undecided isn't lost: it comes from the minutes and appears in
  the next meeting.
- **Finished project**: if a meeting ends with no new proposals, nothing pending from before and no open tasks in the project, the team
  sees nothing else to do and the project is marked as **finished** (it shows in the list and on its page). While it's finished there are
  no automatic meetings. It reopens by itself when you ask for something new (a task or a change of direction), or by hand with *Reopen*.
  The main agent finds out and tells you.
- **Dictating** (direction, automatic meetings, tasks): while it listens you see bars that follow your voice and a clock; when you
  finish, "Processing what you said…" and then what it understood, until the fields are filled in.

## 18. The main agent coordinates, it doesn't code

When installing (and at startup, if it still has Hermes's generic instructions) HMI writes the main agent's `SOUL.md`: it's the team's
coordinator, it doesn't code or create folders by hand, it creates projects with `equipo proyecto-nuevo`, hands work to the team with
`equipo tarea`, reports the error if `equipo` fails instead of looking for another way, and respects the role of whoever is speaking. If
you already wrote your own instructions, they aren't touched. The `equipo` command is in the Hermes container's PATH, and the `equipo`
skill is also activated when you ask for something new (a project, an app, a game).

## 19. Architecture 3: direct OpenCode, verification, MCP, episodes and notifications

**Why.** A Hermes subagent was a model giving orders to OpenCode, which is another model: two cycles that could get stuck, two sets of
instructions that could be ignored and about 6K of context spent before starting. Much of HMI's code was patches for that. Hermes stays
for what it does well: the chat with the main agent.

**Agents with direct OpenCode** (`hmi/crew.py`, `hmi/worker.py`). The agent's record lives in `data/crew/<name>/` (the same files as a
profile: `profile.yaml`, `config.yaml` with server and model, `SOUL.md`). Since it isn't a Hermes profile, Hermes's dispatcher skips it and
HMI picks up its tasks:
1. it chooses the ready tasks whose server has room (sessions of each server, one task per agent) and takes them with
   `hermes kanban claim`;
2. it runs OpenCode in the work container with the personality, the request, what the previous tasks left and the comments. Read-only roles
   (security, research) use OpenCode's `plan` agent;
3. it watches the steps and stops a run that repeats the same action;
4. it verifies with code (syntax, tests and the **smoke test**: the app starts and loads in the browser without JavaScript errors and not
   blank); if it fails, it hands the errors back in the same session, up to 3 rounds;
5. it closes or blocks the task and leaves the verification as a comment.
- **One branch per task**: if another task is already working on the same project, this one works on a copy (`git worktree`, branch
  `tarea/<id>`) and is integrated when it finishes well.
- **Engine per agent**: on its page (Settings → Engine), with `equipo motor`, or all together from the Team's front page. Switching to direct
  OpenCode archives the Hermes profile (`hermes/profiles-archivados/`); going back restores it.
- **Orphan tasks**: if Hermes restarts, the tasks it was working on go back to the queue by themselves.

**Measurement** (test installation, same local model): with direct OpenCode, real tasks of 37 to 57 seconds, all verified on the first
attempt (a web counter, a fix for a syntax error, a Flask API with 9 tests, a security audit). The same Flask API with a Hermes profile: 67
seconds, 4 tests, unverified and without a summary. Before, in production, with Hermes: 18 % of the tasks needed retries, and there were 21
blocked runs and 10 that ran out of time, over 131 tasks.

**HMI's MCP server** (`hmi/mcp_server.py`): the factory as tools (`equipo_estado`, `proyectos`, `proyecto_crear`, `tarea_asignar`,
`tarea_ver`, `tarea_comentar`, `tarea_decidir`, `rumbo_ver`, `rumbo_cambiar`, `reunion_empezar`, `reuniones_minutas`, `persona_anotar`,
`vista_previa`), over HTTP with JSON-RPC.
- The **main agent** is connected (internal port 8790, Docker networks only) and acts **with the role of whoever is speaking**. It uses
  these tools instead of typing commands in the terminal.
- **Outside assistants** (your Hermes, Claude, OpenCode…): Accounts and permissions → *Connect an assistant (MCP)*. A key is created and you
  use `https://<your HMI>/mcp` with `Authorization: Bearer <key>`; it has the permissions of that account's role.
- **The agents inside** receive, on each run, a key that is only valid for their task (it's deleted at the end), with `captura`
  (screenshots), `mirar` (an image to a vision model) and `base_de_datos` (database). The containers' proxy only lets that HMI port through.

**Team status for the main agent** (`hmi/brief.py`): at the start of each chat and whenever it changes, it receives the agents and what each
one is doing, the projects, what's waiting for a decision and the pending requests, put together from the board. That way it doesn't depend on
remembering it, and the chats don't fill up.

**Meetings as episodes**: the minutes keep the whole script. A previous meeting can be listened to again with the voices (Previous meetings →
*Listen*), and the automatic ones let you know when they're ready. Pending proposals are numbered and can be decided by voice ("approve one and
three, discard two").

**Notifications on your phone** (Web Push, `hmi/push.py`, `public/sw.js`): More → Task notices → *Turn on notifications here*. They arrive with
the app closed: tasks finished, stuck or to review, and meetings ready. On iPhone, only with the app installed on the home screen.

**Lighter**: the memory is shown in a list (not the 3D constellation) and the local speech recognition uses faster-whisper (without PyTorch).

**Decision about Hermes**: with this data it stays **only for the main agent** (chat, summaries of long chats, skills, memory, Telegram). The
subagents work with direct OpenCode, which is the engine new ones are created with.

---

## 20. Importing a project that already exists

Under **Projects → Import an existing one**, in two ways:

| | Folder on this machine | Git repository |
|---|---|---|
| Where from | one of the folders the app can read | GitHub, GitLab, Gitea… over https (with a token if it's private) or ssh (with a project key) |
| Who can | the Owner | Owner and Lead |
| What it brings | the whole history, the branches, and also what you haven't saved in git | the whole history, from its main branch |
| The `.env` | is copied (you can choose not to) | doesn't come: you paste it on the same screen |

You can also ask Aurora to import a public repository. Private ones and folders are imported from the screen, because that's where the keys are
entered and you choose what is read.

### What is respected

- **The original isn't touched.** The team works on its copy. The folder is only read.
- **Neither is your main branch.** The team works on the `hmi` branch, with one commit per task. In an imported project the branch can't be
  switched from the app, so that nobody ends up working on the main one.
- **Your git stays clean.** The guide, the notes and the preview settings live in `.hmi/`, outside the project's git. If you already have an
  `AGENTS.md`, the agents follow it and don't change it.
- **The `.env` files never go to git**, even if your `.gitignore` doesn't name them. Loose private keys (`*.pem`, `id_rsa`…) aren't copied. The
  agents can read the `.env`: make it the development one.
- **Your conventions.** Each task carries the instruction to follow them and to make the smallest change that solves the request.

What can be regenerated isn't copied (`venv`, `node_modules`, caches), nor are links leading outside the folder, nor other repositories inside
it. At the end, the app says what was left out.

### The first step: getting to know it

If you leave it checked, an agent who codes goes through the project without changing the code and fills in the notes: what's in each folder,
how it's run and tested, and which conventions it uses. The others start by reading that.

### The verification doesn't charge you for what was already broken

Before each task, HMI runs the project's checks (Django's check and tests, pytest, `npm test`). What was already failing is reported but doesn't
stop the task, nor is the agent asked to fix it. **Limit:** it's compared per check, not test by test: if pytest was already failing, a newly
broken test is mentioned in the report but doesn't stop the task. It's a good idea for the first job to be getting the tests to green.

### Taking the work with you, and bringing in what's new

In the project, **Settings → Code**:

- **From a folder:** it shows the exact command to bring it over, for example
  `cd ~/code/shop && git pull --no-rebase ~/hmi/equipo/proyectos/shop hmi`. If you have unsaved changes, save them in git first (otherwise git
  refuses and touches nothing).
- **From a repository:** *Push now* pushes the `hmi` branch; you review it there and merge it with a pull request.
- **Bringing in what's new:** adds to the team's branch whatever you saved in your main branch. If something clashes it touches nothing and says
  which files.

### Choosing which folder the app can read

The app runs isolated and can't see your folders. On HMI's machine, once:

```
./hmictl importar-desde ~/code
```

It mounts it read only and only in the app: neither the agents' containers nor Hermes see it. Without that, you can import whatever is placed in
HMI's `importar/` folder.

### Limits

- Automatic preview for Django, Flask, FastAPI and static websites. With other technologies the tasks work the same.
- The agents can't reach servers on your network: if the `.env` points to a database there, use SQLite or HMI's PostgreSQL database. `localhost`
  inside the container is the container.
- If an agent codes with an internet model, the code it reads leaves your network. The screen warns you.
- No Git LFS (from a folder) and no submodules. Up to 3 GB or 200,000 files.

---

## 21. Voices: languages and services

Each agent has **one** voice, the same for everyone and in the meetings. It's chosen in **More → Voice** or on its page (Lead and Owner). It can
come from:

| | Where it runs | What it needs |
|---|---|---|
| **Piper** | in HMI, without internet | nothing: it's included; more voices are downloaded from the official catalog |
| **Voice server** | wherever you have it | its address. Any with the OpenAI format (`/v1/audio/speech`): Kokoro-FastAPI, LocalAI, openedai-speech… or an OpenAI account |
| **ElevenLabs** | on the internet, paid | your account's key |

HMI **connects** to those services: it neither installs nor configures them.

### Adding a service

More → Voice → *Add a voice service* (Owner only).

- **Voice server:** the address, for example `http://192.168.1.30:8880/v1`. If it runs on the same machine as HMI,
  `http://host.docker.internal:PORT/v1`. It's tested with one word before saving. The voices are read automatically (`/v1/audio/voices`); if the
  server doesn't report them, you type them in.
- **ElevenLabs:** the key, with permission for Text to Speech and to read the voices. Your account's voices appear. The **Fast** model answers
  sooner (for chatting); **Better quality** takes longer to start.

The keys are kept in `data/voice-services.json` (only HMI reads them) and aren't shown again.

### What listens to you

More → Voice → *What listens to you* (Owner only). By default it's **HMI's Whisper** (the `base` model, on the CPU, without internet).
It can also be a **transcription server**: any with the OpenAI format (`/v1/audio/transcriptions`), for example one on a machine with a
GPU or NPU. The address is enough (`http://192.168.1.30:8001/v1`); the key and the model are optional.

*Test* sends it a sentence spoken by Piper and shows what it understood and how long it took. It's only saved if the test works, and it
applies from the next sentence, for everybody. If the server fails later, HMI's Whisper listens, a notice appears and it tries again after
a minute. It's kept in `data/stt.json`. `HMI_STT_URL` applies as long as you don't choose anything in the app.

### If it fails, Piper speaks

If the service doesn't answer, runs out of credit, rejects the key or reaches the cap, Piper says the sentence with the last Piper voice that
agent had. A notice appears, and the reason is shown in More → Voice. HMI tries again after a minute.

### The spending

Paid services charge for what is spoken, and a meeting is several agents talking. Each service keeps count of the month's characters and has a
**cap**: those on the internet start at 30,000; those on your network, without a cap. It's HMI's count, not the provider's: what you use elsewhere
doesn't show.

### What leaves your network

With Piper or a server of yours, nothing. With ElevenLabs, OpenAI or another internet server, **the text spoken by the agents that use it** is sent
to that service. What you say into the microphone is separate: HMI's Whisper hears it and it stays there, unless you choose a
transcription server on the internet.

### Limits

- The voice's language doesn't change the language the agent answers in: for it to speak English, talk to it in English or ask it to.
- Some Piper voices (Japanese, Thai and two Chinese ones) need parts HMI doesn't bring: they don't appear in the catalog.
- The agents' internal instructions are written in Spanish, but they reply, meet and write reports in the language of the installation.

## 22. Usage, models and how much each agent thinks

### What is counted

Models measure text in **tokens** (little pieces of words). HMI writes down each call with four numbers:

| | What it is |
|---|---|
| **Read** | new text that reached the model: the request, the files, what each tool returned |
| **Wrote** | what it answered, including what it thought |
| **Reread** | the same as before, resent at each step. The model already has it and it costs much less: that's why it goes separately |
| **Cost** | in dollars, only with paid models whose price OpenCode knows |

It comes from three places: OpenCode's database (the tasks), Hermes's sessions (the chat with the main agent and the agents on the Hermes engine)
and what HMI asks a model directly (meetings, drafts, looking at images). The latter is counted from this version on; the rest, backwards too, as
long as those databases have it. A model that doesn't report its tokens can't be counted. The titles OpenCode gives its sessions aren't in its
database and aren't added.

The history is HMI's own (`data/usage.db`): it stays even if the task or the project is deleted.

### Where to see it

- **More → Team statistics → Usage:** the whole team, by day, agent, project and model. 7 days, 30 days or everything.
- **In each project, Usage tab:** the whole project, from start to end, with its summary: tasks, time and models.
- **On each agent, Usage tab.**
- **By chat:** "how much did that project spend?", "which model works best?" (`equipo consumo`).

### Comparing models

**More → Team statistics → Models.** For each model: how many tasks came out **right the first time**, minutes per task, tokens per finished task,
loops and blocks. Look first at what comes out right the first time: the one that spends least isn't necessarily the one that works best. Minutes
and tokens are the median. What a person paused or stopped doesn't count as an error. With fewer than 8 tasks the app warns that it isn't enough to
compare. If an agent works with different thinking levels, each level is compared separately.

### How much it thinks

On the agent's page → **Settings → How much it thinks** (Lead and Owner), or by chat (`equipo esfuerzo AGENT LEVEL`). It applies from its next task.
Only the levels the model accepts appear, because asking for another one can cause an error:

- **llama.cpp:** the ones the model's template says.
- **Ollama:** if the model thinks, it can be asked not to.
- **Internet models:** the ones OpenCode reports.
- **The other servers** (LM Studio, MLX…) don't report it: they think as they come.

With the servers on your network, when choosing a level HMI makes a minimal request to the model: if it's rejected, it isn't saved.

*Normal* means not asking for anything. If the agent later switches to a model that doesn't have the chosen level, it works in Normal. It applies to
agents with direct OpenCode.
