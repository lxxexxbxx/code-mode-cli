#!/usr/bin/env python3
"""Mine Claude Code and Codex session logs for shell commands the agent keeps rewriting,
so they can become one-line commands of a purpose-built CLI.

  mine.py top    [--days 14] [--tool mycli] [--top 25] [--project NAME] [--all]
      Command shapes ranked by count x median length (characters the model rewrites).
      Commands that already call --tool are counted separately.
  mine.py seq    [...]
      Shapes that often run right after each other: candidates to merge into one command.
  mine.py adopt  --rules rules.json [--days 7]
      Per rule: CLI calls vs. raw commands still written instead (and raw-ok escapes).
  mine.py review --tool mycli [--days 7] [--rules rules.json]
      Adaptation report: raw-ok reasons (missing features), failing CLI calls (drift),
      rising raw shapes (new candidates) and CLI subcommand usage (keep / prune).

Reads local files only and sends nothing anywhere. Examples are masked for tokens/passwords.
"""
import argparse, glob, json, os, re, statistics, sys, time
from collections import Counter, defaultdict

HOME = os.path.expanduser("~")
NOISE = set("""cd echo printf grep egrep rg head tail sed awk cat ls wc sort uniq cut tr true false
for do done if then else elif fi while case esac set export sleep test [ [[ ]] { } ( ) local
read xargs tee jq column nl less more mkdir touch pwd date basename dirname realpath readlink
stat file diff time which type command source . exit return break continue shift wait
seq until rm cp mv chmod ln kill pkill trap mktemp unset eval let declare printenv nproc
failed canceled success running pending skipped manual created""".split())
# CLIs whose first N non-flag words are kept in the shape
MULTI = {"git": 1, "docker": 1, "kubectl": 1, "gh": 2, "glab": 2, "systemctl": 1, "npm": 1,
         "uv": 1, "pip": 1, "aws": 2, "helm": 1, "terraform": 1, "go": 1, "cargo": 1,
         "pnpm": 1, "yarn": 1, "codex": 1, "claude": 1, "tailscale": 1, "redis-cli": 1,
         "gcloud": 2, "az": 2, "vault": 1, "infisical": 1, "op": 1}
# global flags that take a value, so the value is not read as a subcommand (kubectl -n web logs)
VALUE_FLAGS = set("-n --namespace -C -c --context -o --output -f --file -p --profile --region -H --host "
                  "-u --user -e --env --project -l --selector --kubeconfig --config -w --workdir".split())
SECRET = re.compile(r"(?i)(PRIVATE-TOKEN:\s*|Bearer\s+|token[=:]\s*|passw(?:or)?d[=:]\s*|-p)(['\"]?)[^\s'\"$]{6,}")
HEREDOC = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?.*?\n.*?\n\1\b", re.S)
_JSQ = r"`((?:\\.|[^`\\])*)`|\"((?:\\.|[^\"\\])*)\"|'((?:\\.|[^'\\])*)'"
# Codex "exec" tool: a shell command as cmd:<string>, or a string passed to a call: run("mycli ...")
JS_CMD = re.compile(r"(\bcmd\s*:\s*|\(\s*)(?:" + _JSQ + ")")
JS_STORE = re.compile(r"\bstore\(\s*[\"'](\w+)[\"']\s*,\s*(?:" + _JSQ + ")")
JS_LOAD = re.compile(r"\bcmd\s*:\s*load\(\s*[\"'](\w+)[\"']\s*\)\s*\+\s*(?:" + _JSQ + ")")
QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
RAW_OK = re.compile(r"#\s*raw-ok:\s*([^\n]+)")
STDLIB = set("json sys os re subprocess time datetime collections glob pathlib io csv math itertools "
             "shlex base64 hashlib urllib textwrap statistics argparse".split())


def mask(s):
    return SECRET.sub(lambda m: m.group(1) + m.group(2) + "***", s)


