#!/usr/bin/env python3
"""session_manager.py — ends a session before its context gets too long. A Claude Code hook; reads the event on stdin.

A session moves through three phases, kept in ~/.claude-handoffs/state/<session id>.json:
  working    below the limit; nothing happens.
  requested  the limit was passed (or the person asked). Claude is told to stop at a safe point and write the handoff
             file. If it keeps working for `grace_tokens` more, PreToolUse refuses everything but the handoff and git.
  closed     the handoff is complete. The next session has been started, or its text handed over, and the turn is ended.
             New prompts are refused with the way to the next session; one that begins "continue here" reopens this one.

Settings, all optional, in ~/.claude-handoffs/config.json: see DEFAULTS. The limit is a judgement, not a measured
cliff: reliability falls gradually as context grows, and no study gives a number for coding work.
SESSION_MANAGER=off turns it off for one launch. Headless runs (claude -p, the Agent SDK) are left alone unless
SESSION_MANAGER=on, because nobody is there to follow the handoff.
"""
import datetime, json, os, re, shlex, subprocess, sys

HOME = os.environ.get("SESSION_MANAGER_HOME") or os.path.join(os.path.expanduser("~"), ".claude-handoffs")
DEFAULTS = {
    "handoff_at_tokens": 120000,    # hand off when this much context is in use...
    "handoff_at_percent": 60,       # ...or this share of the model's window, whichever comes first
    "min_work_tokens": 40000,       # but never before the session has done this much beyond what it started with
    "grace_tokens": 25000,          # further use allowed after the request, before work tools are refused
    "snooze_tokens": 50000,         # how much "continue here" buys
    "auto_start": True,             # start the next session; False always gives the text to paste
    "max_auto_chain": 5,            # sessions started one from another before a person has to start the next
}
SECTIONS = ["Goal", "Done and verified", "Decisions", "State of the files", "Not verified or blocked", "Next action"]
MAX_HANDOFF_CHARS = 9000
PART_RE = re.compile(r"\[session-manager part (\d+)\]")
CONTINUE_RE = re.compile(r"^\s*continue here\b", re.I)
HANDOFF_RE = re.compile(r"^\s*(/(session-manager:)?handoff\b|hand ?off now\b)", re.I)


# --- settings and state -------------------------------------------------------------------------------------------

def load(path, default):
    try:
        with open(path, encoding="utf-8") as f: value = json.load(f)
        return value if isinstance(value, dict) else default
    except (OSError, ValueError): return default


def settings():
    """DEFAULTS overlaid with config.json; a value of the wrong type is ignored rather than breaking every session."""
    cfg = dict(DEFAULTS)
    for key, value in load(os.path.join(HOME, "config.json"), {}).items():
        if key not in DEFAULTS: continue
        if isinstance(DEFAULTS[key], bool) == isinstance(value, bool) and isinstance(value, (int, float)): cfg[key] = value
    return cfg


def state_path(sid): return os.path.join(HOME, "state", re.sub(r"[^\w-]", "_", sid) + ".json")


def save(sid, state):
    path = state_path(sid)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f: json.dump(state, f)
    os.replace(path + ".tmp", path)


# --- measuring ----------------------------------------------------------------------------------------------------

def usage_tokens(line):
    """Context in use after the reply on this transcript line; None when the line is not a main-conversation reply."""
    if b'"usage"' not in line: return None
    try: entry = json.loads(line)
    except ValueError: return None
    if not isinstance(entry, dict) or entry.get("type") != "assistant" or entry.get("isSidechain"): return None
    usage = (entry.get("message") or {}).get("usage") or {}
    total = sum(usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens"))
    return total or None


def lines_backwards(path, chunk=262144):
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END); pos = f.tell(); parts = []
        while pos > 0:
            step = min(chunk, pos); pos -= step; f.seek(pos); block = f.read(step)
            if b"\n" not in block: parts.append(block); continue
            head, rest = block.split(b"\n", 1)
            yield from reversed((rest + b"".join(reversed(parts))).split(b"\n"))
            parts = [head]
        yield b"".join(reversed(parts))


