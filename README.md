# code-mode-cli

[한국어](README.ko.md)

**In one team's rollout: result size per tool call −48%, output tokens per call −24%, commands the model writes −94%, within two days.**

```bash
git clone https://github.com/lxxexxbxx/code-mode-cli.git && ./code-mode-cli/install.sh
```

Before: what an agent writes in every session (276 characters here; the median in the case study was 621, and unfiltered calls return the whole JSON)

```bash
curl -s -H "PRIVATE-TOKEN: $TOKEN" "$GITLAB/api/v4/projects/11/merge_requests/774" \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); p=d.get("head_pipeline") or {}; print(d["iid"], d["state"], p.get("status"), d["source_branch"], "->", d["target_branch"], d["title"])'
```

After: one command of a CLI built from your own history (~35 characters, one line back)

```text
$ mycli gl mr web 774
!774 opened pipeline=success work/fix/123 -> develop "fix: keep empty rows (#123)"
```

A Claude Code skill that turns the shell commands your agents keep rewriting into a small CLI,
makes the agents use it, and keeps the CLI in step with how it is actually used.

Cloudflare's [Code Mode](https://blog.cloudflare.com/code-mode/) and Anthropic's
[code execution with MCP](https://www.anthropic.com/engineering/code-execution-with-mcp) save tokens by
letting the model call tools from code and keeping intermediate results out of the context.
In a Claude Code or Codex shell, much of the same gain comes from something simpler: the long
`curl | python -c`, `ssh … docker …` and `secret-manager run … mysql` commands written again in every
session become one-line commands of a CLI that prints only the fields that matter.

Nothing here is tied to one tool. The candidates come from your own history, so the CLI ends up
covering whatever you repeat: REST APIs, database queries, log files, `kubectl`, cloud CLIs, scripts.

In one team's rollout ([case study](skill/code-mode-cli/references/case-study.md)) result characters per
tool call fell 48% and output tokens per call 24% within two days, and the commands the model wrote
got about 94% shorter.

## What is inside

| Path | Purpose |
| --- | --- |
| `skill/code-mode-cli/SKILL.md` | The procedure: find → pin inventory → design → build → verify → roll out → adapt |
| `scripts/mine.py` | Mines Claude Code and Codex logs. `top`: repeated command shapes ranked by characters rewritten. `seq`: commands run back to back. `adopt`: CLI share per rule. `review`: what to change next (missing features, failing calls, rising raw commands, unused subcommands) |
| `scripts/metrics.py` | Before/after metrics per day: output tokens per call, result size, CLI share |
| `scripts/hook.py` | Optional PreToolUse hook that refuses raw commands the CLI covers; `# raw-ok: <reason>` lets one through and records why |
| `templates/cli_skeleton.py` | A one-file, stdlib-only CLI skeleton: one line per record, allow-listed reads, preview-then-`--apply` writes, validated remote arguments |
| `templates/rules.example.json` | Example rules for the hook and `adopt` |

Everything is Python 3 standard library, reads local files only and sends nothing anywhere.

## Install

```bash
git clone https://github.com/lxxexxbxx/code-mode-cli.git
cd code-mode-cli
./install.sh            # copies the skill to ~/.claude/skills/code-mode-cli
```

Then ask Claude Code something like "find the commands we keep rewriting" or
"review how our CLI is used this week". To try the scripts directly:

```bash
S=~/.claude/skills/code-mode-cli/scripts
python3 -I $S/mine.py top --days 14
python3 -I $S/mine.py review --tool mycli --days 7
```

### Optional: enforce the CLI with a hook

```bash
mkdir -p ~/.config/code-mode-cli
cp skill/code-mode-cli/templates/rules.example.json ~/.config/code-mode-cli/rules.json   # then edit
```

Add to `~/.claude/settings.json`:

```json
"hooks": {
  "PreToolUse": [
    {"matcher": "Bash", "hooks": [{"type": "command",
      "command": "python3 -I ~/.claude/skills/code-mode-cli/scripts/hook.py", "timeout": 10}]}
  ]
}
```

Without a rules file, or with a broken one, the hook blocks nothing.

## Keeping the CLI current

Commands drift: servers move, APIs change, people start new kinds of work, and agents call the CLI
in ways it was not designed for. Run `mine.py review --tool mycli --days 7` weekly. It reports:

1. **raw-ok reasons**: features the CLI lacks
2. **failing CLI calls**: `ERROR …` points at a changed server or API; argparse `error: …` means agents
   call the CLI differently than designed, so accept their form or add an alias
3. **rising raw shapes**: new repeated work to wrap
4. **subcommand usage**: rarely used commands to merge or drop
5. **rule adoption**: where raw commands are still written

## Notes

- Codex reads `AGENTS.md`, not `CLAUDE.md`. Tell both about your CLI.
- Logs are read from `~/.claude/projects` and `~/.codex/sessions`. Shapes understand `ssh` (the remote
  command), `curl` (method and API path, including `$VAR/` URLs), `bash -c`, heredoc bodies and Codex's
  exec tool.
- Related tools: [claude-habits](https://github.com/iasonS/claude-habits) (command ranking, allowlist and
  an adoption hook for Claude Code), [RTK](https://github.com/rtk-ai/rtk) (filters command output).

## License

MIT