def calls(days, project, start=0.0):
    """Yield dicts {src, session, ts, cmd, out, error} for Bash-like calls, oldest file first."""
    lo = time.time() - days * 86400 - start
    hi = time.time() - start
    for f in sorted(glob.glob(f"{HOME}/.claude/projects/**/*.jsonl", recursive=True)):
        if os.path.getmtime(f) < lo or (project and project not in f):
            continue
        pending = {}
        for line in open(f, errors="ignore"):
            if '"tool_use"' not in line and '"tool_result"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            ts = stamp(d.get("timestamp"))
            for c in (d.get("message") or {}).get("content") or []:
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "tool_use" and c.get("name") == "Bash" and lo <= ts < hi:
                    pending[c.get("id")] = {"src": "claude", "session": f, "ts": ts,
                                            "cmd": (c.get("input") or {}).get("command", ""),
                                            "out": "", "error": False}
                elif c.get("type") == "tool_result" and c.get("tool_use_id") in pending:
                    row = pending.pop(c["tool_use_id"])
                    v = c.get("content")
                    row["out"] = v if isinstance(v, str) else " ".join(
                        x.get("text", "") for x in v or [] if isinstance(x, dict))
                    row["error"] = bool(c.get("is_error"))
                    yield row
        yield from pending.values()
    for f in sorted(glob.glob(f"{HOME}/.codex/sessions/**/*.jsonl", recursive=True)):
        if os.path.getmtime(f) < lo:
            continue
        pending, stored = {}, {}
        for line in open(f, errors="ignore"):
            if "_call" not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            p, ts = d.get("payload") or {}, stamp(d.get("timestamp"))
            t = p.get("type")
            cmds = []
            if t == "function_call" and lo <= ts < hi:
                try:
                    a = json.loads(p.get("arguments") or "{}")
                except ValueError:
                    continue
                c = (a.get("command") or a.get("cmd")) if isinstance(a, dict) else None
                if isinstance(c, list):
                    c = c[-1] if len(c) >= 3 and c[0].endswith("sh") else " ".join(c)
                cmds = [c] if isinstance(c, str) and c else []
            elif t == "custom_tool_call" and isinstance(p.get("input"), str):
                # Codex keeps command prefixes across calls: store("db", "mysql ... -e "), then cmd: load("db") + "SQL"
                for m in JS_STORE.finditer(p["input"]):
                    stored[m.group(1)] = js_literal(m)
                if not lo <= ts < hi:
                    continue
                for m in JS_LOAD.finditer(p["input"]):
                    if m.group(1) in stored:
                        cmds.append(stored[m.group(1)] + js_literal(m))
                for m in JS_CMD.finditer(p["input"]):
                    c = m.group(2) if m.group(2) is not None else js_unescape(m.group(3) or m.group(4) or "")
                    # a call argument counts only when it looks like a command line, not load("c") or split("\n")
                    if c.strip() and (m.group(1).startswith("cmd") or re.match(r"[\w./~$]\S*\s+\S", c.strip())):
                        cmds.append(c)
            elif t in ("function_call_output", "custom_tool_call_output") and p.get("call_id") in pending:
                o = p.get("output")
                if isinstance(o, list):  # [{"type": "input_text", "text": ...}, ...]
                    o = "".join(x.get("text", "") for x in o if isinstance(x, dict))
                o = o if isinstance(o, str) else json.dumps(o)
                for row in pending.pop(p["call_id"]):
                    row["out"] = o
                    yield row
                continue
            if cmds:
                pending[p.get("call_id")] = [{"src": "codex", "session": f, "ts": ts, "cmd": c,
                                              "out": "", "error": False} for c in cmds]
        for rows in pending.values():
            yield from rows


def js_literal(m):
    """The string literal in groups 2-4 of a JS_STORE/JS_LOAD match: backtick text as is, quotes unescaped."""
    return m.group(2) if m.group(2) is not None else js_unescape(m.group(3) or m.group(4) or "")


def js_unescape(t):
    return re.sub(r"\\(u[0-9a-fA-F]{4}|.)", lambda m: chr(int(m.group(1)[1:], 16)) if len(m.group(1)) == 5
                  else {"n": "\n", "t": "\t", "r": ""}.get(m.group(1), m.group(1)), t)


