# Brainvester

**Git-backed multi-agent Second Brain engine for Obsidian vaults.**

Brainvester turns a **private GitHub repository** into a shared, conflict-free *Compiled LLM Wiki* across multiple devices and AI coding agents (Claude Code, OpenCode, Hermes, Orca, T3 Code, and others)—with **zero external Python dependencies**.

> **Important Security Model (2-Repo Separation):**
> - **`brainvester` (Public):** Contains only the CLI engine, sync daemon, secret guard, atomic leader lock, and empty vault templates.
> - **Your Obsidian Vault (Private Repo):** Keep your personal notes (`SOUL.md`, `CRITICAL_FACTS.md`, `raw/`, `wiki/`, `crew/`) in a separate **Private** GitHub repository.

---

## Core Architecture

1. **Single `main` Branch + Append-Only Parallel Writes:**
   All active agents on a device share one local clone and write unique files (`YYYY-MM-DD_HHMMSS_<device>_<agent>_<id>.md`) via atomic `.tmp -> .md` renames into `raw/inbox/` and `crew/events/`.
2. **One Sync Worker per Device (`brainvester sync`):**
   AI agents never run raw Git commands directly. One local mutex-guarded sync cycle runs:
   `Local Mutex -> Secret Guard -> Local Commit -> git pull --rebase -> git push (retry loop) -> Conflict Fallback`.
3. **Secret Guard & Local Quarantine:**
   Scans new/modified files before staging for common API keys and private key blocks; suspicious files are automatically moved to `.brain/local/quarantine/` and logged to `.brain/local/alerts.log`.
4. **Serverless Atomic Leader Election (`lock/leader`):**
   When multiple devices/agents are online without a 24/7 server, Brainvester uses Git plumbing (`hash-object`, `mktree`, `commit-tree`) and `--force-with-lease` Compare-And-Swap on a dedicated `lock/leader` branch so **exactly one** active compiler runs—without ever switching branches in your live Obsidian working tree.

---

## Installation

Requires **Python 3.10+** and **Git**.

```bash
git clone git@github.com:maulanaadib/brainvester.git
cd brainvester
pip install -e .
```

---

## Quickstart

1. Create a **Private** GitHub repository for your vault (e.g. `my-second-brain`) and clone it locally.
2. Initialize the 3-layer vault structure:
   ```bash
   brainvester init --vault /path/to/my-second-brain
   ```
3. Capture an atomic cross-agent handoff event or raw inbox note:
   ```bash
   brainvester capture --vault /path/to/my-second-brain --kind event --agent claudecode --text "Initialized Second Brain vault."
   ```
4. Run an atomic sync cycle:
   ```bash
   brainvester sync --vault /path/to/my-second-brain
   ```
5. Test atomic leader election against your remote:
   ```bash
   brainvester elect-test --vault /path/to/my-second-brain
   ```

You can also set `OBSIDIAN_VAULT_PATH` once in your environment so `--vault` can be omitted.

---

## Development & Tests

```bash
python -m unittest discover -s tests -v
```
