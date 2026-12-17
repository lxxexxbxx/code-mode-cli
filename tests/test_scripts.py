"""Run: python3 -m unittest discover -s tests"""
import importlib.util, json, os, subprocess, sys, tempfile, unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "skill", "code-mode-cli")
spec = importlib.util.spec_from_file_location("mine", os.path.join(ROOT, "scripts", "mine.py"))
mine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mine)


def shapes(cmd):
    return [s for s, _, _ in mine.shapes_of(cmd)]


class Shapes(unittest.TestCase):
    def test_curl_with_variable_root(self):
        cmd = 'H=https://git.example.com/api/v4; curl -s -H "PRIVATE-TOKEN: $T" "$H/projects/12/merge_requests/3"'
        self.assertEqual(shapes(cmd), ["curl GET api/projects/P/merge_requests/N"])

    def test_curl_method(self):
        self.assertEqual(shapes("curl -X PUT https://x/api/v4/projects/a%2Fb/merge_requests/9/merge"),
                         ["curl PUT api/projects/P/merge_requests/N/merge"])

    def test_ssh_remote_command(self):
        self.assertEqual(shapes("ssh -o BatchMode=yes deploy@10.0.0.1 'docker logs --tail 50 web 2>&1'"),
                         ["ssh 10.0.0.1 :: docker logs"])

    def test_token_fetch_is_noise(self):
        self.assertEqual(shapes("T=$(bash -ic 'printf %s \"$TOKEN\"')"), [])

    def test_heredoc_length_counts(self):
        cmd = "python3 - <<'EOF'\nimport json\nprint(1)\nEOF"
        (sh, n, _), = mine.shapes_of(cmd)
        self.assertEqual(sh, "python - [stdlib]")
        self.assertGreater(n, len("python3 -"))

    def test_global_flag_values(self):
        self.assertEqual(shapes("kubectl -n web logs api-1 --tail 5"), ["kubectl logs"])
        self.assertEqual(shapes("aws --profile dev s3 ls"), ["aws s3 ls"])

    def test_inline_python_reads(self):
        cmd = "python3 - <<'EOF'\nimport sqlite3\ndb = sqlite3.connect('/data/ops.db')\nprint(db.execute('SELECT 1 FROM orders').fetchall())\nEOF"
        self.assertEqual(shapes(cmd), ["python - [sqlite3] /data/ops.db"])

    def test_codex_js_forms(self):
        found = []
        for js in ['await eval(load("c"))("mycli gl jobs web 1")', "tools.exec_command({cmd:'ls -la /x'})", 'a.split("\\n")']:
            for m in mine.JS_CMD.finditer(js):
                c = m.group(2) if m.group(2) is not None else mine.js_unescape(m.group(3) or m.group(4) or "")
                if m.group(1).startswith("cmd") or mine.re.match(r"[\w./~$]\S*\s+\S", c.strip()):
                    found.append(c)
        self.assertEqual(found, ["mycli gl jobs web 1", "ls -la /x"])

    def test_codex_store_load(self):
        stored = {}
        for m in mine.JS_STORE.finditer('store("db",`mysql -h127.0.0.1 shop -e `);x()'):
            stored[m.group(1)] = mine.js_literal(m)
        cmds = [stored[m.group(1)] + mine.js_literal(m)
                for m in mine.JS_LOAD.finditer('tools.exec_command({cmd:load("db")+`"SELECT 1"`})')]
        self.assertEqual(cmds, ['mysql -h127.0.0.1 shop -e "SELECT 1"'])

    def test_noise_dropped(self):
        self.assertEqual(shapes("cd /tmp && ls | grep x && git status"), ["git status"])

    def test_mask(self):
        self.assertNotIn("abcdef123456", mine.mask('curl -H "PRIVATE-TOKEN: abcdef123456" x'))


class Hook(unittest.TestCase):
    def run_hook(self, command, rules):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(rules, f)
        env = dict(os.environ, CODE_MODE_RULES=f.name)
        event = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
        r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "scripts", "hook.py")],
                           input=event, capture_output=True, text=True, env=env)
        os.unlink(f.name)
        self.assertEqual(r.returncode, 0)
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] if r.stdout else "allow"

    RULES = [{"tool": "mycli gl", "raw": "curl[^\\n]*/api/v4/", "block": True, "message": "use mycli gl"}]

    def test_raw_blocked(self):
        self.assertEqual(self.run_hook("curl https://x/api/v4/projects", self.RULES), "deny")

    def test_cli_allowed(self):
        self.assertEqual(self.run_hook("mycli gl mrs -p web", self.RULES), "allow")

    def test_raw_ok_allowed(self):
        self.assertEqual(self.run_hook("curl https://x/api/v4/runners  # raw-ok: no runners cmd", self.RULES), "allow")

    def test_heredoc_text_is_not_a_command(self):
        cmd = "python3 - <<'EOF'\npattern = 'curl https://x/api/v4/projects'\nEOF"
        self.assertEqual(self.run_hook(cmd, self.RULES), "allow")

    def test_shape_matches_variable_url(self):
        rules = [dict(self.RULES[0], raw="^curl \\w+ api/")]
        self.assertEqual(self.run_hook('H=https://x/api/v4; curl -s "$H/projects/1/jobs"', rules), "deny")

    def test_hint_rule_does_not_block(self):
        rules = [dict(self.RULES[0], block=False)]
        self.assertEqual(self.run_hook("curl https://x/api/v4/projects", rules), "allow")


if __name__ == "__main__":
    unittest.main()