def stamp(ts):
    try:
        return time.mktime(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
    except (TypeError, ValueError):
        return 0.0


def parts(cmd):
    """Yield (sub-command, characters spent writing it). Heredoc bodies count toward their part."""
    bodies = []

    def keep(m):
        bodies.append(len(m.group()))
        return f" \x01H{len(bodies) - 1}\x01 "
    cmd = HEREDOC.sub(keep, cmd)
    cmd = re.sub(r"(?m)^\s*#.*$", " ", cmd)
    held = []
    cmd = QUOTED.sub(lambda m: held.append(m.group()) or f"\0{len(held) - 1}\0", cmd)
    for p in re.split(r"\s*(?:&&|\|\||;|\||\n|\$\(|`)\s*", cmd):
        extra = sum(bodies[int(i)] for i in re.findall(r"\x01H(\d+)\x01", p) if int(i) < len(bodies))
        p = re.sub(r"\0(\d+)\0", lambda m: held[int(m.group(1))], re.sub(r"\x01H\d+\x01", "", p))
        p = re.sub(r"\x01H\d+\x01", "", p).strip()
        if p:
            yield p, len(p) + extra


def shape(p, keep_noise=False, env=None):
    env = env or {}
    w = p.split()
    while w and (re.fullmatch(r"[A-Za-z_]\w*=\S*", w[0]) or w[0] in ("sudo", "-n", "env", "nohup", "exec", "!")):
        w = w[1:]
    if w[:1] == ["timeout"] and len(w) > 2:
        w = w[2:]
    if w[:1] == ["flock"]:
        w = w[1:]
        while w and w[0].startswith("-"):
            w = w[2:] if w[0] in ("-w", "-E", "--timeout", "--conflict-exit-code") else w[1:]
        w = w[1:]
    if not w:
        return None
    prog = os.path.basename(w[0].strip("'\"()"))
    if prog in NOISE and not keep_noise or not re.fullmatch(r"[\w.+-]+", prog):
        return None
    if prog in ("bash", "sh", "zsh"):
        if len(w) > 1 and re.fullmatch(r"-\w*c", w[1]):
            inner = " ".join(w[2:]).strip("'\"")
            return next((s for s in (shape(x, keep_noise, env) for x, _ in parts(inner)) if s), None)
        f = next((x for x in w[1:] if not x.startswith("-")), "")
        return prog + " " + os.path.basename(f) if f else None
    if prog == "ssh":
        rest, i = w[1:], 0
        while i < len(rest) and rest[i].startswith("-"):
            i += 2 if rest[i] in ("-o", "-p", "-i", "-l", "-J", "-F", "-S", "-L", "-R") else 1
        if i >= len(rest):
            return "ssh"
        host = re.sub(r"^[\w.-]+@", "", rest[i])
        inner = " ".join(rest[i + 1:]).strip("'\"")
        sub = next((s for s in (shape(x, True, env) for x, _ in parts(inner))
                    if s and s.split()[0] not in NOISE), None)
        return f"ssh {host} :: {sub or '-'}"
    if prog == "curl":
        url = next((x.strip("'\"") for x in w[1:]
                    if "://" in x or re.match(r"\$\{?\w+[^/\s]*\}?/", x.strip("'\""))), "")
        url = re.sub(r"\$\{?(\w+)(?:[^}/]*\})?", lambda m: env.get(m.group(1), "$" + m.group(1)), url)
        meth = re.search(r"-X\s*(\w+)", p)
        meth = meth.group(1) if meth else ("POST" if re.search(r"\s(-d|--data\S*|-F|--form\S*)\s", p) else "GET")
        if url.startswith("$"):  # root from the environment: keep the variable name and the path
            var, _, path = url.partition("/")
            m = re.match(r"(?:api/v\d+/)?([^\s'\"]*)", path)
            ep = re.sub(r"projects/[^/?]+", "projects/P", m.group(1)).split("?")[0]
            return f"curl {meth} {var}/" + re.sub(r"/[0-9a-f-]{6,}|/\d+", "/N", "/" + ep).lstrip("/")
        m = re.search(r"/api/v\d+/([^\s'\"]+)", url) or re.search(r"/(v\d+/[^\s'\"]+)", url)
        if m:
            ep = re.sub(r"projects/[^/?]+", "projects/P", m.group(1)).split("?")[0]
            ep = re.sub(r"/[0-9a-f-]{6,}|/\d+", "/N", ep)
            return f"curl {meth} api/{ep}"
        host = re.sub(r"^\w+://", "", url).split("/")[0]
        return f"curl {meth} {host or '?'}"
    if prog == "docker" and len(w) > 2 and w[1] == "exec":
        rest = [x for x in w[2:] if not x.startswith("-")]
        return "docker exec " + " ".join(rest[:2]) if rest else "docker exec"
    if prog == "docker" and len(w) > 2 and w[1] == "compose":
        sub = [x for x in w[2:] if not x.startswith("-") and re.fullmatch(r"[a-z]+", x)]
        return "docker compose " + (sub[0] if sub else "")
    if prog in ("python", "python3") and len(w) > 1:
        return "python " + (os.path.basename(w[1]) if not w[1].startswith("-") else w[1])
    n, sub, skip = MULTI.get(prog, 0), [], False
    for x in w[1:]:
        if skip:
            skip = False
        elif x.startswith("-"):
            skip = "=" not in x and x in VALUE_FLAGS
        elif re.fullmatch(r"[a-z][\w:-]*", x):
            sub.append(x)
        if len(sub) >= n:
            break
    return " ".join([prog] + sub[:n])


def shapes_of(cmd, keep_noise=False):
    env = dict(re.findall(r"\b([A-Za-z_]\w*)=['\"]?(https?://[^\s'\";]+)", cmd))
    out = []
    for p, n in parts(cmd):
        sh = shape(p, keep_noise, env)
        if not sh:
            continue
        if sh in ("python -", "python -c"):
            mods = {m.strip() for a, b in re.findall(r"(?m)(?:^|;)\s*import\s+([\w., ]+)|(?:^|;)\s*from\s+([\w.]+)\s+import\b", cmd)
                    for m in (a.split(",") if a else [b]) if m.strip()}
            mods = sorted({m.split(".")[0].split(" ")[0] for m in mods} - STDLIB)
            sh += " [" + ",".join(mods[:2]) + "]" if mods else " [stdlib]"
            paths = re.findall(r"['\"](/[\w.-]+(?:/[\w.-]+)*)", cmd)
            if paths:  # what the snippet reads: a dir for dated/numbered files, else the file
                f = paths[0]
                sh += " " + (os.path.dirname(f) if re.search(r"\d{4}-\d{2}-\d{2}|\d{3,}", os.path.basename(f)) else f)
        out.append((sh, n, p))
    return out


def matches(rule, cmd):
    """True when a command part (heredoc bodies and comments excluded) or its shape matches rule["raw"]
    and the command does not call rule["tool"]. Shared by hook.py and adopt."""
    if tool_re(rule["tool"]).search(cmd):
        return False
    raw = re.compile(rule["raw"])
    return any(raw.search(p) or raw.search(sh) for sh, _, p in shapes_of(cmd, True))


def tool_re(name):
    return re.compile(r"(?:^|[\s;&|(`'\"])" + re.escape(name) + r"(?:\s|$)")


def rank(rows, tool, keep_noise):
    cnt, sess, lens, ex = Counter(), defaultdict(set), defaultdict(list), {}
    for r in rows:
        if tool and tool.search(r["cmd"]):
            continue
        per = defaultdict(int)
        for sh, n, p in shapes_of(r["cmd"], keep_noise):
            per[sh] += n
            if sh not in ex or len(p) < len(ex[sh]):
                ex[sh] = p
        for sh, n in per.items():
            cnt[sh] += 1; sess[sh].add(r["session"]); lens[sh].append(n)
    return cnt, sess, lens, ex


def top(a):
    rows = list(calls(a.days, a.project))
    tool = tool_re(a.tool) if a.tool else None
    cnt, sess, lens, ex = rank(rows, tool, a.all)
    total = Counter(r["src"] for r in rows)
    wrapped = Counter(r["src"] for r in rows if tool and tool.search(r["cmd"]))
    print(f"# last {a.days} days, shell calls: " + ", ".join(f"{k} {v}" for k, v in total.items())
          + (f" | already via {a.tool}: " + ", ".join(f"{k} {v}" for k, v in wrapped.items()) if a.tool else ""))
    print("# rank = count x median chars of the sub-command (heredoc bodies included)")
    print("# count | sessions | median | rewritten chars | shape | shortest example")
    for sh in sorted(cnt, key=lambda k: -cnt[k] * statistics.median(lens[k]))[:a.top]:
        med = int(statistics.median(lens[sh]))
        print(f"{cnt[sh]} | {len(sess[sh])} | {med} | {cnt[sh] * med} | {sh} | {' '.join(mask(ex[sh]).split())[:110]}")


def seq(a):
    pairs, sess, last = Counter(), defaultdict(set), {}
    for r in calls(a.days, a.project):
        s = r["session"]
        for sh, _, _ in shapes_of(r["cmd"], a.all):
            prev = last.get(s)
            if prev and prev != sh:
                pairs[(prev, sh)] += 1; sess[(prev, sh)].add(s)
            last[s] = sh
    print("# shapes run back to back: count | sessions | first -> next")
    for k, n in pairs.most_common(a.top):
        if len(sess[k]) > 1:
            print(f"{n} | {len(sess[k])} | {k[0]} -> {k[1]}")


def load_rules(path):
    try:
        return json.load(open(os.path.expanduser(path)))
    except (OSError, ValueError):
        return []


def adopt(a):
    rules = load_rules(a.rules)
    if not rules:
        sys.exit(f"no rules at {a.rules}")
    rows = list(calls(a.days, a.project))
    print("# per rule: CLI calls | raw calls (excluding raw-ok) | raw-ok | CLI share | tool")
    for r in rules:
        t = tool_re(r["tool"])
        used = sum(1 for x in rows if t.search(x["cmd"]))
        miss = [x for x in rows if matches(r, x["cmd"])]
        ok = sum(1 for x in miss if "raw-ok" in x["cmd"])
        n = len(miss) - ok
        codex = sum(1 for x in miss if x["src"] == "codex")
        print(f"{used} | {n} | {ok} | {round(100 * used / ((used + n) or 1))}% | {r['tool']}"
              + (f"  (raw from codex: {codex})" if codex else ""))


def review(a):
    """What to change in the CLI next: missing features, drift, new candidates, usage."""
    if not a.tool:
        sys.exit("review needs --tool")
    tool = tool_re(a.tool)
    now = list(calls(a.days, a.project))
    before = list(calls(a.days, a.project, start=a.days * 86400))

    print(f"## 1. Missing features: raw-ok reasons (last {a.days} days)")
    reasons = Counter(m.strip()[:90] for r in now for m in RAW_OK.findall(r["cmd"]))
    for k, n in reasons.most_common(a.top) or [("(none)", 0)]:
        print(f"{n} | {k}")

    print(f"\n## 2. Drift: {a.tool} calls that failed (changed server, API, path or option)")
    # skip leading options and numeric values: mycli --json -n 3 gl jobs -> "gl jobs"
    sub = re.compile(re.escape(a.tool) + r"(?:\s+(?:-\S+|[^a-z\s]\S*))*\s+((?:[a-z][\w-]*\s*){1,2})")
    fails, used, sample = Counter(), Counter(), {}
    for r in now:
        if not tool.search(r["cmd"]):
            continue
        for m in sub.finditer(r["cmd"]):
            used[m.group(1).strip()] += 1
        err = re.search(r"(?m)^(?:ERROR \d+ .*|\S+: error: .*)$", r["out"])
        if r["error"] or err:
            m = sub.search(r["cmd"])
            k = m.group(1).strip() if m else a.tool
            fails[k] += 1
            sample.setdefault(k, " ".join(mask((err.group() if err else r["out"]) or "exit != 0").split())[:100])
    for k, n in fails.most_common(a.top) or [("(none)", 0)]:
        print(f"{n}/{used.get(k, 0)} | {k} | {sample.get(k, '')}")

    print(f"\n## 3. Rising raw shapes: last {a.days} days vs the {a.days} days before (new CLI candidates)")
    c_now, s_now, l_now, ex = rank(now, tool, False)
    c_old = rank(before, tool, False)[0]
    rising = [(k, c_now[k], c_old.get(k, 0)) for k in c_now
              if len(s_now[k]) > 1 and c_now[k] >= 2 * max(c_old.get(k, 0), 1)]
    rising.sort(key=lambda x: -x[1] * statistics.median(l_now[x[0]]))
    for k, n, o in rising[:a.top] or [("(none)", 0, 0)]:
        print(f"{o} -> {n} | {k} | {' '.join(mask(ex.get(k, '')).split())[:90]}")

    print(f"\n## 4. {a.tool} subcommand usage (rarely used ones are candidates to drop or merge)")
    for k, n in used.most_common():
        print(f"{n} | {a.tool} {k}")
    print(f"\n## 5. Discovery cost: calls spent learning {a.tool} instead of using it")
    help_re = re.compile(re.escape(a.tool) + r"(?:\s+[\w-]+)*\s+(?:--help|-h)\b|^\s*" + re.escape(a.tool) + r"\s*$|-name\s+['\"]?" + re.escape(a.tool))
    per, helps = Counter(), Counter()
    for r in now:
        if tool.search(r["cmd"]) or a.tool in r["cmd"]:
            per[r["session"]] += 1
            if any(help_re.search(x) for x in r["cmd"].splitlines()):
                helps[r["session"]] += 1
    n = len(per) or 1
    print(f"{sum(helps.values())}/{sum(per.values())} calls | {len(helps)}/{len(per)} sessions | {sum(helps.values()) / n:.1f} per session"
          " | above ~0.5 per session: put the command list in CLAUDE.md/AGENTS.md instead of 'run --help first'")
    if a.rules and load_rules(a.rules):
        print("\n## 6. Rule adoption")
        adopt(a)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["top", "seq", "adopt", "review"])
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--tool", default="", help="name of the CLI you built, e.g. mycli")
    ap.add_argument("--top", type=int, default=25)
    ap.add_argument("--project", default="", help="only Claude logs whose path contains this text")
    ap.add_argument("--all", action="store_true", help="include shell noise such as cd and grep")
    ap.add_argument("--rules", default="~/.config/code-mode-cli/rules.json")
    a = ap.parse_args()
    {"top": top, "seq": seq, "adopt": adopt, "review": review}[a.mode](a)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        sys.exit(0)
