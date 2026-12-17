#!/usr/bin/env python3
"""Before/after token-efficiency metrics for a purpose-built CLI (Claude Code + Codex logs, per local day).

Usage:
  metrics.py --tool mycli snapshot [--days 2]   save daily metrics of the last N days to ~/.local/share/<tool>/metrics/DAY.json
  metrics.py --tool mycli report --base 2026-12-01:2026-12-13 [--after 2026-12-15:2026-12-21]
  --raw REGEX (optional): the raw commands the CLI replaces

Read-only; nothing is sent anywhere. Metrics are computed from the logs when no snapshot exists.
                                      print a before/after comparison of period averages
"""
import argparse, glob, json, os, re, sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

TZ = datetime.now().astimezone().tzinfo  # local timezone
HOME = os.path.expanduser("~")
OUT = None
RAW_RE = None
CLI_RE = None


def kst_day(ts):
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(TZ).date().isoformat()
    except Exception:
        return None


def new():
    return defaultdict(int)


def scan(days):
    """days: set of 'YYYY-MM-DD'. Returns {day: {source: metrics}}."""
    first = min(days)
    cut = datetime.fromisoformat(first).replace(tzinfo=TZ).timestamp() - 86400
    res = defaultdict(lambda: {"claude": new(), "codex": new()})
    # Claude Code
    for f in glob.glob(f"{HOME}/.claude/projects/**/*.jsonl", recursive=True):
        if os.path.getmtime(f) < cut:
            continue
        seen = set()
        for line in open(f, errors="ignore"):
            if '"timestamp"' not in line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            day = kst_day(d.get("timestamp", ""))
            if day not in days:
                continue
            m = res[day]["claude"]
            msg = d.get("message") or {}
            u = msg.get("usage")
            if u and msg.get("id") not in seen:
                seen.add(msg.get("id"))
                m["api_calls"] += 1
                m["out_tokens"] += u.get("output_tokens", 0)
                m["in_fresh"] += u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
                m["in_cache_read"] += u.get("cache_read_input_tokens", 0)
            for c in msg.get("content") or [] if isinstance(msg.get("content"), list) else []:
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "tool_use":
                    m["tool_calls"] += 1
                    if c.get("name") == "Bash":
                        cmd = (c.get("input") or {}).get("command", "")
                        m["bash"] += 1
                        m["bash_chars"] += len(cmd)
                        m["cli"] += len(CLI_RE.findall(cmd))
                        m["raw"] += len(RAW_RE.findall(cmd)) if RAW_RE else 0
                elif c.get("type") == "tool_result":
                    v = c.get("content")
                    m["result_chars"] += len(v) if isinstance(v, str) else len(json.dumps(v, ensure_ascii=False))
    # Codex
    for f in glob.glob(f"{HOME}/.codex/sessions/**/*.jsonl", recursive=True):
        if os.path.getmtime(f) < cut:
            continue
        for line in open(f, errors="ignore"):
            try:
                d = json.loads(line)
            except Exception:
                continue
            day = kst_day(d.get("timestamp", ""))
            if day not in days:
                continue
            m = res[day]["codex"]
            p = d.get("payload") or {}
            t = p.get("type")
            if t == "token_count" and p.get("info"):
                u = p["info"].get("last_token_usage") or {}
                m["api_calls"] += 1
                m["out_tokens"] += u.get("output_tokens", 0)
                m["in_fresh"] += u.get("input_tokens", 0) - u.get("cached_input_tokens", 0)
                m["in_cache_read"] += u.get("cached_input_tokens", 0)
            elif t in ("function_call", "custom_tool_call"):
                arg = p.get("arguments") or p.get("input") or ""
                arg = arg if isinstance(arg, str) else json.dumps(arg)
                m["tool_calls"] += 1
                m["bash"] += 1
                m["bash_chars"] += len(arg)
                m["cli"] += len(CLI_RE.findall(arg))
                m["raw"] += len(RAW_RE.findall(arg)) if RAW_RE else 0
            elif t in ("function_call_output", "custom_tool_call_output"):
                o = p.get("output") or ""
                m["result_chars"] += len(o) if isinstance(o, str) else len(json.dumps(o))
    return res


