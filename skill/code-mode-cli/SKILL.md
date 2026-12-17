---
name: code-mode-cli
description: Find the shell commands an agent keeps rewriting (API calls with curl, ssh + docker reads, secret-manager + DB queries) in Claude Code and Codex session logs, wrap them in a small purpose-built CLI that prints one line per result, make agents use it, and keep adapting the CLI as usage changes. Use for "code mode", "save tokens", "stop rewriting the same commands", "add a command to our CLI", "which commands do we repeat", "is the CLI being used", "update the CLI".
---

# code-mode-cli: repeated commands → a CLI that adapts

Cloudflare's Code Mode turns tools into code the model calls, so intermediate data stays out of
the context. In a Claude Code / Codex shell the same idea is: ship the commands people and agents
keep writing as one CLI (one file, stdlib only), have it print only the fields that matter, and
refine it from what the logs show. A real rollout and its numbers are in `references/case-study.md`.

Scripts: `S=~/.claude/skills/code-mode-cli/scripts` (stdlib Python, read-only, nothing sent anywhere).
Below, `mycli` stands for your CLI's name.

## 1. Find what to wrap
```bash
python3 -I $S/mine.py top --days 14 --top 30   # shapes by count x median length (chars rewritten)
python3 -I $S/mine.py seq --days 14 --top 20   # shapes run back to back: merge into one command
```
- Reads Claude (`~/.claude/projects`) and Codex (`~/.codex/sessions`, including shell inside its exec tool).
- Keep shapes seen in 2+ sessions whose arguments vary but whose form does not, especially
  "call, then parse" pairs such as `curl … → python3 -c`.
- Leave out: plain git (already short), one-off analysis, state-changing operations (restarts, DB writes).

## 2. Pin the inventory
- Hosts, accounts, API roots and secret paths the agent keeps asking about: verify them by actually
  connecting, then keep them in a config file (e.g. `~/.config/mycli/servers.json`) and `~/.ssh/config`
  aliases. Not in code, not in prompts.
- Tokens come from the environment or a secret manager; never print them.

## 3. Design rules (start from `templates/cli_skeleton.py`)
- One file, `mycli <area> <verb>` (e.g. `mycli api mrs -p web`, `mycli db q "SELECT ..."`, `mycli logs errors --day 2026-12-16`).
- Output: one record per line, fields joined by ` | `, 80 chars per field, `-n` limit with a
  `# more` line when cut, `--json` option. Errors: `ERROR <code> <message>` on stderr, non-zero exit.
- Safety lives in the code (instead of Code Mode's sandbox):
  - read helpers pass only allow-listed methods/routes; remote arguments are regex-checked and `shlex.quote`d;
  - SQL: one statement, SELECT-like only, read-only session, execution time limit;
  - writes preview by default and run only with `--apply`; allow-listed routes and fields;
    team rules (templates, title length, banned phrases, merge conditions) checked in code.
- `--help` lists every command with one example. Agents read it instead of guessing.

## 4. Build
- Hand implementation to a coding agent with everything from steps 1-3 in the brief (candidate table,
  config format, output rules) so it does not re-investigate. Have it edit a copy; install it yourself.

## 5. Verify with real data, no writes
- Run every new command once against real data; check exit code and row count.
- Try the guards: injection (`x;id`), writes outside the allow-list, missing template sections,
  banned phrases. Never pass `--apply` while testing.

## 6. Roll out
- Install where the agent's shell finds it. Agents run commands in a login shell (Codex: `bash -lc`),
  which resets an exported PATH, so put the CLI in `~/.local/bin` (or another login-PATH directory) and
  check with `bash -lc 'command -v mycli'` as the user the agents run as. If agents cannot find the CLI,
  every session spends calls searching for it and the CLI costs more tokens than it saves.
- Read paths (repo, `.env`, test directories) from the current directory or the git root, not from the
  copy the CLI was built in; agents work in other checkouts.
- One line in `~/.claude/CLAUDE.md`: which raw commands the CLI replaces, plus `mycli --help`.
- Codex reads `AGENTS.md`, not `CLAUDE.md`. Add the same line there, or Codex keeps using raw commands.
- Running sessions only know the instructions they started with.
- Optional enforcement: copy `templates/rules.example.json` to `~/.config/code-mode-cli/rules.json`,
  edit it, and register `scripts/hook.py` as a PreToolUse (Bash) hook. Raw commands are refused; the
  agent can append `# raw-ok: <what the CLI lacks>` to run one anyway. Ask the user before
  changing their settings.

## 7. Adapt (repeat weekly, or when the user says commands changed)
```bash
python3 -I $S/mine.py review --tool mycli --days 7     # what to change next
python3 -I $S/metrics.py --tool mycli report --base <before-range> --after <after-range>
```
`review` prints six sections. Each one maps to a change:

| Section | Signal | Change to make |
| --- | --- | --- |
| 1. raw-ok reasons | features the CLI lacks | add the command or option |
| 2. failing CLI calls | `ERROR …` = a server, API or path changed; `error: …` = agents call it differently than designed | fix the config or endpoint; accept the form agents use (alias, positional arg) and improve `--help` |
| 3. rising raw shapes | new repeated work; `find -name mycli` or `/full/path/mycli` means agents cannot find the CLI | wrap it (back to step 1 for that shape); fix the install (step 6) |
| 4. subcommand usage | rarely used commands | merge or drop them to keep `--help` short |
| 5. discovery cost | `--help` calls per session | each one is a model turn that resends the whole context; list the commands (one line each) in CLAUDE.md/AGENTS.md instead of "run --help first" |
| 6. rule adoption | raw calls still written | sharpen the CLAUDE.md/AGENTS.md line or the hook message |

- Change the CLI in small steps: keep old names working as aliases, re-run step 5, then update the
  CLAUDE.md/AGENTS.md line and the hook rules together.
- Measure one change at a time. Other config changes on the same day (new skills, rule files) move
  input-token numbers too.

## Report
- Name every file changed (CLI, config, CLAUDE.md/AGENTS.md line, hook) in one line each.
- Quote metrics with their period and the command that produced them.