def context_tokens(path):
    """Context in use now: from the latest reply, or 0 when the conversation was compacted after it."""
    try:
        for line in lines_backwards(path):
            if b'"compact_boundary"' in line:
                try:
                    if json.loads(line).get("subtype") == "compact_boundary": return 0
                except (ValueError, AttributeError): pass
            tokens = usage_tokens(line)
            if tokens: return tokens
    except OSError: pass
    return 0


def first_tokens(path):
    """What the session started with: system prompt, tools, skills and the first exchange."""
    try:
        with open(path, "rb") as f:
            for line in f:
                tokens = usage_tokens(line)
                if tokens: return tokens
    except OSError: pass
    return 0


def limit(cfg, state):
    at = cfg["handoff_at_tokens"]
    if state.get("window"): at = min(at, state["window"] * cfg["handoff_at_percent"] / 100)
    return max(at, state.get("baseline", 0) + cfg["min_work_tokens"], state.get("snoozed_until", 0))


# --- the handoff file ---------------------------------------------------------------------------------------------

def request_text(state, why):
    body = "\n".join(f"## {s}\n..." for s in SECTIONS)
    return f"""{why} The person runs the session-manager plugin so that long sessions are handed to a fresh one before quality drops. The handoff comes before any further work:

1. Finish only the edit in progress. Start nothing new. Wait for or stop background tasks you started.
2. Check the real state (git status, git log, test results) instead of relying on memory of the conversation.
3. Write the handoff to exactly this path with the Write tool: {state['file']}

The next session sees none of this conversation, so the file must stand alone. Keep it under {MAX_HANDOFF_CHARS} characters, in this shape:

# <name for the next session: verb first, three to six words, specific to the work>
Work remaining: <yes or no>
{body}

- Decisions: each with its reason, including what was tried and ruled out.
- State of the files: folder, branch, last commit, uncommitted changes, pull requests.
- Next action: the first command or edit, not "continue the work". If it needs an answer or approval from the person, say so.
- Say how each finished item was verified. Copy the person's standing instructions word for word. Leave out passwords, keys and tokens.

Once the file is complete the plugin takes over: it starts the next session or prepares the text to paste."""


def parse(path):
    """(handoff, problems). handoff is None when the file does not exist."""
    try:
        with open(path, encoding="utf-8") as f: text = f.read().strip()
    except (OSError, UnicodeDecodeError): return None, []
    problems = []
    title = re.match(r"#\s+(.+)", text)
    name = re.sub(r"\s+", " ", re.sub(r"[^\w\s.,:()&+/'-]", "", title.group(1))).strip(" -")[:60] if title else ""
    if not name: problems.append("the first line must be '# <name for the next session>'")
    remaining = re.search(r"^Work remaining:\s*(yes|no)\b", text, re.M | re.I)
    if not remaining: problems.append("missing the line 'Work remaining: yes' or 'Work remaining: no'")
    for section in SECTIONS:
        m = re.search(rf"^##\s+{re.escape(section)}\s*\n(.*?)(?=^##\s|\Z)", text, re.S | re.M | re.I)
        if not m: problems.append(f"missing the section '## {section}'")
        elif m.group(1).strip() in ("", "..."): problems.append(f"the section '## {section}' is empty")
    if len(text) > MAX_HANDOFF_CHARS: problems.append(f"it is {len(text)} characters; the most is {MAX_HANDOFF_CHARS}")
    return {"name": name, "text": text, "remaining": bool(remaining and remaining.group(1).lower() == "yes")}, problems


def opening_prompt(handoff, part):
    return f"""[session-manager part {part}] This continues earlier work in a fresh session. The handoff below was written by the previous session.

Check its "State of the files" against the real files first; where they differ, the files are right. Then carry on from "Next action". Permissions given in the previous session do not carry over: ask again before anything that cannot be undone or that leaves this machine. If the next action needs the person, ask and wait.

{handoff['text']}"""


# --- the next session ---------------------------------------------------------------------------------------------