def day_range(spec):
    a, b = spec.split(":")
    d, end = datetime.fromisoformat(a).date(), datetime.fromisoformat(b).date()
    out = []
    while d <= end:
        out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def load(days):
    have, missing = {}, []
    for d in days:
        p = os.path.join(OUT, d + ".json")
        if os.path.exists(p):
            have[d] = json.load(open(p))
        else:
            missing.append(d)
    if missing:
        have.update({k: v for k, v in scan(set(missing)).items()})
    return have


def summarize(data):
    tot = {"claude": new(), "codex": new()}
    for d in data.values():
        for src in tot:
            for k, v in d.get(src, {}).items():
                tot[src][k] += v
    return tot


def ratios(m):
    tc = m["tool_calls"] or 1
    calls = m["api_calls"] or 1
    return {
        "API calls": m["api_calls"],
        "tool calls": m["tool_calls"],
        "output tokens / call": round(m["out_tokens"] / calls),
        "fresh input tokens / call": round(m["in_fresh"] / calls),
        "result chars / tool call": round(m["result_chars"] / tc),
        "avg shell command chars": round(m["bash_chars"] / (m["bash"] or 1)),
        "CLI share (%)": round(100 * m["cli"] / (m["bash"] or 1), 1),
        **({"raw command share (%)": round(100 * m["raw"] / (m["bash"] or 1), 1)} if RAW_RE else {}),
    }


def main():
    global OUT, CLI_RE, RAW_RE
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tool", required=True, help="name of the CLI, e.g. mycli")
    ap.add_argument("--raw", default="", help="optional regex of the raw commands the CLI replaces")
    ap.add_argument("--out", default="", help="snapshot folder (default ~/.local/share/<tool>/metrics)")
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("snapshot"); s.add_argument("--days", type=int, default=2)
    r = sp.add_parser("report")
    r.add_argument("--base", required=True, help="period before adoption, YYYY-MM-DD:YYYY-MM-DD")
    r.add_argument("--after", default="", help="period after adoption (default: day after --base ends .. yesterday)")
    a = ap.parse_args()
    OUT = os.path.expanduser(a.out) if a.out else os.path.join(HOME, ".local/share", a.tool, "metrics")
    CLI_RE = re.compile(r"(?:^|[\s;&|(\"'`])" + re.escape(a.tool) + r"\s")
    RAW_RE = re.compile(a.raw) if a.raw else None
    os.makedirs(OUT, exist_ok=True)
    if a.cmd == "snapshot":
        today = datetime.now(TZ).date()
        days = {(today - timedelta(days=i)).isoformat() for i in range(1, a.days + 1)}
        for d, v in scan(days).items():
            json.dump(v, open(os.path.join(OUT, d + ".json"), "w"), ensure_ascii=False)
            print(d, "saved", {k: v[k].get("api_calls", 0) for k in v})
        return
    if not a.after:
        start = datetime.fromisoformat(a.base.split(":")[1]).date() + timedelta(days=1)
        a.after = f"{start}:{datetime.now(TZ).date() - timedelta(days=1)}"
    base, after = load(day_range(a.base)), load(day_range(a.after))
    for src in ("claude", "codex"):
        b, f = ratios(summarize(base)[src]), ratios(summarize(after)[src])
        print(f"== {src}  before {a.base} ({len(base)} days) vs after {a.after} ({len(after)} days)")
        for k in b:
            bv, fv = b[k], f[k]
            ch = "" if not bv or k in ("API calls", "tool calls") else f"{round(100 * (fv - bv) / bv):+d}%"
            print(f"  {k:<26} {bv:>10} → {fv:>10}  {ch}")


if __name__ == "__main__":
    main()
