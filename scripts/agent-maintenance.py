"""Run weekly on one enrolled workstation, independently of both services."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request

HOME = Path.home()
ROOT = Path(__file__).resolve().parents[1]
STATE = Path(os.getenv("XDG_STATE_HOME", HOME / ".local/state"))
SYNC = STATE / "sync-brain-and-dotfiles"
WORK = STATE / "agent-maintenance"
T3 = HOME / ".t3"
HERMES = HOME / ".hermes"
UNITS = {"T3": "t3code.service", "Hermes": "hermes-gateway.service"}
PINS = {"T3": "run_once_after_70-install-t3.sh", "Hermes": "run_once_before_50-install-hermes.sh"}
SCRIPTS = ROOT / "home/.chezmoiscripts"


def run(*args, timeout=120, **kwargs):
    if "input" not in kwargs:
        kwargs["stdin"] = subprocess.DEVNULL
    result = subprocess.run(args, stdout=subprocess.PIPE, text=True, timeout=timeout, **kwargs)
    if result.returncode:
        if args[0] == "bash" and "--maintenance" in args:
            print(result.stdout, file=sys.stderr)
        raise RuntimeError(f"{args[0]} exited {result.returncode}")
    return result.stdout.strip()


def git(*args):
    return run("git", "-C", ROOT, *args)


def require(condition, explanation):
    if not condition:
        raise RuntimeError(explanation)


def clean(head):
    require(git("symbolic-ref", "--short", "HEAD") == "main"
            and git("rev-parse", "HEAD") == head
            and not git("status", "--porcelain"), "checkout changed")


def preflight():
    data = json.loads(run("chezmoi", "data", "--format=json"))
    require(not (WORK / "pending").exists(), "inspect the interrupted update before retrying")
    require(data.get("agent_maintenance") is True, "workstation is not enrolled")
    require(Path(run("chezmoi", "source-path")).resolve() == ROOT / "home"
            and data.get("dotfiles_branch", "main") == "main"
            and git("rev-parse", "--abbrev-ref", "@{upstream}") == "origin/main",
            "expected the active main checkout")
    git("fetch", "--quiet", "origin")
    base = git("rev-parse", "origin/main")
    clean(base)
    require((SYNC / "applied-sha").read_text().strip() == base, "setup sync is pending")
    require(git("remote", "get-url", "--push", "--all", "origin") ==
            git("remote", "get-url", "origin"), "unexpected push destination")
    identity = f"{data['agent_name']} <{data['agent_email']}> "
    for role in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
        require(git("var", role).startswith(identity), "unexpected Git identity")
    require(git("remote", "get-url", "origin").startswith("git@github.com:"), "expected SSH")
    greeting = subprocess.run(["ssh", "-o", "BatchMode=yes", "-T", "git@github.com"],
                              capture_output=True, text=True, timeout=30)
    require(f"Hi {data['agent_handle_github']}!" in greeting.stderr, "unexpected SSH account")
    return data


# The work count in gateway_state.json can stay above zero after a cron job ends,
# so ask the running gateway through its control socket, as Hermes' stop guard does.
LIVE_WORK = """import json, sys
from pathlib import Path
from gateway.control_socket import query_gateway_control
print(json.dumps(query_gateway_control(Path(sys.argv[1]), "active-work", timeout=10)))
"""


def gateway_idle():
    gateway = json.loads((HERMES / "gateway_state.json").read_text())
    pid = int(run("systemctl", "--user", "show", UNITS["Hermes"], "-p", "MainPID", "--value"))
    require(gateway["gateway_state"] == "running" and gateway["pid"] == pid, "gateway is not ready")
    work = json.loads(run("hermes-python", HERMES, input=LIVE_WORK, timeout=60))
    require(work and work["pid"] == pid, "gateway did not report its work")
    return work["active_agents"] == 0 and not work["active_work"]


def t3_idle():
    run("systemctl", "--user", "is-active", "--quiet", UNITS["T3"])
    db = T3 / "userdata/statev2.sqlite"
    with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as conn:
        active = conn.execute("""SELECT count(*) FROM orchestration_v2_projection_runs
            WHERE status IS NULL OR status NOT IN ('completed','failed','cancelled','interrupted')""").fetchone()[0]
    return not active


def busy():
    return [tool for tool, check in (("Hermes", gateway_idle), ("T3", t3_idle)) if not check()]


def idle():
    return not busy()


def wait_idle():
    # No time limit: the heartbeat reports a run still waiting at Sunday 08:00 as overdue.
    waiting = busy()
    if waiting:
        print(f"Waiting for idle {' and '.join(waiting)}. Checking every five minutes.")
        while busy():
            time.sleep(300)


def release(tool):
    repo = "pingdotgg/t3code" if tool == "T3" else "NousResearch/hermes-agent"
    with urllib.request.urlopen(f"https://api.github.com/repos/{repo}/releases/latest", timeout=30) as response:
        info = json.load(response)
    tag = info["tag_name"]
    require(not info["draft"] and not info["prerelease"] and
            re.fullmatch(r"v\d{1,3}\.\d+\.\d+", tag), "unexpected release tag")
    path = SCRIPTS / PINS[tool]
    text = path.read_text()
    pattern = r"^T3_VERSION=([\d.]+)$" if tool == "T3" else r"^# Hermes Agent v([\d.]+) "
    old, = re.findall(pattern, text, re.M)
    new = tag[1:]
    require(tuple(map(int, new.split("."))) >= tuple(map(int, old.split("."))), "refusing a downgrade")
    if new == old:
        return None
    if tool == "T3":
        return new, text.replace(f"T3_VERSION={old}", f"T3_VERSION={new}")
    ref = f"refs/tags/{tag}"
    refs = run("git", "ls-remote", "--tags", f"https://github.com/{repo}.git", ref, ref + "^{}")
    sha, = [line.split()[0] for line in refs.splitlines() if line.endswith("^{}")]
    require(re.fullmatch("[a-f0-9]{40}", sha), "invalid Hermes release commit")
    updated, count = re.subn(r"^HERMES_COMMIT=[a-f0-9]{40}$", f"HERMES_COMMIT={sha}", text, flags=re.M)
    require(count == 1, "invalid Hermes pin")
    return new, updated.replace(f"v{old}", tag)


def backup(tool):
    dest = WORK / tool
    temp = WORK / (tool + ".new")
    if temp.exists():
        shutil.rmtree(temp)
    temp.mkdir(mode=0o700)
    if tool == "T3":
        paths = [T3 / "runtime", T3 / "userdata", HOME / ".local/bin/t3"]
    else:
        paths = [HERMES, *[HOME / ".local/bin" / name for name in ("hermes", "hermes-agent", "hermes-acp")]]
    run("cp", "-a", "--reflink=auto", *paths, temp, timeout=900)
    if dest.exists():
        shutil.rmtree(dest)
    temp.rename(dest)


def restore_t3(saved):
    # T3 prunes older binaries. Keep current threads and restore the executable.
    run("cp", "-a", "--reflink=auto", saved / "runtime/versions", T3 / "runtime")
    run("cp", "-aT", saved / "t3", HOME / ".local/bin/t3")
    run("t3", "service", "install", "--allow-downgrade")


def restore(tool):
    saved = WORK / tool
    unit = UNITS[tool]
    if subprocess.run(["systemctl", "--user", "is-active", "--quiet", unit]).returncode == 0:
        if tool == "T3":
            require(t3_idle(), "new T3 work prevents automatic recovery")
        else:
            require(gateway_idle(), "new Hermes work prevents automatic recovery")
    run("systemctl", "--user", "stop", unit)
    if tool == "T3":
        restore_t3(saved)
    else:
        # Never overwrite a live session database with a snapshot.
        (HERMES / "hermes-agent").rename(saved / "failed-code")
        run("cp", "-a", "--reflink=auto", saved / ".hermes/hermes-agent", HERMES, timeout=900)
        for name in ("hermes", "hermes-agent", "hermes-acp"):
            run("cp", "-aT", saved / name, HOME / ".local/bin" / name)
    run("systemctl", "--user", "start", unit)
    run("chezmoi-with-op", "--no-tty", "apply", timeout=900)
    run("systemctl", "--user", "is-active", "--quiet", unit)
    if tool == "T3":
        run("curl", "--retry", "5", "--retry-connrefused", "-fsS", "-o", "/dev/null",
            "http://127.0.0.1:3773/")
    else:
        for _ in range(60):
            state = json.loads((HERMES / "gateway_state.json").read_text())
            if state["gateway_state"] == "running" and state["platforms"]["telegram"]["state"] == "connected":
                return
            time.sleep(3)
        raise RuntimeError("gateway did not reconnect after recovery")


def validate(data, sha):
    origin = run("git", "-C", HOME / "brain", "remote", "get-url", "origin")
    env = dict(os.environ, CHEZMOI_AGENT_EMAIL=data["agent_email"],
               CHEZMOI_AGENT_HANDLE_GITHUB=data["agent_handle_github"],
               CHEZMOI_AGENT_WORKSPACE_REPO=origin.removeprefix("git@github.com:").removesuffix(".git"),
               EXPECTED_REVISION=sha)
    print(run("bash", ROOT / "tests/assertions.sh", "--maintenance", env=env, timeout=1500))


def update(tool, change, data):
    new, text = change
    base = git("rev-parse", "origin/main")
    clean(base)
    path = SCRIPTS / PINS[tool]
    target = HOME / ".chezmoiscripts" / path.name.split("_", 3)[3]
    require(Path(run("chezmoi", "source-path", target)) == path, "unexpected pin source")
    candidate = WORK / "pin.sh"
    candidate.write_text(text)
    run("bash", "-n", candidate)
    checker = Path(run("mise", "where", "github:koalaman/shellcheck@0.11.0"))
    run(checker / "shellcheck", "-e", "SC2016", candidate)
    require(idle(), "new work started")
    unit = UNITS[tool]
    pending = WORK / "pending"
    pending.write_text(f"{tool} {new} base {base}\n")
    sha = None
    applying = False
    try:
        run("systemctl", "--user", "stop", unit)
        backup(tool)
        clean(base)
        run("chezmoi", "edit", "--hardlink=false", target,
            env=dict(os.environ, EDITOR=f"cp {candidate}"))
        require(path.read_text() == text, "pin changed during edit")
        print(git("diff", "--", path))
        git("diff", "--check", "--", path)
        diff = run("chezmoi-with-op", "diff", "--include=scripts")
        require(target.name in diff, "missing installer change")
        git("commit", "-S", "-m", f"chore: pin {tool} v{new}", "--", path)
        sha = git("rev-parse", "HEAD")
        clean(sha)
        require(git("rev-parse", "HEAD^") == base and git("log", "-1", "--format=%G?") == "G"
                and git("diff", "--name-only", base, sha) == str(path.relative_to(ROOT))
                and git("show", f"HEAD:{path.relative_to(ROOT)}") == text.strip(),
                "unexpected signed change")
        print(git("show", "--format=fuller", "--show-signature", sha))
        applying = True
        run("chezmoi-with-op", "--no-tty", "apply", timeout=1800)
        validate(data, sha)
        clean(sha)
    except Exception:
        try:
            if sha:
                clean(sha)
                require(git("rev-parse", "HEAD^") == base and
                        git("diff", "--name-only", base, sha) == str(path.relative_to(ROOT))
                        and path.read_text() == text, "manual recovery required")
                git("reset", "--keep", base)
            elif path.read_text() == text and git("rev-parse", "HEAD") == base:
                git("restore", "--worktree", "--", path)
            if applying:
                restore(tool)
            clean(base)
            pending.unlink()
        finally:
            run("systemctl", "--user", "start", unit)
        raise

    # A lost push response can mean publication succeeded. Never reset after this point.
    git("push", "origin", f"{sha}:refs/heads/main")
    git("fetch", "--quiet", "origin")
    require(git("rev-parse", "origin/main") == sha, "verify remote publication")
    clean(sha)
    marker = SYNC / "applied-sha.tmp"
    marker.write_text(sha + "\n")
    marker.replace(SYNC / "applied-sha")
    pending.unlink()
    return f"{tool} {new} ({sha[:12]})"


def browser():
    uv = HERMES / "bin/uv"
    cli = HERMES / "bin/browser-use"
    require(cli.is_file(), "Browser Use installation missing")
    before = run(cli, "--version")
    run(uv, "tool", "upgrade", "browser-use", timeout=600,
        env=dict(os.environ, UV_TOOL_BIN_DIR=str(cli.parent)))
    after = run(cli, "--version")
    return after if before != after else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="report pending releases without updating")
    args = parser.parse_args()
    WORK.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (WORK / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with (SYNC / "run.lock").open("a") as sync:
            fcntl.flock(sync, fcntl.LOCK_EX)
            preflight()
        changes = {tool: release(tool) for tool in UNITS}
        print("Releases:", {t: c[0] if c else "current" for t, c in changes.items()})
        if args.check:
            print("Idle:", idle())
            return
        notices = []
        try:
            wait_idle()
            result = browser()
            if result:
                notices.append(result)
            for tool in UNITS:
                if not changes[tool]:
                    continue
                wait_idle()
                with (SYNC / "run.lock").open("a") as sync:
                    fcntl.flock(sync, fcntl.LOCK_EX)
                    data = preflight()
                    # Setup sync can apply other commits during the wait, so read the pin again.
                    change = release(tool)
                    if change:
                        notices.append(update(tool, change, data))
        finally:
            if notices:
                run("hermes", "send", "--to", "telegram", "Updated " + ", ".join(notices))


if __name__ == "__main__":
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    try:
        main()
    except Exception:
        if "--check" not in sys.argv:
            run("hermes", "send", "--to", "telegram",
                "Agent maintenance failed. Check journalctl --user -u agent-maintenance.service and the local checkout before retrying.")
        raise
