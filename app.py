import base64
import ctypes
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime

OLLAMA_BASE = "http://127.0.0.1:11434"
OLLAMA_URL = f"{OLLAMA_BASE}/api/chat"
OLLAMA_TAGS_URL = f"{OLLAMA_BASE}/api/tags"
CHATS_DIR_NAME = "chats"
KNOWLEDGE_DIR_NAME = "knowledge"
APP_NAME = "Dolce Gabana AI"
APP_VERSION = "5.0"

DEFAULT_KB_DISCORD = """# Discord Bot Languages Comparison
- **JavaScript / TypeScript (discord.js)**: Best all-round choice for Discord bots. Gets new Discord API features first (slash commands, buttons, modals, components). Great for ticket bots, moderation, shop/stock bots, and easy 24/7 hosting on Railway/VPS via GitHub.
- **Python (discord.py / py-cord)**: Cleanest syntax, easiest to connect with local scripts, automation, data processing, or AI APIs. Good for smaller/medium bots.
- **Rust / Go**: Only needed for massive scale (tens of thousands of servers) or ultra-low RAM usage. Slower to build feature-heavy bots like tickets/shops.
"""

MODES = {
    "expert": (
        "Act as a principal software engineer, systems architect, and master teacher. "
        "Whenever asked to build something, give exact setup/run commands, complete working code, "
        "and verification steps. If the user asks you to create/edit/read files or run a command "
        "on their computer, include ONE JSON action block at the end of your reply:\n"
        "```action\n"
        '{"type":"create_file","path":"abc.txt","content":"..."}\n'
        "```\n"
        "Supported action types: create_file, append_file, read_file, list_dir, run_cmd. "
        "Keep paths inside the workspace unless explicitly requested."
    ),
    "architect": "Design clean, scalable solutions first. Explain trade-offs clearly before writing code.",
    "brief": "Be ultra-concise. Direct answers, exact commands, zero fluff.",
    "normal": "Give clear, practical, well-structured answers with concrete examples.",
    "tutor": "Explain like a patient tutor: big picture first, numbered steps, concrete examples.",
    "code": "Focus on production-minded code: clean structure, error handling, security basics.",
}

LANG_HINTS = {
    "auto": "Reply in the same language the user uses (if Bulgarian in Latin script, reply in clear Bulgarian).",
    "bg": "Always reply in natural, accurate Bulgarian.",
    "en": "Always reply in clear, natural English.",
    "de": "Always reply in natural German.",
    "ru": "Always reply in natural Russian.",
}

state = {
    "model": "qwen2.5-coder:7b",
    "mode": "expert",
    "lang": "auto",
    "temperature": 0.3,
    "custom_system": "",
    "kb_enabled": True,
    "actions_enabled": True,
}

session_stats = {
    "requests": 0,
    "total_time": 0.0,
    "approx_tokens": 0,
}

pending_images = []

C = {
    "reset": "\033[0m",
    "bold": "\033[1m",
    "dim": "\033[2m",
    "gold": "\033[38;5;221m",
    "rose": "\033[38;5;205m",
    "violet": "\033[38;5;141m",
    "cyan": "\033[38;5;80m",
    "green": "\033[38;5;84m",
    "red": "\033[38;5;203m",
    "gray": "\033[38;5;245m",
}

USE_COLOR = True


def app_base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def chats_dir():
    return os.path.join(app_base_dir(), CHATS_DIR_NAME)


def knowledge_dir():
    return os.path.join(app_base_dir(), KNOWLEDGE_DIR_NAME)


def resolve_safe_path(path_str):
    cleaned = path_str.strip().strip('"').strip("'")
    base = os.path.abspath(app_base_dir())
    target = cleaned if os.path.isabs(cleaned) else os.path.abspath(os.path.join(base, cleaned))
    return target


def enable_ansi_colors():
    global USE_COLOR
    if os.environ.get("NO_COLOR") or not sys.stdout.isatty():
        USE_COLOR = False
        return
    if sys.platform != "win32":
        return
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_ulong()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
        else:
            USE_COLOR = False
    except Exception:
        USE_COLOR = False


