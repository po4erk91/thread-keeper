# Background work

Open **Settings** from the macOS menu bar or run `tk-agent-status` in a
terminal. Use `tk-agent-status --json` for details. The counter shows running
schedules out of enabled schedules. **Idle** means waiting. **Ready** means
work is due. **Off** means the schedule is disabled. A past run marked
**never** can also mean there is no recorded result yet.

## Pause background work

Use **Turn Off** in the menu to pause background work without losing your
individual schedules. To start paused on any platform, set this in
`~/.threadkeeper/.env` before connecting your client.

```dotenv
THREADKEEPER_DISABLE_BG_DAEMONS=1
```

Set it to `0` to resume. Reconnect your clients after changing the global
switch, especially if there is no running service to pick up the change.
On macOS, **Save & Restart** requests a reconnect. In a session server a value from the shell or client takes priority.
The shared host uses the file for its schedules.

Pausing schedules leaves your stored memories in place. Already launched
tasks and explicit requests can still use quota. Review on thread close
(`THREADKEEPER_AUTO_REVIEW`) and skill publication checks
(`THREADKEEPER_SKILL_HISTORY_GATE`) are separate controls. See
[skill quality checks](LEARNING.md#skill-quality-gates) before changing them.
To stop automatic menu-bar setup, set `THREADKEEPER_MENUBAR_AUTO_LAUNCH=0`.
That setting does not remove an existing login item.

## Choose a schedule

In **Learning Loop Agents** or **System Automation**, use the switch on
the card and select an interval. An interval of zero turns a schedule off.
Changing an interval may take effect on the next wake-up. A job can skip a
pass if there is nothing to process. The table shows the built-in intervals
in seconds before any local settings or presets.

| Schedule | Seconds | Setting |
| --- | ---: | --- |
| Ingest | 3 | `THREADKEEPER_INGEST_INTERVAL_S` |
| Retention | 0 | `THREADKEEPER_RETENTION_INTERVAL_S` |
| Shadow review | 0 | `THREADKEEPER_SHADOW_REVIEW_INTERVAL_S` |
| Extract | 0 | `THREADKEEPER_EXTRACT_INTERVAL_S` |
| Candidate reviewer | 0 | `THREADKEEPER_CANDIDATE_REVIEW_INTERVAL_S` |
| Proposal reviewer | 900 | `THREADKEEPER_PROPOSAL_REVIEW_INTERVAL_S` |
| Curator | 259200 | `THREADKEEPER_CURATOR_INTERVAL_S` |
| Dialectic miner | 0 | `THREADKEEPER_DIALECTIC_MINE_INTERVAL_S` |
| Dialectic validator | 0 | `THREADKEEPER_DIALECTIC_VALIDATE_INTERVAL_S` |
| Model router | 604800 | `THREADKEEPER_MODEL_ROUTER_INTERVAL_S` |
| Evolve reviewer | 0 | `THREADKEEPER_EVOLVE_REVIEW_INTERVAL_S` |
| Evolve applier | 0 | `THREADKEEPER_EVOLVE_APPLY_INTERVAL_S` |
| Probe | 0 | `THREADKEEPER_PROBE_INTERVAL_S` |
| Thread janitor | 0 | `THREADKEEPER_THREAD_JANITOR_INTERVAL_S` |
| Auto update | 86400 | `THREADKEEPER_AUTO_UPDATE_INTERVAL_S` |
| Skill updater | 302400 | `THREADKEEPER_SKILL_UPDATE_INTERVAL_S` |
| Spawn watchdog | 10 | `THREADKEEPER_SPAWN_BUDGET_POLL_S` |
| Memory guard | 30 | `THREADKEEPER_MEMORY_GUARD_POLL_S` |

The spawn watchdog needs a memory or runtime limit. Memory guard needs a
warning or stop threshold. An interval alone cannot activate these checks.
The Evolve researcher runs on the reviewer's schedule. Curator web research
requires Curator. The Archivist can run when a thread closes.

## Choose models and limit spending

**Auto** uses the model router's assignment when available. Choose a CLI on
the agent card to set its model and effort manually. Auto keeps those choices
for later. Until a decision arrives, the usual defaults and manual choices
apply. The router itself needs a concrete or inherited CLI.

In **Memory & Budgets** you can set `THREADKEEPER_SPAWN_TOKEN_BUDGET` and
`THREADKEEPER_SPAWN_COST_BUDGET_USD`. Zero disables the corresponding limit.
Before starting a worker, Thread Keeper checks recorded usage over the last
24 hours. An existing worker can finish over budget, and providers may omit
usage data. These limits cannot guarantee a maximum bill.

[macOS controls](../apps/macos-agent-status/README.md) · [Worker limits](AGENT_WORK.md) · [All settings](CONFIGURATION.md)

## Auto update

The default check runs daily. To opt out, set
`THREADKEEPER_AUTO_UPDATE_INTERVAL_S=0`. Leaving it on permits Thread Keeper
to fetch and run future maintainer code. The portable plugin pins its version
and disables this check.

- An editable checkout must have clean tracked files. The updater fetches
  the tracked branch, fast-forwards and reinstalls the editable package.
- A package installation checks the PyPI release files against the expected
  GitHub Trusted Publisher and digests before running the upgrade. A failed
  provenance check blocks the install and records the refusal.

After an update, `THREADKEEPER_AUTO_UPDATE_SETUP=check` previews changes to
client settings. Choose `apply` to let future updates rewrite them, or
`skip` to skip this step. After a successful import check the host restarts
in place. A standalone MCP server exits so the client can reconnect.
`THREADKEEPER_AUTO_UPDATE_RESTART=0` disables the restart. Check
`auto_update_pass` for the outcome.

## Notifications

Open **Settings → Notifications** on macOS. Set a polling interval, select
the events you care about and choose a delivery channel. The first run
skips previous events. Repeated failures have a cooldown. The checks read
local events and task results without calling a model.

```dotenv
THREADKEEPER_NOTIFY_POLL_S=30
THREADKEEPER_NOTIFY_LOOP_FAILURE=true
THREADKEEPER_NOTIFY_SKILL_MATERIALIZED=false
THREADKEEPER_NOTIFY_LESSON=false
THREADKEEPER_NOTIFY_CHANNEL=macos,log
THREADKEEPER_NOTIFY_FAILURE_COOLDOWN_S=3600
```

Setting `THREADKEEPER_NOTIFY_POLL_S=0` turns off notifications, including
menu-bar banners. On macOS, allow notifications for Thread Keeper in System
Settings. **Notification history** in the menu keeps up to 200 attempts.
Use **Copy details** to read a truncated message. An attempt can be recorded
even if macOS hides the banner. To inspect the history locally, run

```sh
~/Applications/ThreadKeeperAgentStatus.app/Contents/MacOS/ThreadKeeperAgentStatus --notification-history
```

[Back to Thread Keeper](../README.md#guides)
