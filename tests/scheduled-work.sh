#!/bin/bash
# Exercise the installed cron policy with temporary checkouts and local Git remotes.
set -euo pipefail
source_dir=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
sha=$(git -C "$source_dir" rev-parse HEAD)
[[ $sha = "${EXPECTED_REVISION:-$sha}" ]]
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export PATH="$HOME/.local/bin:$HOME/.local/share/mise/shims:$PATH"
unset OP_SERVICE_ACCOUNT_TOKEN OP_VAULT OP_FORMAT
cm=$(mise which chezmoi)
mkdir -p "$work/.config/chezmoi" "$work/.hermes/scripts" "$work/.local/bin"
config="$work/.config/chezmoi/chezmoi.toml"
touch "$config"
targets=(.hermes/scripts/open-work.py .local/bin/brain-proposal .local/bin/sync-brain-and-dotfiles)
apply_tools() {
  HOME="$work" "$cm" --config "$config" --source "$source_dir" --destination "$work" \
    --persistent-state "$work/chezmoistate.boltdb" --no-tty apply --exclude=scripts "${targets[@]/#/$work/}"
}
apply_tools
if [[ $1 = recovery ]]; then
  # Only the private temporary home loses files. Keep its operational state.
  HOME="$work" python3 "$work/.hermes/scripts/open-work.py" --record-decision upgrade retained
  cp "$work/.hermes/state/open-work.json" "$work/before"
  rm "$work/.hermes/scripts/open-work.py" "$work/.local/bin/brain-proposal"
  rm "$work/chezmoistate.boltdb"
  apply_tools
  cmp "$work/before" "$work/.hermes/state/open-work.json"
fi
for target in "${targets[@]}"; do
  cmp "$work/$target" "$HOME/$target"
done
hermes-python "$source_dir" "$work" "$cm" <<'PY'
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import shlex
import subprocess
import sys

from approval.gate import check_all_command_guards
from cron.scheduler import _CronRunScope
from cron.scheduler_prompt import _parse_wake_gate

source, home, cm = map(Path, sys.argv[1:])
os.environ.update(HOME=str(home), XDG_STATE_HOME=str(home / ".local/state"),
                  XDG_CONFIG_HOME=str(home / ".config"), XDG_DATA_HOME=str(home / ".local/share"),
                  PATH=f"{home}/.local/bin:{cm.parent}:{os.environ['PATH']}")
os.umask(0o077)
workspace = home / "brain"
setup = home / ".local/share/chezmoi"
upstream = home / "upstream.git"
tracking = home / ".hermes/scripts/open-work.py"
sync = home / ".local/bin/sync-brain-and-dotfiles"


def run(*args):
    return subprocess.check_output(args, text=True, stdin=subprocess.DEVNULL, timeout=60).strip()


def cron(*args, denied=False):
    verdict = check_all_command_guards(shlex.join(map(str, args)), "local")
    if denied:
        assert verdict["approved"] is False and "cron_mode" in verdict["message"]
        return verdict
    assert verdict["approved"] is True, "scheduled command refused"
    return run(*args)


# Use three existing revisions. No new commit, credential or network access is needed.
head = run("git", "-C", source, "rev-parse", "HEAD")
previous = run("git", "-C", source, "rev-parse", "HEAD^")
base = run("git", "-C", source, "rev-parse", "HEAD^^")
run("git", "init", "-q", "--bare", "-b", "main", upstream)
run("git", "-C", upstream, "fetch", "-q", "--no-tags", source, base + ":refs/heads/main")
for checkout in (workspace, setup):
    run("git", "clone", "-q", "--no-local", upstream, checkout)
marker = home / ".local/state/sync-brain-and-dotfiles/applied-sha"
marker.parent.mkdir(parents=True)
marker.write_text(previous)

scope = _CronRunScope({"workdir": str(workspace)}, "scheduled-work-check", None)
scope.enter()
try:
    denied = cron("git", "-C", workspace, "push", "origin", base + ":refs/heads/main", denied=True)
    outside = subprocess.run(["brain-proposal", "prepare", "policies/access.md"],
                             capture_output=True, text=True, timeout=10)
    assert outside.returncode and "only commitments and dated notes" in outside.stderr
    cron("git", "-C", workspace, "push", "origin", base + ":refs/heads/scheduled/" + base)
    assert run("git", "-C", upstream, "rev-parse", "main") == base
    cron("python3", tracking, "--record-decision", "publication", "awaiting review")
    assert not run("git", "-C", workspace, "status", "--porcelain")
    run("git", "-C", upstream, "fetch", "-q", "--no-tags", source, previous + ":refs/heads/main")
    assert not _parse_wake_gate(cron(sync, "--scheduled"))
    assert run("git", "-C", workspace, "rev-parse", "HEAD") == previous

    # Replay the stopped task at the pre-check's observation boundary, without
    # dispatching an agent, contacting T3 or changing a user's job database.
    work = runpy.run_path(str(tracking))
    task = scope.task_id
    key = "t3:" + task
    observation = ([base, denied["approved"]], {"id": task, "kind": "t3-thread",
                                                "status": "failed", "latestRunId": base})

    def check():
        state = work["read_state"]()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            work["evaluate"](state, state.pop("_meta", {}), state.pop("_decisions", {}),
                             {key: (observation[0], observation[1].copy())}, set(), {})
        return _parse_wake_gate(output.getvalue())

    assert check()
    token = work["read_state"]()[key]["decisionToken"]
    cron("python3", tracking, "--keep-open", task, token, "requires a decision", "--decision", "publication")
    assert not check()
    cron("python3", tracking, "--record-decision", "unrelated", "reviewed")
    assert not check()
    cron("python3", tracking, "--record-decision", "publication", "use review branch")
    assert check()
    state = work["read_state"]()
    assert state[key]["decisionToken"] != token
    work["claim"](state[key], observation)
    work["write_state"](state)
    cron("python3", tracking, "--record-decision", "publication", "use review branch")
    assert not check()
    try:
        work["claim"](work["read_state"]()[key], observation)
    except SystemExit as error:
        assert "Already claimed" in str(error)
    else:
        raise RuntimeError("duplicate claim succeeded")

    # Preserve both the index and the working file as setup advances independently.
    run("git", "-C", upstream, "fetch", "-q", "--no-tags", source, head + ":refs/heads/main")
    marker.write_text(head)
    pending = workspace / "pending.md"
    pending.write_text(base)
    run("git", "-C", workspace, "add", "--", "pending.md")
    pending.write_text(task)
    assert _parse_wake_gate(cron(sync, "--scheduled"))
    assert run("git", "-C", workspace, "show", ":pending.md") == base
    assert run("git", "-C", workspace, "rev-parse", "HEAD") == previous
    assert run("git", "-C", setup, "rev-parse", "HEAD") == head
    assert pending.read_text() == task and not _parse_wake_gate(cron(sync, "--scheduled"))
    print("Cron permissions, tracking, sync, decision wake, single claim and quiet recheck passed.")
finally:
    scope.exit()
PY
