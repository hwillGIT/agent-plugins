# agent-plugins

Claude Code plugins by Hubert Williams, installed from this repository as a marketplace. Two plugins: **factory** and **session-manager**.

## factory

An autonomous ticket pipeline. You say what to build; the intake writes the feature and its tickets; workers build them on their own branches; when a worker meets a question, a panel of agents argues it out against the ledger of past decisions, the repository's own patterns and named standards, and writes the verdict down; a deterministic gate, a checker and reviewers accept by a rule tied to risk; a merger lands each ticket; and you get a summary sorted by what is most likely to need rework. Anything you disagree with becomes a rework ticket whose decision outranks the panel's from then on. The one front door is `/factory`.

```
/factory setup                      first use in a repository: tickets/, CONFIG.md, checks.sh
/factory build dark mode toggle     a feature, end to end; you hear back when the summary is ready
/factory status                     the board
/factory review F-001               the summary: decisions without precedent first, then dissent, then what to look at
/factory rework F-001 D-014 is wrong: exports stay CSV
/factory accept F-001
/factory map our release process    redesign a process before adding agents to it
/factory stats                      throughput, first-pass rate, cost per merged ticket, the share of panel decisions you overrode
/factory score                      run the judges on the sampled finished tickets
/factory improve                    one proposed change to the factory, with the counts behind it
/factory bench opus sonnet          replay finished tickets under each model; quality against cost
/factory setup --github             issue-label intake, @factory comments, CI-failure triage, a weekly audit
```

What never happens without a person: a push to `main`, a deploy, a migration, deleting data, money, posting outside the repository, changing permissions. A hook enforces it in any repository that has `tickets/CONFIG.md`.

## session-manager

Long sessions lose quality as their context fills. This plugin measures every session and, past a limit, interrupts it:

1. Claude is told to stop at a safe point and write a handoff file: goal, what is done and how it was checked, decisions, state of the files, and the exact next action. If it keeps working anyway, its work tools are refused until the handoff exists.
2. The next session starts by itself in the background, in the same folder, under a name taken from the work. You get the `claude attach` line that opens it.
3. The old session refuses new prompts and points to the new one. Start a message with `continue here` to carry on in it anyway.

Where a session cannot be started from a hook (Claude Code on the web, or a failed start), you get the name and the full text to paste into a new session. To hand over early, type `/session-manager:handoff` or `handoff now`.

Installed at user scope it covers every Claude Code session on that machine. Headless runs (`claude -p`, the Agent SDK) and subagents are left alone. After five sessions in a row start one another, a person starts the next. Turn it off for one launch with `SESSION_MANAGER=off claude`.

The limit is a judgement call, not a measured cliff. Change it in `~/.claude-handoffs/config.json`; these are the defaults:

```json
{ "handoff_at_tokens": 120000, "handoff_at_percent": 60, "min_work_tokens": 40000, "grace_tokens": 25000, "snooze_tokens": 50000, "auto_start": true, "max_auto_chain": 5 }
```

The handoff comes at whichever of the first two is reached first, but never before the session has used `min_work_tokens` beyond what it started with. Handoff files stay in `~/.claude-handoffs/` until you delete them. Needs `python3`, and Claude Code 2.1.345 or later for the percentage limit.

## Install

On any Mac or Linux machine with Claude Code, one line:

```
curl -fsSL https://raw.githubusercontent.com/hwillGIT/agent-plugins/main/install.sh | bash
```

Or by hand, on any machine including Windows:

```
claude plugin marketplace add hwillGIT/agent-plugins
claude plugin install factory@hwillgit
claude plugin install session-manager@hwillgit
```

Or inside Claude Code: `/plugin marketplace add hwillGIT/agent-plugins`, then `/plugin install factory@hwillgit`. Updates arrive with `claude plugin update factory@hwillgit`.

For Codex CLI, Gemini CLI and other tools that read `~/.agents/skills`:

```
git clone https://github.com/hwillGIT/agent-plugins ~/.agents/agent-plugins
ln -s ~/.agents/agent-plugins/plugins/factory/skills/* ~/.agents/skills/
```

For claude.ai (web, desktop, mobile): upload the four zips in `plugins/factory/claude-ai-uploads/` under Customize › Skills. They are account-wide.

See `PROMPTS.md` for ready-to-paste prompts in each place.

## Layout

```
.claude-plugin/marketplace.json      the catalog
plugins/factory/
  .claude-plugin/plugin.json
  skills/factory/SKILL.md            the front door
  skills/ticket-writing/SKILL.md     the two-file ticket contract, lenses, standards rows
  skills/ticket-router/SKILL.md      the pipeline: four authorities, the panel, acceptance, the feature loop
  skills/ticket-router/scripts/tickets.py   the only writer of ticket state (standard library)
  skills/ticket-router/templates/    CONFIG.md, DECISIONS.md, feature.md, review.md, rd.md, eval.md, checks.sh, …
  skills/outcome-map/SKILL.md        process redesign before agents
  agents/                            router, intake, worker, panelist, arbiter, watchdog, checker, reviewer, merger, summarizer, reproducer, lens, scorer, improver
  skills/ticket-router/templates/scorers/   the three judges; templates/github/ the automations and the pull request check
  hooks/hooks.json + scripts/guard.py   the never-automated list and the MCP allowlist, enforced
plugins/session-manager/
  hooks/hooks.json + scripts/session_manager.py   measures, interrupts, starts the next session (standard library)
  skills/handoff/SKILL.md            the same handoff, asked for by hand
tests/test_session_manager.py        its regression test
tests/test_tickets.sh                the factory's own regression test (CI runs it)
```

## Changing it

Edit on a branch, open a pull request, merge. Every machine picks the change up on its next `claude plugin update`. The ticket factory can run its own changes: `/factory build …` in this repository.
