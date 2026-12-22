# Roadmap

What's next, in the order we plan to tackle it. Unless it says **Done**, none of this exists yet: these are ideas with a plan.

---

## 1. Installation for anyone

The immediate goal: that someone clones the repository, runs `./instalar` and has HMI working.

- **Testing `./instalar` on clean machines**: Linux (Debian/Ubuntu, Fedora) and macOS (Apple Silicon and Intel). It has been
  tested reinstalling over an existing installation; from scratch is still missing.
- **Appliance (virtual machine image)**: an image ready to download and boot (for example, for Proxmox, VirtualBox, UTM or a
  cloud), with Docker and HMI already installed. On first boot, the same assistant as `./instalar` asks for the model server,
  the certificate and the Owner account. It would be the simplest way for anyone who doesn't want to touch their system. It's a
  separate project (reproducible image builds, updates) and may live in its own repository.

---

## 2. Importing existing projects

**Done**: importing from a folder on the machine (a copy) and cloning from a repository, with the `hmi` branch and HMI's own
files kept out of the project's git. How it works and its limits: [EQUIPO.md, section 20](EQUIPO.md#20-importing-a-project-that-already-exists).

### Later, iterating

1. **Working on the same folder** (no copy): the agent's container mounts only that folder (the guard allows it because it was
   registered when importing), HMI takes a snapshot before each task, the agents work on an `hmi` branch, and it warns you if you
   have unsaved changes.
2. **Network servers per project**: allowing the ones named in the `.env` (as is already done with the model servers).
3. **Comparing the tests one by one**, to also stop a newly broken test when others were already failing.
4. **Git LFS and submodules.**

---

## 3. Other technologies

Today the preview, the templates and the verification know Python (Django, Flask, FastAPI) and static websites; the
development database is SQLite or PostgreSQL.

- **.NET** (ASP.NET Core): a work image with the SDK, preview with `dotnet run`, verification with `dotnet build` and
  `dotnet test`.
- **Domain-Driven Design projects**: having the project map and `AGENTS.md` explain layers, aggregates and where each thing
  goes, so that tasks respect the architecture.
- Node (Express, Next.js) and others, as they are requested.

Each new technology needs: how it's installed in the work image, how the preview starts, how a task is verified, and a
project template.

---

## The app in other languages

**Done**: the app, the installer, `./hmictl`, the guides and the manual are in Spanish and English. The language is chosen when
installing, and each person can change their own.

**Missing**: some server notices and the agents' internal instructions, so that meetings and reports come out in the language of
the installation. Adding another language takes its catalog (`public/js/lang/` and `hmi/lang/`).

---

## Loose ideas

- Having scheduled tasks deliver to the app instead of to Telegram.
- Splitting `public/js/main.js` into smaller modules.
