# Agent CLI updates

Chezmoi manages the update script and registers `update-agent-clis` in Hermes on every apply. Hermes runs it daily at 03:00 in its scheduler timezone, without a model call.

The script uses Omarchy's launchers to register missing tools, then runs `mise upgrade --yes --global --no-prune codex claude copilot`. It follows `latest` and sets the minimum release age to zero, matching Omarchy 4.0.6's launchers. Review that choice when Omarchy changes its launcher policy.

After all three version checks pass, `mise prune --yes --tools codex claude copilot` removes unused installations of these three tools. Mise retains versions used by running processes or tracked configurations. The job does not restart services. New CLI processes use the updated versions.

The first successful check sends all three versions to Telegram. Later checks send a message only when the versions change. Failed checks exit nonzero and identify the failed step. The full command output stays in the local log. A stopped Hermes gateway cannot run the job or send notices.

## Check an update

1. Run `hermes cron list` to find the job and its next run.
2. Run `hermes cron run update-agent-clis` to request a check.
3. Run `hermes cron runs <job-id> --limit 5` with the ID from the list to inspect completion and delivery.
4. Read `~/.local/state/agent-cli-updates/last-run.log` for the latest command output and versions.

If `XDG_STATE_HOME` is set, the log is under `$XDG_STATE_HOME/agent-cli-updates` instead. The same directory holds the last successful versions and the update lock. These files are runtime state and stay outside Git. Hermes retains its own run history, including silent checks.

For a direct check outside Hermes, run `bash ~/.hermes/scripts/update-agent-clis.sh`. This command records the result locally and prints notices, but sends no Telegram message.

Every successful check advances the saved versions, including direct checks. The next scheduled check stays silent if those versions match. The saved versions confirm a successful check, not Telegram receipt. Check Hermes' delivery history if a notice does not arrive.

## Reapply and recovery

Reapply restores the script and corrects the job's schedule and delivery settings. It preserves an intentional pause and stops if duplicate jobs exist. To resume a paused job, use its ID from `hermes cron list` with `hermes cron resume <job-id>`.

After a failed check, read the log, fix the reported cause, and request another check. Do not run another installer or change CLI version declarations outside Omarchy's route. See the [dependency policy](../policies/dependencies.md).

## Weekly maintenance

Before enrollment, [configure the external check-in](#missed-run-alerts). Enroll only one workstation that publishes to the default branch. With `chezmoi edit-config`, set `agent_maintenance = true` under `[data]`. Review `chezmoi-with-op diff` locally and run `chezmoi-with-op apply`. To disable future runs, set the value to `false` and reapply. The default is off.

The [timer](../home/dot_config/systemd/user/agent-maintenance.timer) runs on Sunday at 04:00 local time. A missed run starts when the user manager resumes. The [service](../home/dot_config/systemd/user/agent-maintenance.service) uses the default source checkout. It requires the standalone Browser Use installation under `~/.hermes/bin` and ShellCheck 0.11.0 under mise. Hermes manages its own browser engine separately.

- Check the schedule with `systemctl --user list-timers agent-maintenance.timer`.
- Check releases and activity without installing with `python3 ~/.local/share/chezmoi/scripts/agent-maintenance.py --check`.
- Start a run with `systemctl --user start agent-maintenance.service`.
- Read the results with `journalctl --user -u agent-maintenance.service`.

The [updater](../scripts/agent-maintenance.py) checks for stable releases. It waits for idle services with no time limit. It logs which services are busy when a wait starts and checks again every five minutes. It asks the running Hermes gateway for its live work, because the count in `~/.hermes/gateway_state.json` can stay above zero after a scheduled job ends. If the gateway gives no answer, the run fails. It upgrades Browser Use through uv and checks the version. For each new service release, it stops that service, copies its files and updates its pin. It signs the commit locally, applies it and runs [workstation checks](../tests/assertions.sh) with `--maintenance`. These include subscription calls and omit the separate Brave Search API request. Only a passing commit goes to `origin/main`. The updater fetches the destination to verify publication.

Hermes sends changes and failures to the configured Telegram home channel through `hermes send`. This command works without the gateway but requires a working CLI and Telegram connection. Check the journal if delivery fails. A run that still waits on Sunday at 08:00 stops the check-in. Find the busy service in the journal.

### Missed run alerts

The [heartbeat timer](../home/dot_config/systemd/user/agent-heartbeat.timer) runs every 15 minutes. The [health check](../scripts/agent-heartbeat.py) reports to Honeybadger only when both schedules pass. A single missed check-in covers either schedule, a stopped heartbeat timer or an offline workstation.

1. Sign in to [Honeybadger](https://app.honeybadger.io/) with the agent's `Honeybadger` Login in 1Password.
2. Open the maintenance project and select **Check-Ins**.
3. Create one simple check-in with a 30-minute report period and 15 minutes of grace.
4. Store its reporting URL in the `credential` field of `Honeybadger - Maintenance check-in` in the agent's vault. Use an API Credential linked to the Login. Keep the URL out of Git.
5. In **Settings**, open **Alerts & integrations**. Enable missing and reporting events for the agent and a confirmed external recipient.
6. After enrollment, run `systemctl --user start agent-heartbeat.service`. Verify the last check-in in Honeybadger.

The daily job must finish by 04:00 local time. The check reads Hermes' job record, so running the shell script directly does not satisfy it. A stopped gateway, paused job or failed result stops reporting.

The weekly job must finish by Sunday at 08:00 local time. The check uses the persistent timer's last trigger and the success file that systemd writes after the service exits successfully. The first deadline applies after enrollment. An inactive timer or failed service stops reporting immediately.

Honeybadger alerts after 45 minutes without a report and sends a recovery notice when reporting resumes. Inspect `journalctl --user -u agent-heartbeat.service` for the specific failure. Check both timers with `systemctl --user list-timers 'agent-*'`. After fixing the cause, run the failed job again and verify reporting. A vault or network failure also prevents check-ins.

### Recovery

The private directory `~/.local/state/agent-maintenance` holds one backup per service. If set, `XDG_STATE_HOME` replaces `~/.local/state`. The next backup for that service replaces the previous copy. A failed check before publication restores the previous pin and software when the checkout is unchanged and no new work prevents recovery. T3 recovery copies the saved executable back before running `t3 service install --allow-downgrade`. Hermes recovery reinstates the previous code and launchers. Neither path replaces live session databases.

If `pending` remains, inspect the journal, the recorded base commit, the working tree and the remote branch. Resolve the interrupted update before removing that record. A failed push can leave a verified local commit. Follow the [publication policy](../policies/git.md) and check the remote before retrying. Verify both services and run the workstation checks before clearing the record. Keep the backup if a data migration needs manual recovery.
