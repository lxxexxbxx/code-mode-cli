#!/usr/bin/env python3
"""<cli>: a read-first CLI that turns the commands an agent keeps rewriting into one-line calls.

<cli> api list [-n 20] [--json]          e.g. a listing
<cli> api get ID
<cli> run SERVER CONTAINER [--tail 50]   e.g. a remote read
<cli> api create ... [--apply]           writes preview by default, run only with --apply
"""
import argparse, json, os, re, shlex, subprocess, sys
from urllib import request

BASE = {"api": "https://example.invalid/api/v1"}          # fixed API roots; callers pass relative paths only
TOKENS = {k: os.getenv(k, "").strip() for k in ("API_TOKEN",)}
CONFIG = os.path.expanduser(os.getenv("CLI_CONFIG", "~/.config/<cli>/servers.json"))  # hosts and accounts live outside the code
WRITE_RULES = {r"POST /items": {"title", "body"}}           # only these write routes and fields pass


def fail(status, message, code=1):
    print(f"ERROR {status} {message}", file=sys.stderr)      # one-line errors, non-zero exit
    raise SystemExit(code)


def token(name):
    if not TOKENS.get(name):
        fail(401, name + " missing")                         # never print the value
    return TOKENS[name]


def clean(v):
    for s in TOKENS.values():
        if s:
            v = v.replace(s, "[REDACTED]")                   # redact secrets before printing
    return v


def compact(v):
    s = " ".join(clean(str(v)).split()) if v is not None else ""
    return s if len(s) <= 80 else s[:79] + "…"              # 80 chars per field


def emit(a, fields):
    if a.json:
        print(json.dumps({k: clean(v) if isinstance(v, str) else v for k, v in fields.items()},
                         ensure_ascii=False, separators=(",", ":")))
    else:
        print(" | ".join(compact(v) or "-" for v in fields.values()))   # one record = one line


def listing(a, rows):
    for i, row in enumerate(rows):
        if i == a.n:
            print("# more: use -n")                          # always say the list was cut
            break
        emit(a, row)


def http(service, path, method="GET", params=None):
    if service not in BASE or not path.startswith("/") or method != "GET":
        fail(405, "read-only request denied")                # read helpers allow GET only
    url = BASE[service] + path + ("?" + "&".join(f"{k}={v}" for k, v in params.items()) if params else "")
    req = request.Request(url, headers={"Authorization": "Bearer " + token("API_TOKEN")})
    with request.urlopen(req, timeout=20) as r:
        return json.load(r)


def http_write(method, path, body, apply=False):
    fields = next((f for p, f in WRITE_RULES.items() if re.fullmatch(p, f"{method} {path}")), None)
    if fields is None or set(body) != fields:
        fail(405, "write denied")                            # refuse writes outside the allow-list
    for v in body.values():
        if re.search(r"Co-Authored-By|Generated with", str(v), re.I):
            fail(400, "forbidden text")                      # enforce team rules in code
    if not apply:
        print(method, path, json.dumps({k: compact(v) for k, v in body.items()}, ensure_ascii=False))
        return None                                          # preview unless --apply
    req = request.Request(BASE["api"] + path, method=method, data=json.dumps(body).encode(),
                          headers={"Authorization": "Bearer " + token("API_TOKEN"),
                                   "Content-Type": "application/json"})
    with request.urlopen(req, timeout=20) as r:
        return json.load(r)


def remote(alias, command, timeout=20):
    if not re.fullmatch(r"[A-Za-z0-9_][\w.-]*", alias, re.ASCII):
        fail(400, "invalid server")
    r = subprocess.run(["ssh", "-o", "BatchMode=yes", alias, "bash -c " + shlex.quote(command)],
                       capture_output=True, text=True, errors="replace", timeout=timeout)
    if r.returncode:
        fail(502, compact(r.stderr or f"ssh exit {r.returncode}"))
    return r.stdout


def cmd_list(a):
    listing(a, ({"id": x.get("id"), "title": x.get("title")} for x in http("api", "/items")))


def cmd_logs(a):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", a.container):    # validate remote arguments, then shlex.quote
        fail(400, "invalid container")
    for line in remote(a.server, f"docker logs --tail {int(a.tail)} {shlex.quote(a.container)} 2>&1").splitlines():
        print(clean(line))


def parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("-n", type=int, default=20)
    sp = ap.add_subparsers(dest="area", required=True)
    api = sp.add_parser("api").add_subparsers(dest="verb", required=True)
    # aliases = names agents guessed before (see `mine.py review`, section 2); keep them working
    api.add_parser("list", aliases=["ls", "items"]).set_defaults(fn=cmd_list)
    p = sp.add_parser("logs"); p.add_argument("server"); p.add_argument("container")
    p.add_argument("--tail", type=int, default=50); p.set_defaults(fn=cmd_logs)
    return ap


def main(argv=None):
    a = parser().parse_args(argv)
    try:
        a.fn(a)
    except subprocess.TimeoutExpired:
        fail(504, "timeout")
    except OSError as e:
        fail(502, compact(e))


if __name__ == "__main__":
    main()