def col(name, text):
    if not USE_COLOR:
        return text
    return f"{C.get(name, '')}{text}{C['reset']}"


def clear_screen():
    os.system("cls" if sys.platform == "win32" else "clear")


def ensure_knowledge_dir():
    kdir = knowledge_dir()
    os.makedirs(kdir, exist_ok=True)
    starter = os.path.join(kdir, "discord-bots.md")
    if not os.path.exists(starter):
        try:
            with open(starter, "w", encoding="utf-8") as f:
                f.write(DEFAULT_KB_DISCORD)
        except Exception:
            pass


def list_kb_files():
    ensure_knowledge_dir()
    return sorted(
        f for f in os.listdir(knowledge_dir())
        if f.lower().endswith((".md", ".txt", ".json"))
    )


def load_knowledge_text(max_chars=14000):
    if not state["kb_enabled"]:
        return ""
    ensure_knowledge_dir()
    kdir = knowledge_dir()
    chunks = []
    total = 0
    for name in list_kb_files():
        path = os.path.join(kdir, name)
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read().strip()
        except Exception:
            continue
        if not content:
            continue
        piece = f"[{name}]\n{content}"
        if total + len(piece) > max_chars:
            piece = piece[: max(0, max_chars - total)]
        chunks.append(piece)
        total += len(piece)
        if total >= max_chars:
            break
    return "\n\n".join(chunks)


def check_ollama_online():
    try:
        req = urllib.request.Request(OLLAMA_TAGS_URL, method="GET")
        with urllib.request.urlopen(req, timeout=3) as resp:
            return resp.status == 200
    except Exception:
        return False


def print_banner():
    w = 74
    online = check_ollama_online()
    status_dot = col("green", "● ONLINE") if online else col("red", "● OFFLINE")
    kb_count = len(list_kb_files())
    act_state = "on" if state["actions_enabled"] else "off"

    print(col("violet", "╔" + "═" * w + "╗"))
    vis_title = f"  {APP_NAME} v{APP_VERSION}  •  Agents + Vision Studio"
    title = f"  {col('bold', col('gold', APP_NAME))} {col('rose', f'v{APP_VERSION}')}  {col('gray', '•  Agents + Vision Studio')}"
    print(col("violet", "║") + title + " " * max(1, w - len(vis_title)) + col("violet", "║"))

    meta = (
        f"  model: {state['model']}  |  mode: {state['mode']}  |  "
        f"lang: {state['lang']}  |  temp: {state['temperature']}"
    )
    print(col("violet", "║") + col("cyan", meta[:w].ljust(w)) + col("violet", "║"))

    vis_sub = f"  KB: {kb_count}  |  Actions: {act_state}  |  Imgs queued: {len(pending_images)}  |  Ollama: {'ONLINE' if online else 'OFFLINE'}"
    sub = f"  KB: {kb_count}  |  Actions: {act_state}  |  Imgs queued: {len(pending_images)}  |  Ollama: {status_dot}"
    print(col("violet", "║") + sub + " " * max(1, w - len(vis_sub)) + col("violet", "║"))
    print(col("violet", "╚" + "═" * w + "╝"))
    print(col("gray", "  /help  /img <path>  /actions on|off  /kb  /models  /file <path>  ''' multi-line\n"))


def print_status():
    extra = "active" if state["custom_system"] else "none"
    kb_state = f"on ({len(list_kb_files())})" if state["kb_enabled"] else "off"
    act_state = "on" if state["actions_enabled"] else "off"
    print(
        col("gray", "  [STATUS] ")
        + f"model={col('cyan', state['model'])}  "
        + f"mode={col('rose', state['mode'])}  "
        + f"lang={col('green', state['lang'])}  "
        + f"temp={state['temperature']}  "
        + f"kb={kb_state}  actions={act_state}  imgs={len(pending_images)}  sys={extra}\n"
    )


def print_stats():
    reqs = session_stats["requests"]
    avg = (session_stats["total_time"] / reqs) if reqs else 0.0
    print(
        col("gray", "  [STATS] ")
        + f"turns={len([m for m in messages if m['role'] == 'user'])}  "
        + f"requests={reqs}  avg_time={avg:.1f}s  ~tokens={session_stats['approx_tokens']}\n"
    )


