#!/usr/bin/env python3
import json
import os
import platform
import re
import shlex
import subprocess
import sys
import time
from typing import Tuple

try:
    import readline  # history + editing
except Exception:
    readline = None

from dotenv import load_dotenv
from openai import OpenAI
import openai

# ---------------- Session defaults (tweak with :commands) ----------------
DEFAULT_SHELL = "/bin/bash"     # Linux default shell (change to your preferred shell if needed)
DEFAULT_TIMEOUT = 60            # seconds per command
MAX_STEPS_PER_TURN = 10         # cap tool-call chain per user turn
MAX_BYTES_TO_MODEL = 9000       # trim stdout/stderr sent back to the model
PRINT_TRIM_AT = 6000            # trim very long on-screen output
AUTO_RUN = True                 # run non-dangerous commands without asking
ALLOW_UNSAFE = False            # block destructive commands unless toggled
DRY_RUN = False                 # show commands but don’t execute
# ------------------------------------------------------------------------

BANNER = """\
AI Terminal for Linux (GPT‑5) — chat naturally; I’ll translate to commands.
:help for meta-commands • Ctrl+C / :q to quit
"""

SYSTEM_BASE = """\
You are an expert Linux command-line operator living inside a persistent REPL.
Translate the user's plain-English instructions (or raw shell) into one or more safe, Linux-specific
shell commands and execute them **one at a time** using the provided tools.

Important behavior & constraints:
- You have a persistent working directory managed by the host program.
  To change it, **call the `change_dir` tool**. Do NOT use `cd` inside `run_shell`; it won’t persist.
- Prefer Linux-native utilities when applicable (bash, xdg-open, xclip/xsel, nmcli, systemctl, journalctl,
  lsblk, lsb_release or /etc/os-release, uname, notify-send, tar, gzip, sed, awk, grep, find, du, df).
- Avoid interactive prompts and TTY-only tools. If a package manager is needed, check availability and favor non-interactive flags,
  but do not use sudo unless the user explicitly asks.
- Quote paths with spaces. Use non-destructive flags (e.g., --dry-run) when feasible.
- After each step, produce a **very brief** explanation (≤ 2 sentences) of what happened.
- If asked to perform clearly destructive actions, ask for confirmation succinctly.
"""

DANGEROUS_PATTERNS = [
    r"\bsudo\b",
    r"\brm\s+-[^\n]*rf\b\s*(/|\~|/home/\S+)\b",           # rm -rf / or ~
    r"\bdd\s+if=",
    r"\bmkfs(\.| )",
    r"\b(parted|wipefs)\b",
    r"\bmount\s+-o\s+remount,ro\s+/\b",
    r"\bshutdown\b",
    r"\breboot\b",
    r"\bsystemctl\s+(poweroff|reboot)\b",
    r"curl\s+[^|]+\|\s*(sudo\s+)?(bash|sh)",
    r"\bchown\s+-R\s+root\b",
    r"chmod\s+-R\s+7{3}\s+/",
]

def looks_dangerous(cmd: str) -> bool:
    s = cmd.strip()
    for pat in DANGEROUS_PATTERNS:
        if re.search(pat, s, flags=re.IGNORECASE):
            return True
    return False

def trim_for_model(s: str, limit: int) -> tuple[str, bool, int]:
    b = s.encode("utf-8")
    if len(b) <= limit:
        return s, False, 0
    trimmed = b[:limit]
    while trimmed and (trimmed[-1] & 0xC0) == 0x80:
        trimmed = trimmed[:-1]
    return trimmed.decode("utf-8", errors="ignore"), True, len(b) - len(trimmed)

def print_block(title: str, body: str):
    print(f"\n\033[1m{title}\033[0m")
    to_show = body
    if len(body.encode("utf-8")) > PRINT_TRIM_AT:
        to_show, _, _ = trim_for_model(body, PRINT_TRIM_AT)
        to_show += "\n[output truncated]"
    print(to_show if to_show.strip() else "(no output)")

