# Case study: one team's CLI (anonymized)

A small team runs a few self-hosted servers, a self-hosted GitLab, a wiki, a secret manager and
MySQL. Agents (Claude Code and Codex) kept writing the same long commands in every session.
Names below are generic; the numbers come from the team's own session logs.

## Timeline (4 days)
| Step | What happened | Size |
| --- | --- | --- |
| Instructions | "Batch calls into one script, print only the lines you need" added to CLAUDE.md | - |
| Design | Code Mode mapped to the shell: tools → own functions, sandbox → guards in the script, results only → one line per record. MCP-only services got an API token so the CLI could call them | - |
| v1 | Read-only GitLab and wiki commands; one allow-listed `http()` | 464 lines |
| Inventory | Every server reached over SSH once; aliases and a server list file written | 9 servers |
| Log mining | 14 days, 162 Claude + 79 Codex sessions, 21,079 commands | table below |
| v2-v3 | servers, containers, logs, disk temperature, health, secrets (names only), read-only SQL, scheduler | 866 lines |
| v4 | GitLab writes: preview by default, `--apply` to run; template sections, title length, banned phrases and merge conditions checked in code | 1,166 lines |
| Measure | Daily snapshots of before/after metrics | - |

## What the logs showed (14 days)
| Raw pattern | Count | CLI command |
| --- | --- | --- |
| secret-manager run … mysql | 331 | `db q` |
| ssh + docker exec scheduler list/history/logs | 296 | `sched` |
| GitLab merge requests, issues, jobs, pipelines via curl | ~600 | `gl` |
| ssh + docker ps/logs/exec | ~400 | `ps`, `logs` |
| secret export by path | ~200 | `secret` |
| systemctl is-active … | ~60 | `health` |

## Results
Command length (what the model writes each time, 14-day median vs CLI):
| Kind | Count | Before | CLI | Change |
| --- | --- | --- | --- | --- |
| GitLab curl | 4,316 | 621 chars | ~35 | -94% |
| secret manager + MySQL | 295 | 1,369 chars | ~80 | -94% |
| ssh docker ps/logs | 749 | 521 chars | ~30 | -94% |

Before (13 days) vs after (first 2 days), from `metrics.py report`:
| Metric | Claude | Codex |
| --- | --- | --- |
| CLI share of shell calls | 0 → 69% | 0 → 0% |
| result chars per tool call | -48% | -4% |
| output tokens per call | -24% | +2% |
| fresh input tokens per call | +21% (new skills and rule files were installed the same day) | -4% |

## Lessons
- The biggest gain is printing less: results per tool call halved.
- Codex reads AGENTS.md. Updating only CLAUDE.md left Codex at 0%.
- Instructions alone leave raw calls behind (two days in, 19% of GitLab calls were still raw curl:
  223 of 1,158); the hook plus `mine.py adopt` closes that gap.
- Agents call the CLI the way they guess it works. `mine.py review` showed 15-35% argument errors
  on some write commands and invented names such as `issue-list`: add aliases, accept those forms
  and keep `--help` examples current.
- Change one thing at a time while measuring.