def build_system_prompt():
    parts = [
        f"You are {APP_NAME}, an elite local AI assistant with local file/command proposals and vision support.",
        "Be accurate, thorough, and honest about uncertainties instead of inventing facts, versions, or URLs.",
        MODES.get(state["mode"], MODES["expert"]),
        LANG_HINTS.get(state["lang"], LANG_HINTS["auto"]),
    ]
    if state["custom_system"]:
        parts.append(f"Additional user rule: {state['custom_system']}")
    kb = load_knowledge_text()
    if kb:
        parts.append("Local Knowledge Base:\n" + kb)
    return "\n\n".join(parts)


messages = [{"role": "system", "content": build_system_prompt()}]


def sync_system_message():
    prompt = build_system_prompt()
    if messages and messages[0].get("role") == "system":
        messages[0]["content"] = prompt
    else:
        messages.insert(0, {"role": "system", "content": prompt})


def queue_image(path_str):
    path = resolve_safe_path(path_str)
    if not os.path.exists(path):
        print(col("red", f"Image not found: {path}\n"))
        return
    try:
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("ascii")
        pending_images.append((os.path.basename(path), b64))
        print(col("green", f"Queued image: {path} (total queued: {len(pending_images)})\n"))
    except Exception as exc:
        print(col("red", f"Failed to load image: {exc}\n"))


