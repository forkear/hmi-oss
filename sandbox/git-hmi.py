"""El `git` de la terminal de un proyecto: ver git-hmi."""
import json
import os
import secrets
import subprocess
import sys
import time

GIT, BOX, MINE = "/usr/bin/git", "/run/hmi-git", "/tmp/.hmi-git"
argv = sys.argv[1:]


def plain():
    os.execv(GIT, ["git", *argv])


def split(args):
    """(opciones de antes del comando, comando, lo que sigue). Con otra carpeta de git a mano, no es asunto nuestro."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] in ("-C", "-c"):
            i += 2
        elif args[i] in ("--no-pager", "-P", "-p", "--paginate", "--no-optional-locks", "--literal-pathspecs"):
            i += 1
        else:
            return None
    return (args[:i], args[i], args[i + 1:]) if i < len(args) else None


def out(*args, env=None):
    return subprocess.run([GIT, *args], capture_output=True, text=True, env=env)


def wanted(rest):
    """Lo que pide `git commit`: (mensaje o None, con -a, archivos, opción que no se puede)."""
    texts, every, paths, i = [], False, [], 0
    while i < len(rest):
        a = rest[i]
        i += 1
        if a == "--":
            paths += rest[i:]
            break
        if a.startswith("--"):
            name, eq, val = a.partition("=")
            if name in ("--message", "--file"):
                if not eq:
                    val, i = (rest[i] if i < len(rest) else ""), i + 1
                texts.append(val if name == "--message" else read(val))
            elif name == "--all":
                every = True
            elif name not in ("--quiet", "--verbose", "--no-verify", "--no-gpg-sign", "--no-edit", "--only", "--no-status", "--no-post-rewrite"):
                return None, False, [], name
        elif a.startswith("-") and len(a) > 1:
            j = 1
            while j < len(a):
                c = a[j]
                j += 1
                if c in "mF":
                    val = a[j:]
                    if not val:
                        val, i = (rest[i] if i < len(rest) else ""), i + 1
                    texts.append(val if c == "m" else read(val))
                    break
                if c == "a":
                    every = True
                elif c not in "qvno":
                    return None, False, [], "-" + c
        else:
            paths.append(a)
    return "\n\n".join(t.strip() for t in texts if t.strip()) or None, every, paths, ""


def read(name):
    try:
        return sys.stdin.read() if name == "-" else open(name, encoding="utf-8", errors="replace").read()
    except OSError as e:
        sys.exit(f"fatal: {e}")


def ask(what):
    """Se lo pide a la HMI y espera su respuesta."""
    rid = secrets.token_hex(8)
    path = f"{BOX}/{rid}"
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(what, f)
    os.rename(path + ".tmp", path + ".req")
    end = time.time() + 110
    while time.time() < end:
        try:
            with open(path + ".res", encoding="utf-8") as f:
                got = json.load(f)
            os.unlink(path + ".res")
            return got
        except (OSError, ValueError):
            time.sleep(0.05)
    return {"ok": False, "text": "fatal: HMI: no answer"}


def main():
    parts = split(argv)
    if not parts or any(k in os.environ for k in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE")):
        plain()
    before, cmd, rest = parts
    with open(f"{BOX}/base") as f:
        base = f.read().strip()
    if out(*before, "rev-parse", "--show-toplevel").stdout.strip() != base:
        plain()                                              # otro repositorio
    os.makedirs(MINE + "/objects", exist_ok=True)
    env = {**os.environ, "GIT_INDEX_FILE": MINE + "/index", "GIT_OBJECT_DIRECTORY": MINE + "/objects",
           "GIT_ALTERNATE_OBJECT_DIRECTORIES": base + "/.git/objects"}
    head = out("-C", base, "rev-parse", "HEAD").stdout.strip()

    def fresh(now):
        out("-C", base, "read-tree", "HEAD", env=env)
        out("-C", base, "update-index", "-q", "--refresh", env=env)
        with open(MINE + "/head", "w") as f:
            f.write(now)
    try:
        with open(MINE + "/head") as f:
            seen = f.read()
    except OSError:
        seen = ""
    if head and seen != head:                                # se guardó algo desde la última vez: se parte de ahí
        fresh(head)
    if cmd != "commit" or any(a in ("-h", "--help", "--dry-run") for a in rest):
        os.execve(GIT, ["git", *argv], env)
    text, every, paths, cant = wanted(rest)
    if cant:
        got = ask({"cant": cant})
        sys.exit(got["text"])
    if every:
        subprocess.run([GIT, *before, "add", "-u", *([] if paths else [":/"])], env=env)
    if paths and subprocess.run([GIT, *before, "add", "--", *paths], env=env).returncode:
        sys.exit(1)
    names = out(*before, "diff", "--cached", "--name-only", "--no-renames", "--no-relative", "-z", "HEAD", *(["--", *paths] if paths else []), env=env).stdout
    files = [n for n in names.split("\0") if n]
    if not files:
        subprocess.run([GIT, *before, "status"], env=env)
        sys.exit(1)
    got = ask({"message": text or "", "files": files})
    if not got.get("ok"):
        sys.exit(got.get("text") or 1)
    fresh(out("-C", base, "rev-parse", "HEAD").stdout.strip())
    if not any(a in ("-q", "--quiet") for a in rest):
        print(got["text"])


main()