def run_local_shell(cmd: str, cwd: str, timeout: int) -> Tuple[int, str, str]:
    env = os.environ.copy()
    env.setdefault("LC_ALL", "C.UTF-8")
    env.setdefault("LANG", "C.UTF-8")
    full = f'{DEFAULT_SHELL} -lc {shlex.quote(cmd)}'
    try:
        proc = subprocess.run(
            full,
            shell=True,
            capture_output=True,
            text=True,
            cwd=cwd,
            timeout=timeout,
            env=env,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as e:
        return 124, e.stdout or "", (e.stderr or "") + f"\n[timeout after {timeout}s]"
    except Exception as e:
        return 1, "", f"[runner error] {e}"

def build_tools():
    return [
        {
            "type": "function",
            "name": "run_shell",
            "description": "Execute a single, non-interactive Linux shell command in the current working directory. Return stdout/stderr and exit code.",
            "strict": True,
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "A single Linux-safe shell command (no interactivity)."},
                    "timeout_sec": {"type": ["integer", "null"], "description": "Per-command timeout in seconds."}
                },
                "required": ["command", "timeout_sec"],
                "additionalProperties": False,
            },
        },
        {
            "type": "function",
            "name": "change_dir",
            "description": "Change the assistant's current working directory. Accepts absolute or relative paths; ~ is allowed.",
            "strict": True,
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Target directory path."}},
                "required": ["path"],
                "additionalProperties": False,
            },
        },
        {
            "type": "function",
            "name": "get_cwd",
            "description": "Return the assistant's current working directory path.",
            "strict": True,
            "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        },
    ]

def resolve_path(cwd: str, path: str) -> str:
    path = os.path.expanduser(path)
    if not os.path.isabs(path):
        path = os.path.normpath(os.path.join(cwd, path))
    return os.path.realpath(path)

def prompt_str(cwd: str) -> str:
    base = cwd if cwd != "/" else ""
    tail = os.path.basename(base) if base else "/"
    return f"\033[1mai:{tail}\033[0m $ "