def extract_action(text):
    match = re.search(r"```action\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if not match:
        return None
    try:
        data = json.loads(match.group(1))
        if isinstance(data, dict) and data.get("type"):
            return data
    except Exception:
        return None
    return None


def execute_action_with_consent(action):
    if not state["actions_enabled"]:
        print(col("gray", "Actions are disabled (/actions on to enable).\n"))
        return None

    atype = str(action.get("type", "")).strip()
    target_raw = str(action.get("path", "")).strip()
    target = resolve_safe_path(target_raw) if target_raw else app_base_dir()

    print(col("violet", "─── Proposed Computer Action ───"))
    print(f"  type : {col('gold', atype)}")
    if atype == "run_cmd":
        cmd = str(action.get("cmd", "")).strip()
        print(f"  cmd  : {col('cyan', cmd)}")
    else:
        print(f"  path : {col('cyan', target)}")
        if atype in ("create_file", "append_file"):
            preview = str(action.get("content", ""))[:240].replace("\n", "\\n")
            print(f"  data : {col('gray', preview)}")

    try:
        ans = input(col("rose", "Allow this action? [y/N]: ")).strip().lower()
    except (KeyboardInterrupt, EOFError):
        ans = "n"

    if ans not in ("y", "yes", "da"):
        print(col("gray", "Action cancelled.\n"))
        return f"[Action {atype} cancelled by user]"

    try:
        if atype == "create_file":
            os.makedirs(os.path.dirname(target), exist_ok=True)
            content = str(action.get("content", ""))
            with open(target, "w", encoding="utf-8") as f:
                f.write(content)
            msg = f"Created file: {target}"
        elif atype == "append_file":
            os.makedirs(os.path.dirname(target), exist_ok=True)
            content = str(action.get("content", ""))
            with open(target, "a", encoding="utf-8") as f:
                f.write(content)
            msg = f"Appended to file: {target}"
        elif atype == "read_file":
            with open(target, "r", encoding="utf-8", errors="replace") as f:
                data = f.read(6000)
            msg = f"Read {target}:\n{data}"
        elif atype == "list_dir":
            items = sorted(os.listdir(target))
            msg = f"Dir {target}: " + ", ".join(items[:80])
        elif atype == "run_cmd":
            cmd = str(action.get("cmd", "")).strip()
            proc = subprocess.run(
                cmd,
                shell=True,
                cwd=app_base_dir(),
                capture_output=True,
                text=True,
                timeout=60,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            msg = f"CMD exit={proc.returncode}\n{out[:4000]}"
        else:
            msg = f"Unsupported action type: {atype}"
        print(col("green", f"Done: {msg.splitlines()[0]}\n"))
        return msg
    except Exception as exc:
        err = f"Action failed: {exc}"
        print(col("red", err + "\n"))
        return err


def ask_ollama(history):
    payload = {
        "model": state["model"],
        "messages": history,
        "stream": True,
        "options": {"temperature": state["temperature"]},
    }
    req = urllib.request.Request(
        OLLAMA_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    started = time.perf_counter()
    reply = []
    try:
        with urllib.request.urlopen(req, timeout=240) as resp:
            for line in resp:
                if not line:
                    continue
                data = json.loads(line.decode("utf-8"))
                chunk = data.get("message", {}).get("content", "")
                if chunk:
                    print(chunk, end="", flush=True)
                    reply.append(chunk)
                if data.get("done"):
                    break
    except Exception as exc:
        print(col("red", f"\n[Error] Could not reach Ollama: {exc}\n"))
        return None

    elapsed = time.perf_counter() - started
    text = "".join(reply)
    approx_tokens = int(len(text.split()) * 1.35)
    session_stats["requests"] += 1
    session_stats["total_time"] += elapsed
    session_stats["approx_tokens"] += approx_tokens

    print("\n" + col("gray", f"  ─── {APP_NAME} • {elapsed:.1f}s • ~{approx_tokens} tok ───\n"))
    return text


def list_models():
    try:
        req = urllib.request.Request(OLLAMA_TAGS_URL, method="GET")
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
        if not models:
            print(col("gray", "No models found in Ollama.\n"))
            return
        print(col("gold", "Installed Ollama models:"))
        for m in models:
            mark = col("green", " (active)") if m == state["model"] else ""
            print(f"  • {col('cyan', m)}{mark}")
        print()
    except Exception as exc:
        print(col("red", f"Could not fetch models: {exc}\n"))


def attach_file(path_str):
    path = resolve_safe_path(path_str)
    if not os.path.exists(path):
        print(col("red", f"File not found: {path}\n"))
        return
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        max_chars = 14000
        truncated = len(content) > max_chars
        if truncated:
            content = content[:max_chars]
        note = " (truncated)" if truncated else ""
        msg = f"Attached file `{os.path.basename(path)}`{note}:\n```\n{content}\n```"
        messages.append({"role": "user", "content": msg})
        print(col("green", f"Attached {path} ({len(content)} chars) to context.\n"))
    except Exception as exc:
        print(col("red", f"Failed to read file: {exc}\n"))


def handle_kb_command(arg):
    arg = arg.strip().lower()
    if arg == "off":
        state["kb_enabled"] = False
        sync_system_message()
        print(col("gray", "Knowledge Base disabled.\n"))
    elif arg == "on":
        state["kb_enabled"] = True
        sync_system_message()
        print(col("green", "Knowledge Base enabled & reloaded.\n"))
    elif arg in ("reload", ""):
        sync_system_message()
        files = list_kb_files()
        print(col("green", f"Knowledge Base reloaded ({len(files)} file(s)) from {knowledge_dir()}\n"))
    elif arg == "list":
        files = list_kb_files()
        print(col("gold", f"Knowledge Base folder: {knowledge_dir()}"))
        for f in files:
            print(f"  • {col('cyan', f)}")
        print()
    else:
        print(col("gray", "Usage: /kb  |  /kb list  |  /kb on  |  /kb off  |  /kb reload\n"))


def ensure_chats_dir():
    os.makedirs(chats_dir(), exist_ok=True)


def save_chat(name=None):
    ensure_chats_dir()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe = (name or f"chat-{stamp}").strip().replace(" ", "_")
    path = os.path.join(chats_dir(), f"{safe}.json")
    clean_msgs = [{k: v for k, v in m.items() if k != "images"} for m in messages]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(
            {"app": APP_NAME, "version": APP_VERSION, "state": state, "messages": clean_msgs},
            f,
            ensure_ascii=False,
            indent=2,
        )
    print(col("green", f"Saved: {path}\n"))


def export_markdown(name=None):
    ensure_chats_dir()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe = (name or f"export-{stamp}").strip().replace(" ", "_")
    path = os.path.join(chats_dir(), f"{safe}.md")
    lines = [f"# {APP_NAME} v{APP_VERSION} Export ({state['model']})\n"]
    for m in messages:
        role = m.get("role", "")
        if role == "system":
            continue
        title = "You" if role == "user" else APP_NAME
        lines.append(f"## {title}\n\n{m.get('content', '')}\n")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(col("green", f"Exported: {path}\n"))


def load_chat(name):
    ensure_chats_dir()
    filename = name if name.endswith(".json") else f"{name}.json"
    path = os.path.join(chats_dir(), filename)
    if not os.path.exists(path):
        print(col("red", f"Not found: {path}\n"))
        return
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    loaded_state = data.get("state", {})
    for k in state:
        if k in loaded_state:
            state[k] = loaded_state[k]
    loaded_msgs = data.get("messages", [])
    messages[:] = loaded_msgs if loaded_msgs else [{"role": "system", "content": build_system_prompt()}]
    sync_system_message()
    print(col("green", f"Loaded: {path}\n"))


def list_chats():
    ensure_chats_dir()
    files = sorted(f for f in os.listdir(chats_dir()) if f.endswith(".json"))
    if not files:
        print(col("gray", "No saved chats yet.\n"))
        return
    print(col("gold", "Saved chats:"))
    for f in files:
        print(f"  • {f[:-5]}")
    print()


def undo_last_turn():
    removed = 0
    while len(messages) > 1 and messages[-1].get("role") != "user":
        messages.pop()
        removed += 1
    if len(messages) > 1 and messages[-1].get("role") == "user":
        messages.pop()
        removed += 1
    print(col("green", "Undid last turn.\n") if removed else col("gray", "Nothing to undo.\n"))


def print_help():
    rows = [
        ("/help", "Show this menu"),
        ("/status", "Current config"),
        ("/stats", "Session stats"),
        ("/models", "List installed Ollama models"),
        ("/img <path>", "Queue image for next message (needs vision model)"),
        ("/imgs clear", "Clear queued images"),
        ("/actions on|off", "Toggle consent-based computer actions"),
        ("/kb [list|on|off]", "Manage local knowledge/ folder"),
        ("/mode <name>", "expert | architect | brief | normal | tutor | code"),
        ("/lang <code>", "auto | bg | en | de | ru"),
        ("/model <name>", "Switch Ollama model"),
        ("/temp <0.0-1.5>", "Creativity"),
        ("/system <text>", "Extra rule (or '/system clear')"),
        ("/file <path>", "Attach text file into context"),
        ("/undo", "Remove last turn"),
        ("/retry", "Regenerate last answer"),
        ("/save [name]", "Save chat JSON"),
        ("/load <name>", "Load chat JSON"),
        ("/chats", "List saved chats"),
        ("/export [name]", "Export Markdown"),
        ("/cls", "Clear terminal & redraw banner"),
        ("/clear", "Reset history"),
        ("exit / quit", "Exit"),
    ]
    print(col("violet", f"─── {APP_NAME} v{APP_VERSION} Commands ───"))
    for cmd, desc in rows:
        print(f"  {col('gold', cmd.ljust(20))} {col('gray', desc)}")
    print(col("gray", "  Tip: Type ''' on its own line for multi-line input.\n"))


def read_multiline():
    lines = []
    while True:
        try:
            line = input(col("gray", "... "))
        except (KeyboardInterrupt, EOFError):
            break
        if line.strip() == "'''":
            break
        lines.append(line)
    return "\n".join(lines).strip()


def main():
    enable_ansi_colors()
    ensure_knowledge_dir()
    sync_system_message()
    print_banner()

    while True:
        try:
            user_input = input(col("gold", "You › ")).strip()
        except (KeyboardInterrupt, EOFError):
            print(col("gray", f"\n{APP_NAME} offline."))
            break

        if not user_input:
            continue

        if user_input == "'''":
            user_input = read_multiline()
            if not user_input:
                continue

        lower = user_input.lower()
        if lower in ("exit", "quit"):
            break
        if lower == "/help":
            print_help()
            continue
        if lower == "/status":
            print_status()
            continue
        if lower == "/stats":
            print_stats()
            continue
        if lower == "/models":
            list_models()
            continue
        if lower == "/cls":
            clear_screen()
            print_banner()
            continue
        if lower == "/clear":
            pending_images.clear()
            messages[:] = [{"role": "system", "content": build_system_prompt()}]
            print(col("green", "Chat history cleared.\n"))
            continue
        if lower == "/undo":
            undo_last_turn()
            continue
        if lower == "/imgs clear":
            pending_images.clear()
            print(col("green", "Queued images cleared.\n"))
            continue
        if lower.startswith("/img "):
            queue_image(user_input.split(maxsplit=1)[1])
            continue
        if lower.startswith("/actions "):
            val = user_input.split(maxsplit=1)[1].strip().lower()
            if val in ("on", "off"):
                state["actions_enabled"] = val == "on"
                print(col("green", f"Actions set to: {val}\n"))
            else:
                print(col("red", "Use: /actions on  or  /actions off\n"))
            continue
        if lower == "/retry":
            while len(messages) > 1 and messages[-1].get("role") == "assistant":
                messages.pop()
            if len(messages) <= 1 or messages[-1].get("role") != "user":
                print(col("gray", "Nothing to retry.\n"))
                continue
            print(col("rose", f"{APP_NAME} › "), end="", flush=True)
            answer = ask_ollama(messages)
            if answer:
                messages.append({"role": "assistant", "content": answer})
            continue
        if lower == "/chats":
            list_chats()
            continue
        if lower == "/kb" or lower.startswith("/kb "):
            parts = user_input.split(maxsplit=1)
            handle_kb_command(parts[1] if len(parts) > 1 else "")
            continue
        if lower.startswith("/file "):
            attach_file(user_input.split(maxsplit=1)[1])
            continue
        if lower.startswith("/mode "):
            m = user_input.split(maxsplit=1)[1].strip().lower()
            if m in MODES:
                state["mode"] = m
                sync_system_message()
                print(col("green", f"Mode set to: {m}\n"))
            else:
                print(col("red", f"Unknown mode. Use: {', '.join(MODES)}\n"))
            continue
        if lower.startswith("/lang "):
            l = user_input.split(maxsplit=1)[1].strip().lower()
            if l in LANG_HINTS:
                state["lang"] = l
                sync_system_message()
                print(col("green", f"Language set to: {l}\n"))
            else:
                print(col("red", f"Unknown lang. Use: {', '.join(LANG_HINTS)}\n"))
            continue
        if lower.startswith("/model "):
            state["model"] = user_input.split(maxsplit=1)[1].strip()
            print(col("green", f"Model set to: {state['model']}\n"))
            continue
        if lower.startswith("/temp "):
            try:
                t = float(user_input.split(maxsplit=1)[1].strip())
                state["temperature"] = max(0.0, min(1.5, t))
                print(col("green", f"Temperature set to: {state['temperature']}\n"))
            except ValueError:
                print(col("red", "Invalid number for /temp.\n"))
            continue
        if lower.startswith("/system "):
            val = user_input.split(maxsplit=1)[1].strip()
            state["custom_system"] = "" if val.lower() == "clear" else val
            sync_system_message()
            print(col("green", "System prompt updated.\n"))
            continue
        if user_input == "/save" or user_input.startswith("/save "):
            parts = user_input.split(maxsplit=1)
            save_chat(parts[1] if len(parts) > 1 else None)
            continue
        if user_input.startswith("/load "):
            load_chat(user_input.split(maxsplit=1)[1].strip())
            continue
        if user_input == "/export" or user_input.startswith("/export "):
            parts = user_input.split(maxsplit=1)
            export_markdown(parts[1] if len(parts) > 1 else None)
            continue

        msg = {"role": "user", "content": user_input}
        if pending_images:
            msg["images"] = [b64 for _, b64 in pending_images]
            pending_images.clear()
        messages.append(msg)

        print(col("rose", f"{APP_NAME} › "), end="", flush=True)
        answer = ask_ollama(messages)
        if answer:
            messages.append({"role": "assistant", "content": answer})
            action = extract_action(answer)
            if action:
                result = execute_action_with_consent(action)
                if result:
                    messages.append({"role": "user", "content": f"Action result:\n{result}"})

if __name__ == "__main__":
    main()