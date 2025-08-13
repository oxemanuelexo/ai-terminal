# AI Terminal (GPT‑5) — macOS & Linux

Two tiny REPL apps that feel like a terminal you can talk to.

- **`ai_terminal_macos.py`** — macOS version (uses `zsh`, prefers mac tools)
- **`ai_terminal_linux.py`** — Linux version (uses `bash`, prefers Linux tools)

You type plain English. The app asks **GPT‑5** to translate your request into one or more **safe shell commands**, runs them step‑by‑step, prints the exact commands and outputs, and gives a very short explanation. Conversation history is kept **in-session** so you can keep chatting and iterating.

Under the hood, both scripts use the **OpenAI Responses API** with **function calling** to let the model decide when to execute a tool and how to chain multiple steps.

> ⚠️ **Safety**  
> These scripts can run arbitrary shell commands. Destructive patterns (e.g., `sudo`, `rm -rf /`) are blocked by default. You can explicitly allow them via a toggle in the REPL, but you do so at your own risk.

---

## Quick start

### Requirements
- **Python 3.8+**. The official OpenAI Python SDK supports 3.8 or newer.
- macOS (for `ai_terminal_macos.py`) or Linux (for `ai_terminal_linux.py`)
- An OpenAI API key (stored in `.env` as `OPENAI_API_KEY`). The SDK reads keys from environment variables by default.

### Install

```bash
pip install openai python-dotenv
````

### Configure your API key

1. Copy `.env.example` to `.env`.
2. Paste your key:

```bash
cp .env.example .env
# then edit .env and set OPENAI_API_KEY=sk-...
```

Generate your key on the **[API Keys](https://platform.openai.com/settings/organization/api-keys)** page and set `OPENAI_API_KEY` in your `.env`. For setup tips and env vars, see the **[official SDK docs](https://platform.openai.com/docs/libraries)**.

---

## Run

```bash
# macOS
python ai_terminal_macos.py

# Linux
python ai_terminal_linux.py
```

You’ll see a prompt like:

```
ai:Desktop %     # macOS
ai:projects $    # Linux
```

Now just ask for tasks:

```
find the 5 largest folders in ~/Downloads
rename .jpeg to .jpg under ~/Pictures and tell me how many changed
show my OS version and the model/kernel
change directory to ~/Documents/projects
```

The assistant will:

1. turn your request into one or more commands,
2. run them one at a time,
3. show the exact command + stdout/stderr,
4. summarize the result in ≤2 sentences.

---

## REPL meta‑commands (both platforms)

```
:help           show this help
:q              quit
:state          show current settings and CWD
:auto on|off    run non-dangerous commands automatically or ask each time
:unsafe on|off  allow/deny clearly destructive commands
:dry on|off     simulate execution (don’t actually run)
:timeout N      set default per-command timeout in seconds
:reset          clear conversation memory (keeps CWD)
```

---

## How it works (high level)

* Each turn, the app sends your full running conversation to the **Responses API** and advertises three tools:

  * `run_shell(command, timeout_sec)` — run a single, *non‑interactive* shell command in the current working directory.
  * `change_dir(path)` — change the working directory for future commands.
  * `get_cwd()` — report the current working directory.

* When the model calls a tool, the app executes it locally and returns the result (exit code, stdout, stderr) back to the model. The model can then decide the **next** command—or finish with a short explanation. This is standard function‑calling flow with tool call outputs chained back into the next request.

* Conversation continuity is achieved by **appending prior inputs/outputs to each request**, as recommended for preserving state across turns.

For more about the Responses API and tools, see the official references and guides.

---

## macOS vs. Linux differences

* **Shell**: macOS uses `/bin/zsh`; Linux uses `/bin/bash`.
* **Preferred utilities**:

  * macOS: `open`, `pbcopy/pbpaste`, `mdfind`, `mdls`, `plutil`, `defaults`, `osascript`, `system_profiler`, `sw_vers`, etc.
  * Linux: `xdg-open`, `xclip`/`xsel`, `nmcli`, `systemctl`, `journalctl`, `lsblk`, `/etc/os-release`, `uname`, `notify-send`, etc.
* Both versions fall back to standard POSIX tools (`find`, `grep`, `sed -E`, `awk`, `xargs`, `du`, `df`).

---

## Tips

* Ask for **non‑interactive** operations (the runner doesn’t provide stdin).
* Use `:dry on` if you want to preview the commands before running for real.
* Keep tasks atomic; the model can chain steps if needed.

---

## Troubleshooting

* **“OPENAI\_API\_KEY not set”**
  Ensure `.env` exists with a valid key and that you ran `pip install python-dotenv`. The SDK picks keys from the environment.

* **Python errors about versions or imports**
  Confirm you’re on Python **3.8+** and installed `openai`.

* **The model won’t “remember” after restart**
  Session memory is in‑process only. If you want persistence across launches, open an issue—easy to add a simple JSON log.

---

## Security notes

* The app blocks obviously destructive patterns by default (e.g., `sudo`, `rm -rf /`, disk/partitioning commands). You can override via `:unsafe on`, but this is **dangerous**.
* Never paste secrets at the prompt. Treat this as a local tool that executes commands you’ve implicitly approved.

---

## Development

The code is intentionally small and readable. If you want streaming, richer prompts, or more tools (e.g., file read/write with diff previews), open a PR.

---

## License

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

This project is licensed under the **MIT License** — see [LICENSE](LICENSE) for the full text.

Copyright © 2025 **Emanuele Saladini**