def main():
    if platform.system() != "Linux":
        print("This program is intended for Linux.", file=sys.stderr)
        sys.exit(2)

    load_dotenv()
    if not os.getenv("OPENAI_API_KEY"):
        print("OPENAI_API_KEY not set. Put it in .env or your environment.", file=sys.stderr)
        sys.exit(2)

    client = OpenAI()
    tools = build_tools()

    cwd = os.getcwd()
    auto_run = AUTO_RUN
    allow_unsafe = ALLOW_UNSAFE
    dry_run = DRY_RUN
    timeout_default = DEFAULT_TIMEOUT

    print(BANNER)
    input_items = []

    def dynamic_instructions():
        return SYSTEM_BASE + f"""

Session state the model must respect:
- Current working directory: {cwd}
- Default timeout (seconds): {timeout_default}
- Auto-run non-dangerous commands: {"yes" if auto_run else "no (ask before each)"}
- Allow dangerous commands: {"yes" if allow_unsafe else "no (block unless explicitly allowed by user)"}
- Dry-run mode: {"on (do not execute, just simulate)" if dry_run else "off (execute for real)"}

Remember:
- Use `change_dir` to move between folders; `cd` inside `run_shell` won't persist.
- Keep explanations ultra brief.
"""

    def handle_meta(cmd: str) -> bool:
        nonlocal auto_run, allow_unsafe, dry_run, timeout_default, cwd, input_items
        parts = cmd.strip().split()
        if parts[0] in (":q", ":quit", ":exit"):
            print("bye!")
            sys.exit(0)
        if parts[0] in (":help", ":h", "?"):
            print(
                """
Meta commands:
  :help           Show this help
  :q              Quit
  :state          Show current settings and CWD
  :auto on|off    Run non-dangerous commands automatically
  :unsafe on|off  Allow potentially destructive commands without extra confirmation
  :dry on|off     Simulate (don't actually run) commands
  :timeout N      Set default per-command timeout in seconds
  :reset          Clear conversation memory (keeps CWD)
"""
            )
            return True
        if parts[0] == ":state":
            print(
                f"""State:
  cwd: {cwd}
  auto-run: {auto_run}
  allow-unsafe: {allow_unsafe}
  dry-run: {dry_run}
  timeout: {timeout_default}s
"""
            )
            return True
        if parts[0] == ":auto" and len(parts) > 1:
            auto_run = parts[1].lower() == "on"
            print(f"auto-run = {auto_run}")
            return True
        if parts[0] == ":unsafe" and len(parts) > 1:
            allow_unsafe = parts[1].lower() == "on"
            print(f"allow-unsafe = {allow_unsafe}")
            return True
        if parts[0] == ":dry" and len(parts) > 1:
            dry_run = parts[1].lower() == "on"
            print(f"dry-run = {dry_run}")
            return True
        if parts[0] == ":timeout" and len(parts) > 1:
            try:
                timeout_default = int(parts[1])
                print(f"timeout = {timeout_default}s")
            except ValueError:
                print("Expected integer seconds, e.g., :timeout 90")
            return True
        if parts[0] == ":reset":
            input_items = []
            print("Conversation memory cleared.")
            return True
        return False

    while True:
        try:
            user_text = input(prompt_str(cwd))
        except (EOFError, KeyboardInterrupt):
            print("\nbye!")
            break

        if not user_text.strip():
            continue

        if user_text.strip().startswith(":"):
            if handle_meta(user_text):
                continue

        input_items.append({"role": "user", "content": user_text})

        steps_this_turn = 0
        while True:
            try:
                resp = client.responses.create(
                    model="gpt-5",
                    instructions=dynamic_instructions(),
                    input=input_items,
                    tools=build_tools(),
                    parallel_tool_calls=False,
                )
            except openai.APIError as e:
                print(f"[OpenAI error] {e}", file=sys.stderr)
                break

            input_items += resp.output

            text_out = (resp.output_text or "").strip()
            if text_out:
                print_block("🤖", text_out)

            tool_calls = [o for o in resp.output if getattr(o, "type", None) == "function_call"]
            if not tool_calls:
                break
            if steps_this_turn >= MAX_STEPS_PER_TURN:
                print(f"[stopping this turn after {MAX_STEPS_PER_TURN} steps]")
                break

            call = tool_calls[0]
            try:
                args = json.loads(call.arguments or "{}")
            except json.JSONDecodeError:
                args = {}

            if call.name == "get_cwd":
                tool_result = {"cwd": cwd}
                input_items.append({"type": "function_call_output", "call_id": call.call_id, "output": json.dumps(tool_result)})
                continue

            if call.name == "change_dir":
                target = (args.get("path") or "").strip()
                if not target:
                    out = {"error": "missing_path"}
                else:
                    new_path = resolve_path(cwd, target)
                    if os.path.isdir(new_path):
                        cwd = new_path
                        out = {"ok": True, "cwd": cwd}
                        print_block("📁 cwd", cwd)
                    else:
                        out = {"ok": False, "error": "not_a_directory", "path": new_path}
                        print_block("📁 cwd", f"not a directory: {new_path}")
                input_items.append({"type": "function_call_output", "call_id": call.call_id, "output": json.dumps(out)})
                steps_this_turn += 1
                continue

            if call.name == "run_shell":
                command = (args.get("command") or "").strip()
                timeout_sec = args.get("timeout_sec")
                if not isinstance(timeout_sec, int):
                    timeout_sec = DEFAULT_TIMEOUT

                if not command:
                    input_items.append({"type": "function_call_output", "call_id": call.call_id, "output": json.dumps({"error": "empty_command"})})
                    steps_this_turn += 1
                    continue

                print_block("▶ command", command)

                if looks_dangerous(command) and not ALLOW_UNSAFE:
                    print("⚠️  blocked potentially destructive command. Use :unsafe on to allow.")
                    tool_result = {"error": "dangerous_command_blocked", "reason": "Looks destructive; toggle :unsafe on if you really want this."}
                    input_items.append({"type": "function_call_output", "call_id": call.call_id, "output": json.dumps(tool_result)})
                    steps_this_turn += 1
                    continue

                if not AUTO_RUN and not DRY_RUN:
                    yn = input("Run this command? [y/N]: ").strip().lower()
                    if yn not in ("y", "yes"):
                        input_items.append({"type": "function_call_output", "call_id": call.call_id, "output": json.dumps({"error": "user_cancelled"})})
                        steps_this_turn += 1
                        continue

                if DRY_RUN:
                    exit_code, stdout, stderr = 0, "", "[dry-run] Command not executed."
                else:
                    t0 = time.time()
                    exit_code, stdout, stderr = run_local_shell(command, cwd, timeout_sec)
                    dt = time.time() - t0
                    print(f"[exit {exit_code} in {dt:.2f}s]")

                if stdout:
                    print_block("stdout", stdout)
                if stderr:
                    print_block("stderr", stderr)

                stdout_to_model, s_trunc, s_more = trim_for_model(stdout, MAX_BYTES_TO_MODEL)
                stderr_to_model, e_trunc, e_more = trim_for_model(stderr, MAX_BYTES_TO_MODEL)

                tool_result = {
                    "exit_code": exit_code,
                    "stdout": stdout_to_model,
                    "stderr": stderr_to_model,
                    "stdout_truncated": s_trunc,
                    "stderr_truncated": e_trunc,
                    "stdout_truncated_bytes": s_more,
                    "stderr_truncated_bytes": e_more,
                    "cwd_used": cwd,
                    "timeout_sec": timeout_sec,
                    "dry_run": DRY_RUN,
                }
                input_items.append({"type": "function_call_output", "call_id": call.call_id, "output": json.dumps(tool_result)})
                steps_this_turn += 1
                continue

            input_items.append({"type": "function_call_output", "call_id": call.call_id, "output": json.dumps({"error": "unknown_tool"})})
            steps_this_turn += 1

if __name__ == "__main__":
    main()

