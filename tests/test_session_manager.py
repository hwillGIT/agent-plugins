#!/usr/bin/env python3
"""Regression test for session_manager.py: feeds it hook events the way Claude Code does, with a stand-in `claude`.
Run with: python3 tests/test_session_manager.py"""
import glob, json, os, subprocess, sys, tempfile, unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugins", "session-manager", "scripts", "session_manager.py")
SECTIONS = ["Goal", "Done and verified", "Decisions", "State of the files", "Not verified or blocked", "Next action"]
HANDOFF = "# Fix the \"export\" button; $(touch pwned)\nWork remaining: yes\n" + "".join(f"## {s}\ntext for {s}\n" for s in SECTIONS)


class SessionManager(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.dir = tmp.name; self.home = os.path.join(self.dir, "handoffs"); self.transcript = os.path.join(self.dir, "t.jsonl")
        self.calls = os.path.join(self.dir, "calls"); self.claude = os.path.join(self.dir, "claude")
        self.fake_claude('echo "backgrounded · 3a653a41 · name"; echo "  claude attach 3a653a41"')
        self.env = {}; self.reply(30000)

    def fake_claude(self, body):
        with open(self.claude, "w") as f: f.write(f'#!/bin/sh\nfor a in "$@"; do printf "%s\\0" "$a"; done >> "{self.calls}"\n{body}\n')
        os.chmod(self.claude, 0o755)

    def line(self, entry):
        with open(self.transcript, "a") as f: f.write(json.dumps(entry) + "\n")

    def reply(self, tokens, **extra):
        self.line({"type": "assistant", "message": {"usage": {"input_tokens": 10, "cache_read_input_tokens": tokens - 10}}, **extra})

    def config(self, **values):
        os.makedirs(self.home, exist_ok=True)
        with open(os.path.join(self.home, "config.json"), "w") as f: json.dump(values, f)

    def send(self, name, **fields):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "SESSION_MANAGER"))}
        env.update(SESSION_MANAGER_HOME=self.home, SESSION_MANAGER_CLAUDE=self.claude, **self.env)
        event = {"session_id": "abc", "transcript_path": self.transcript, "cwd": self.dir, "hook_event_name": name, **fields}
        r = subprocess.run([sys.executable, SCRIPT], input=json.dumps(event), env=env, capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return json.loads(r.stdout) if r.stdout else None

    def tool(self, name, **args): return ((self.send("PreToolUse", tool_name=name, tool_input=args) or {}).get("hookSpecificOutput") or {}).get("permissionDecision")
    def state(self):
        with open(os.path.join(self.home, "state", "abc.json")) as f: return json.load(f)
    def started(self):
        if not os.path.exists(self.calls): return []
        with open(self.calls) as f: return f.read().split("\0")[:-1]
    def write(self, text=HANDOFF):
        with open(self.state()["file"], "w") as f: f.write(text)
    def request(self, tokens=130000):
        self.reply(tokens); out = self.send("PostToolBatch")
        self.assertIn(self.state()["file"], out["hookSpecificOutput"]["additionalContext"])

    def test_short_session_is_left_alone(self):
        self.reply(119000)
        for name in ("UserPromptSubmit", "PostToolBatch", "Stop"): self.assertIsNone(self.send(name, prompt="hi"))
        self.assertIsNone(self.tool("Bash", command="ls"))

    def test_long_session_is_interrupted_and_the_next_one_started(self):
        self.request(); self.assertIsNone(self.send("PostToolBatch"))   # asked once, not after every step
        self.write(); out = self.send("PostToolBatch")
        self.assertIs(out["continue"], False); self.assertIn("claude attach 3a653a41", out["stopReason"])
        args = self.started(); self.assertEqual(args[:3], ["--bg", "--name", "Fix the export button (touch pwned)"])
        self.assertIn("[session-manager part 2]", args[-1]); self.assertIn("text for Next action", args[-1])
        blocked = self.send("UserPromptSubmit", prompt="more work"); self.assertEqual(blocked["decision"], "block")
        self.assertIn("claude stop 3a653a41", blocked["reason"])
        self.assertIsNone(self.send("Stop")); self.assertEqual(len(self.started()), len(args))   # never started twice

    def test_end_of_turn_also_interrupts_but_waits_for_background_work(self):
        self.reply(130000)
        self.assertIsNone(self.send("Stop", background_tasks=[{"id": "x"}]))
        self.assertIn("additionalContext", self.send("Stop")["hookSpecificOutput"])
        self.write(); self.assertIs(self.send("Stop")["continue"], False)

    def test_ignored_request_is_enforced_then_given_up(self):
        self.request(); self.assertIsNone(self.tool("Edit", file_path="/x")); self.reply(156000)
        self.assertEqual(self.tool("Edit", file_path="/x"), "deny"); self.assertEqual(self.tool("Bash", command="npm test"), "deny")
        self.assertIsNone(self.tool("Bash", command="git status")); self.assertEqual(self.tool("Write", file_path=self.state()["file"]), "allow")
        for _ in range(2): self.assertIn("hookSpecificOutput", self.send("Stop"))
        self.assertIn("systemMessage", self.send("Stop"))   # no endless loop

    def test_incomplete_handoff_is_sent_back(self):
        self.request(); self.write(HANDOFF.replace("text for Decisions", "..."))
        self.assertIn("'## Decisions' is empty", self.send("PostToolBatch")["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.started(), [])

    def test_finished_work_starts_nothing(self):
        self.request(); self.write(HANDOFF.replace("remaining: yes", "remaining: no"))
        self.assertIn("finished", self.send("PostToolBatch")["stopReason"]); self.assertEqual(self.started(), [])

    def test_failed_start_gives_text_to_paste(self):
        self.fake_claude("echo 'Workspace not trusted' >&2; exit 1"); self.request(); self.write()
        out = self.send("PostToolBatch")["stopReason"]
        self.assertIn("Workspace not trusted", out); self.assertIn(".prompt.md", out)
        with open(glob.glob(self.home + "/*.prompt.md")[0]) as f: self.assertIn("text for Goal", f.read())

    def test_cloud_session_hands_the_text_to_the_person(self):
        self.env = {"CLAUDE_CODE_REMOTE": "true"}; self.request(); self.write()
        out = self.send("PostToolBatch"); self.assertIn("code block", out["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.started(), []); self.assertIsNone(self.send("Stop"))

    def test_chain_stops_for_a_person(self):
        self.send("UserPromptSubmit", prompt="[session-manager part 5] This continues"); self.request(); self.write()
        self.assertIn("a person starts the next", self.send("PostToolBatch")["stopReason"]); self.assertEqual(self.started(), [])

    def test_continue_here_and_handoff_now(self):
        self.request(); self.write(); self.send("PostToolBatch")
        self.assertNotIn("decision", self.send("UserPromptSubmit", prompt="continue here please"))
        self.reply(179000); self.assertIsNone(self.send("PostToolBatch"))
        first = self.state()["file"]; os.remove(first)
        self.assertIn("additionalContext", self.send("UserPromptSubmit", prompt="handoff now")["hookSpecificOutput"])

    def test_limits(self):
        self.assertIsNone(self.send("Stop", context_window={"context_window_size": 100000})); self.reply(75000)
        self.assertIsNotNone(self.send("PostToolBatch"))   # 60% of a 100k window, and 40k beyond the start

    def test_heavy_start_still_gets_room_to_work(self):
        os.remove(self.transcript); self.reply(125000); self.assertIsNone(self.send("Stop"))
        self.reply(166000); self.assertIsNotNone(self.send("Stop"))

    def test_measurement_ignores_subagents_and_compacted_history(self):
        self.reply(30000); self.reply(500000, isSidechain=True); self.line({"type": "user", "text": "x" * 600000})
        self.assertIsNone(self.send("PostToolBatch"))
        self.reply(130000); self.line({"type": "system", "subtype": "compact_boundary"}); self.assertIsNone(self.send("PostToolBatch"))
        self.assertIsNone(self.send("PostToolBatch", agent_id="sub"))
        self.reply(130000); self.line({"type": "user", "text": "x" * 600000}); self.assertIsNotNone(self.send("PostToolBatch"))

    def test_off_headless_and_bad_config(self):
        self.reply(130000)
        for env in ({"SESSION_MANAGER": "off"}, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}): self.env = env; self.assertIsNone(self.send("Stop"))
        self.env = {}; self.config(handoff_at_tokens="lots", auto_start=0); self.assertIsNotNone(self.send("Stop"))


if __name__ == "__main__": unittest.main()
