# Thread Keeper

**Keep working where you left off, even when you switch AI assistants.**

[![PyPI](https://img.shields.io/pypi/v/threadkeeper?label=PyPI&color=0369a1)](https://pypi.org/project/threadkeeper/)
[![Python](https://img.shields.io/pypi/pyversions/threadkeeper?color=0369a1)](https://pypi.org/project/threadkeeper/)
[![Tests](https://github.com/po4erk91/thread-keeper/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/po4erk91/thread-keeper/actions/workflows/test.yml)
[![License](https://img.shields.io/badge/license-MIT-0f766e)](https://github.com/po4erk91/thread-keeper/blob/main/LICENSE)

Thread Keeper gives your assistants a shared notebook on your computer. Save a decision in one conversation, find the reason behind it later and pick up the next task in another client.

| In Claude Code today | In Codex tomorrow |
| :--- | :--- |
| “Save this project decision in Thread Keeper. We use UTC for report exports so teams see the same dates.” | “Find our note about report exports. Why did we choose UTC?” |

[Install](#quickstart) · [Choose a client](https://github.com/po4erk91/thread-keeper/blob/main/docs/CLIENTS.md) · [Control background work](https://github.com/po4erk91/thread-keeper/blob/main/docs/BACKGROUND.md) · [Read the guides](#guides)

## Quickstart

You need Python 3.11 or later, [pipx](https://pipx.pypa.io/stable/installation/) and a supported client. Setup detects **Claude Code**, **Claude Desktop**, **Codex**, **Antigravity CLI**, **GitHub Copilot CLI** and **VS Code**.

**1. Install and preview** the changes to your clients.

```sh
pipx install 'threadkeeper[semantic]'
thread-keeper-setup --dry-run
```

**2. Review the list.** Setup registers a local MCP server in each detected client and updates supported instruction files. For one client, `uv` or a missing hook script in the preview, see [installation options](https://github.com/po4erk91/thread-keeper/blob/main/docs/INSTALLATION.md).

> **Before connecting** · Memory stays in a local database by default. Connected assistants can send recalled text to their providers. Background reviews and skill checks can use your model quota. [Choose what to share](https://github.com/po4erk91/thread-keeper/blob/main/docs/CLIENTS.md#memory-egress-cross-provider-privacy) or [pause background work](https://github.com/po4erk91/thread-keeper/blob/main/docs/BACKGROUND.md#pause-background-work).

**3. Connect and restart** the clients you want to use.

```sh
thread-keeper-setup
```

**4. Try the handoff above.** Ask your assistant to save the decision in Thread Keeper. Open a new chat in the same project and ask it to find the note. You can try both steps in one client.

## See what’s running

Run `tk-agent-status` in a terminal. On macOS, open the menu-bar icon and choose **Settings**. A counter like `0/6` means six schedules are enabled and none is running right now.

**[New in 0.36.1](https://github.com/po4erk91/thread-keeper/releases/tag/v0.36.1)** · With sync on, each machine now reviews only the conversations it imported itself. Before, every machine reviewed the same synced conversations again, multiplying the model time spent on them.

![Example macOS settings with Shadow review every 10 minutes and Proposal reviewer every 15 minutes. Auto shows the selected models.](https://raw.githubusercontent.com/po4erk91/thread-keeper/main/docs/macos-agent-settings.png)

## Guides

| I want to… | Start here |
| :--- | :--- |
| Switch clients or find a past conversation | [Client support and privacy](https://github.com/po4erk91/thread-keeper/blob/main/docs/CLIENTS.md) · [Install, upgrade or remove](https://github.com/po4erk91/thread-keeper/blob/main/docs/INSTALLATION.md) |
| Control agents and spending | [macOS settings](https://github.com/po4erk91/thread-keeper/blob/main/apps/macos-agent-status/README.md) · [Schedules](https://github.com/po4erk91/thread-keeper/blob/main/docs/BACKGROUND.md) · [Configuration](https://github.com/po4erk91/thread-keeper/blob/main/docs/CONFIGURATION.md) |
| Reuse lessons and improve skills | [Learning](https://github.com/po4erk91/thread-keeper/blob/main/docs/LEARNING.md) · [Curator](https://github.com/po4erk91/thread-keeper/blob/main/docs/CURATOR.md) · [Skill checks](https://github.com/po4erk91/thread-keeper/blob/main/docs/CURATOR_CALIPER.md) |
| Delegate work or review proposed changes | [Agent coordination](https://github.com/po4erk91/thread-keeper/blob/main/docs/AGENT_WORK.md) · [Evolve](https://github.com/po4erk91/thread-keeper/blob/main/docs/EVOLVE.md) |
| Protect or move my data | [Backups, encryption and deletion](https://github.com/po4erk91/thread-keeper/blob/main/docs/STORAGE.md) · [Sync trusted devices](https://github.com/po4erk91/thread-keeper/blob/main/docs/sync.md) |
| Troubleshoot or contribute | [Diagnostics](https://github.com/po4erk91/thread-keeper/blob/main/docs/DIAGNOSTICS.md) · [Evaluation](https://github.com/po4erk91/thread-keeper/blob/main/docs/EVALUATION.md) · [Architecture](https://github.com/po4erk91/thread-keeper/blob/main/docs/ARCHITECTURE.md) |

[Contributing](https://github.com/po4erk91/thread-keeper/blob/main/CONTRIBUTING.md) · [Report a problem](https://github.com/po4erk91/thread-keeper/issues) · [Security](https://github.com/po4erk91/thread-keeper/blob/main/SECURITY.md) · [MIT license](https://github.com/po4erk91/thread-keeper/blob/main/LICENSE)
