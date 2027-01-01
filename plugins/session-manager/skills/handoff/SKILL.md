---
name: handoff
description: Hand this session over to a fresh one now. Use when the person types /handoff, says "handoff now", or asks for a new session, a handoff file or text to paste because this one got long.
---

# Handoff

The session-manager hook normally does this on its own once a session passes its context limit. This skill starts it early.

If a message from the hook names a path for the handoff file, follow that message; the hook starts the next session or prepares the text to paste.

If there is no such message, the hook is not installed here (for example, the skill was uploaded to claude.ai alone). Then do it by hand:

1. Finish only the edit in progress, then check the real state: git status, git log, test results.
2. Write the handoff with these parts: a name for the next session (verb first, three to six words), `Work remaining: yes` or `no`, then `## Goal`, `## Done and verified`, `## Decisions`, `## State of the files`, `## Not verified or blocked`, `## Next action`. The next session sees none of this conversation. The next action is a command or an edit, not "continue the work". Leave out passwords, keys and tokens.
3. Give the person the name and the whole handoff in one code block, and ask them to paste it as the first message of a new session. If you have a tool that starts a session for them, use it with that name instead, and link to it.
4. Stop working in this session.