def start_session(handoff, prompt, cwd):
    """Start the next session in the background. Returns (short id or "", error or None)."""
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_ENTRYPOINT")}
    # A background session normally moves to its own worktree and would miss uncommitted work. The old session is closed
    # by now, so the new one can take over the same folder.
    cmd = [os.environ.get("SESSION_MANAGER_CLAUDE", "claude"), "--bg", "--name", handoff["name"],
           "--settings", json.dumps({"worktree": {"bgIsolation": "none"}}), prompt]
    try: r = subprocess.run(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired: return "", "starting it took over a minute; look in `claude agents` before starting another"
    except OSError as e: return "", str(e)
    out = re.sub(r"\x1b\[[0-9;]*m", "", r.stdout + "\n" + r.stderr).strip()
    if r.returncode != 0: return "", out[-300:] or f"claude exited {r.returncode}"
    m = re.search(r"claude attach (\S+)", out) or re.search(r"\b([0-9a-f]{8})\b", out)
    return (m.group(1) if m else ""), None


def finish(event, state, cfg, handoff):
    """Close this session. Returns the message for the person."""
    sid = event["session_id"]; cwd = event.get("cwd") or os.getcwd(); part = state.get("part", 1) + 1
    state["phase"] = "closed"
    if not handoff["remaining"]:
        state["pointer"] = f"The work in this session is finished. Its record is {state['file']}. Start a new session for the next task."
        save(sid, state); return state["pointer"]
    prompt = opening_prompt(handoff, part)
    prompt_file = re.sub(r"\.md$", ".prompt.md", state["file"])
    with open(prompt_file, "w", encoding="utf-8") as f: f.write(prompt)
    name = handoff["name"]
    by_hand = f"cd {shlex.quote(cwd)} && claude --name {shlex.quote(name)} \"$(cat {shlex.quote(prompt_file)})\""
    manual = f'Start a new session named "{name}". In a terminal:\n\n  {by_hand}\n\nAnywhere else, paste the text of {prompt_file} as its first message.'
    state["pointer"] = manual
    save(sid, state)   # closed before anything is started, so a crash cannot start two
    if os.environ.get("CLAUDE_CODE_REMOTE") == "true": why = "a cloud session cannot start another one from a hook"
    elif not cfg["auto_start"]: why = "auto_start is off"
    elif part > cfg["max_auto_chain"]: why = f"{part - 1} sessions have run one after another, so a person starts the next"
    else:
        job, error = start_session(handoff, prompt, cwd)
        if error is None:
            where = f"claude attach {job}" if job else "claude agents"
            state["pointer"] = f'The work moved to a new session, "{name}", which is already running. Open it with:\n\n  {where}'
            state["other_running"] = f"First stop the new session (claude stop {job or '<id>'}), because both work in the same folder. "
            save(sid, state); return state["pointer"]
        why = f"the new session did not start ({error})"
    state["why_manual"] = why; save(sid, state)
    return f"{manual}\n\n(Not started for you: {why}.)"


# --- events -------------------------------------------------------------------------------------------------------

def context(event_name, text): return {"hookSpecificOutput": {"hookEventName": event_name, "additionalContext": text}}


def ask(sid, state, why):
    """Move to the requested phase and return the instructions for Claude."""
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    if state.get("phase") != "requested":
        stamp = datetime.datetime.now().strftime("%Y-%m-%d-%H%M%S")
        state.update(phase="requested", file=os.path.join(HOME, f"{stamp}-{re.sub(r'[^a-zA-Z0-9]', '', sid)[:8]}.md"), requested_at=state["tokens"], nudges=0)
    save(sid, state)
    return request_text(state, why)


def on_prompt(event, state, cfg):
    sid = event["session_id"]; prompt = event.get("prompt") or ""
    m = PART_RE.match(prompt.lstrip())
    if m and "part" not in state: state["part"] = int(m.group(1)); save(sid, state)
    if CONTINUE_RE.match(prompt) and state["phase"] != "working":
        state.update(phase="working", other_running="", snoozed_until=state["tokens"] + cfg["snooze_tokens"]); save(sid, state)
        return context("UserPromptSubmit", "The person chose to carry on in this session. The session handoff is off for now.")
    if HANDOFF_RE.match(prompt):
        state["phase"] = "working"   # a fresh file, even when this session was handed off before
        return context("UserPromptSubmit", ask(sid, state, "The person asked for a session handoff now."))
    if state["phase"] == "closed":
        return {"decision": "block", "reason": f"This session was handed off to keep quality up.\n\n{state['pointer']}\n\nTo carry on here instead: {state.get('other_running', '')}Start your message with: continue here"}
    if state["phase"] == "requested":
        return context("UserPromptSubmit", ask(sid, state, "The session handoff is still due; include this new message, word for word, under Next action."))
    return None


def on_tool(event, state, cfg):
    if state["phase"] != "requested": return None
    tool = event.get("tool_name"); args = event.get("tool_input") or {}
    if tool in ("Write", "Edit") and os.path.abspath(args.get("file_path") or "") == os.path.abspath(state["file"]):
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow", "permissionDecisionReason": "the session handoff file"}}
    if state["tokens"] < state["requested_at"] + cfg["grace_tokens"]: return None
    if tool == "Bash" and re.match(r"\s*git\s", args.get("command") or ""): return None
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": f"This session is past its context limit and its handoff is overdue. Only git and the handoff file are open now. Write the handoff to {state['file']}."}}


def on_boundary(event, state, cfg):
    """PostToolBatch (between steps) and Stop (end of a turn): the two places where a session can be interrupted."""
    sid = event["session_id"]; name = event["hook_event_name"]; stopping = name == "Stop"
    if state["phase"] == "closed": return None
    if state["phase"] == "working":
        if state["tokens"] < limit(cfg, state): return None
        # Paused for background work, not finished: ask when that work reports back.
        if stopping and event.get("background_tasks"): return None
        return context(name, ask(sid, state, f"This session now holds about {round(state['tokens'] / 1000)}k tokens of context, past its limit."))
    handoff, problems = parse(state["file"])
    if handoff and not problems:
        message = finish(event, state, cfg, handoff)
        if os.environ.get("CLAUDE_CODE_REMOTE") == "true" and handoff["remaining"]:
            # The person cannot reach files on a cloud machine, so Claude's last reply carries the text itself.
            return context(name, f"The handoff is complete and this session is closed. End with one last reply to the person: say that the session got long, ask them to start a new one named \"{handoff['name']}\", and give them the full text of {re.sub(r'[.]md$', '.prompt.md', state['file'])} in one code block (use a longer fence than any inside it) to paste as its first message. Do no other work.")
        return {"continue": False, "stopReason": "Session handed off to keep quality up.\n\n" + message}
    if handoff:
        digest = "; ".join(problems)
        if not stopping and state.get("told") == digest: return None
        state["told"] = digest; save(sid, state)
        if not stopping: return context(name, f"The handoff file is not complete yet: {digest}. Fix {state['file']}.")
    if not stopping or event.get("background_tasks"): return None
    if state["nudges"] >= 2:
        return {"systemMessage": "This session is past its context limit, but the handoff was not written. Type 'handoff now' to try again, or 'continue here' to carry on."}
    state["nudges"] += 1; save(sid, state)
    missing = f"The handoff file is not complete: {'; '.join(problems)}." if handoff else "The handoff file has not been written."
    return context(name, request_text(state, missing))


def main():
    mode = os.environ.get("SESSION_MANAGER", "").lower()
    if mode == "off" or (mode != "on" and os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk")): return 0
    try: event = json.load(sys.stdin)
    except ValueError: return 0
    sid = event.get("session_id")
    if not sid or event.get("agent_id"): return 0   # subagents have their own context; the main session decides
    cfg = settings(); state = load(state_path(sid), {}); state.setdefault("phase", "working")
    transcript = event.get("transcript_path") or ""
    state["tokens"] = context_tokens(transcript)
    window = (event.get("context_window") or {}).get("context_window_size") or state.get("window")   # not every event carries it
    baseline = state.get("baseline") or first_tokens(transcript)
    if (window, baseline) != (state.get("window"), state.get("baseline", 0)):
        state.update(window=window, baseline=baseline); save(sid, state)
    handler = {"UserPromptSubmit": on_prompt, "PreToolUse": on_tool, "PostToolBatch": on_boundary, "Stop": on_boundary}.get(event.get("hook_event_name"))
    out = handler(event, state, cfg) if handler else None
    if out: print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
