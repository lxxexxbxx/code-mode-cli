#!/usr/bin/env python3
"""Claude Code PreToolUse (Bash) hook: refuse raw commands that your CLI already covers.

Rules file (default ~/.config/code-mode-cli/rules.json, override with CODE_MODE_RULES):
  [{"tool": "mycli db", "raw": "^(sqlite3|psql|mysql)\\b", "message": "use mycli db q ...", "block": true}]
- `raw` is a regex matched against each sub-command (split on && ; | and newlines, heredoc bodies
  and comments ignored) and against its shape as `mine.py top` prints it, e.g. "curl GET api/projects/P/jobs/N".
  A match that does not call `tool` is refused when block is true, and `message` is shown to the agent.
  Anchor patterns (^ or (?:^|[\\s;&|(])) so text that only mentions a command, e.g. in a sed or grep
  argument, is not refused.
- A command carrying `# raw-ok: <what the CLI lacks>` (at the end of the line) runs anyway.
  `mine.py review` collects those reasons as the next features to add.
- Rules with block false, a missing rules file or an unreadable one block nothing.
Register in ~/.claude/settings.json:
  "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command",
      "command": "python3 -I ~/.claude/skills/code-mode-cli/scripts/hook.py"}]}]
"""
import json, os, re, sys


def main():
    try:
        event = json.load(sys.stdin)
        path = os.path.expanduser(os.getenv("CODE_MODE_RULES", "~/.config/code-mode-cli/rules.json"))
        rules = json.load(open(path))
    except (OSError, ValueError):
        return 0
    cmd = (event.get("tool_input") or {}).get("command") or ""
    if event.get("tool_name") != "Bash" or not cmd or "raw-ok" in cmd:
        return 0
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from mine import matches
    except Exception:
        return 0
    for r in rules:
        if r.get("block") and matches(r, cmd):
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": r.get("message", "use " + r["tool"])
                + " | if the CLI lacks this, append `# raw-ok: <reason>` to the command and run it again"}}))
            return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
