#!/usr/bin/env bash
# Copy the skill into Claude Code's user skill folder. Settings and hooks are left untouched.
set -euo pipefail
src="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/skill/code-mode-cli"
dest="${CLAUDE_SKILLS_DIR:-$HOME/.claude/skills}/code-mode-cli"
if [[ -e "$dest" && "${1-}" != "--force" ]]; then
  echo "exists: $dest (run with --force to replace it)" >&2
  exit 1
fi
mkdir -p "$(dirname "$dest")"
rm -rf "$dest"
cp -R "$src" "$dest"
chmod +x "$dest"/scripts/*.py
echo "installed: $dest"
echo "next: python3 -I $dest/scripts/mine.py top --days 14"
echo "optional hook: see README.md, section 'Optional: enforce the CLI with a hook'"
