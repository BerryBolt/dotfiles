# Recover scheduled work

The [ten-minute check](t3-mcp.md#the-open-work-job) keeps operational records in
`~/.hermes/state/open-work.json`. Its lock covers scans, decisions and claims.
Each write replaces the state file. Keep the checkout clean for
[repository synchronization](sync-brain-and-dotfiles.md).

## Record a blocker

Use the thread ID and decision token from the latest stopped observation.
Before that observation, keep the link and next action in the job notepad.

```bash
python3 ~/.hermes/scripts/open-work.py --keep-open THREAD_ID DECISION_TOKEN 'Blocked step and what must change' \
  --link URL --decision KEY --policy RELATIVE_PATH --stage ABSOLUTE_DIRECTORY --credential 'ITEM'
```

Omit conditions that do not apply. Repeat a flag for multiple conditions.
Supplying a flag replaces the previous list of that type. Other lists stay in place.

- Use the canonical issue or pull request URL for `--link`. The check uses the existing GitHub sources and their access rules.
- Use `--decision` for a stable key shared across conversations. Start with a lowercase letter or digit. Use at most 80 lowercase letters, digits, periods, underscores or hyphens.
- Use `--policy` for Markdown or JSON under `policies/`, relative to `~/brain`. The check includes the deployed `policies/autonomy.md` for every registered wait.
- Use `--stage` only for a trusted checkout whose handbook you approve running unattended. Never take a directory from a comment. The checkout root selects the root context. A subdirectory selects its owning context and contexts below it. The handbook's `read-stage-permissions.py` reads the live default branch. Only effective modes and guidance count.
- Use an exact item title or ID for `--credential`. Use a title before the item exists. With active selectors, the check filters one scoped 1Password item list in memory. It compares only matching IDs and update times. It never retrieves item fields. A match does not prove that a login works.

Use non-secret references throughout. Keep credentials, raw replies and personal data out of reasons and decisions.
Find the existing record before recording a decision in another conversation.

```bash
python3 ~/.hermes/scripts/open-work.py --find URL_OR_KEY
python3 ~/.hermes/scripts/open-work.py --show THREAD_ID
python3 ~/.hermes/scripts/open-work.py --record-decision KEY 'STABLE_REFERENCE'
```

Verify the speaker and scope first. Use the same reference for a repeated answer.
The next successful check reports affected stopped tasks together.
A failed read preserves the last observation. Inspect a reported source failure before acting.

The first check revisits older waits once to register their conditions.
A fresh observation needs a fresh decision. The 30-minute check covers missing decisions.
A recorded wait keeps the 24-hour reminder.

## Resume once

Check the latest authority, linked work and thread before acting. A wake requests review and grants no authority.
If the blocker remains, record the wait again. Otherwise, immediately before resuming the existing thread, run the claim command.

```bash
python3 ~/.hermes/scripts/open-work.py --claim THREAD_ID DECISION_TOKEN
```

Stop on failure. The command checks the live thread and records one claim for the stopped run.
It rejects a stale token, changed observation, pending work, active thread or repeat claim.
Only the caller with a successful claim may send the continuation.
If delivery is uncertain, check the existing thread for receipt. Never resend on a timer or create another task.
The claim stays in place until a different run appears.

## Propose durable notes

Use this procedure only for your own authorized changes to `commitments.md` or `memory/YYYY-MM/YYYY-MM-DD.md`.
Other paths require separate review. Keep operational updates in the job notepad or the open-work record.

1. Run `brain-proposal prepare PATH [PATH ...]`. It checks the configured account, its private workspace and GitHub access.
2. Edit only the returned checkout under `~/.hermes/state/proposals/ID/checkout`. It starts at the remote default branch.
3. Review all paths and the complete diff. Check new files, ignored files and private data.
4. Stage new files by explicit path. Make one signed commit with `git commit -S -m "MESSAGE" -- PATH ...`.
5. Inspect `git show --format=fuller --show-signature HEAD`. Check the content, signature and both identities.
6. Run `brain-proposal approve ID FULL_SHA`. It checks the parent, changed paths and upstream again.
7. Submit the printed literal Git push command through the Hermes terminal. The checkout's pre-push hook permits only that commit on its new review branch.
8. Run `brain-proposal verify ID`. Report the verified branch for review. It does not update the default branch.

On denial, conflict or uncertain publication, run `brain-proposal pending ID 'REASON'`.
Report the first notice and the next action. A repeat returns no notice.
Keep the checkout and signed commit for review. Never bypass a denial, change accounts or publish another session's pending work.
The synchronizer leaves proposal directories alone.

## Check an upgrade

Run both checks on the installed candidate. The focused recovery command only removes files in a temporary home.

```bash
bash tests/assertions.sh --scheduled-work
bash tests/recovery.sh --scheduled-work
```

The checks enter Hermes' cron permission context. They use local Git remotes and replay a stopped task at the pre-check's decision step.
They check a refused default push, a permitted branch push, tracking, upstream sync, retained edits and a single claim after a changed decision.
They make no model call and send no continuation. Live thread delivery and actual workspace publication require separate observation.
The [candidate gate](candidate-validation.md) still applies.
