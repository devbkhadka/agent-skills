import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
os.environ.setdefault("QUICK_PROMPT_HOME", tempfile.mkdtemp())

import quick_prompt_server as server  # noqa: E402

CLI = SCRIPTS / "quick_prompt.py"

GREET = """---
name: greet
summary: Greet someone
tags: [demo]
placeholders:
  who:
    required: true
    description: Person to greet
---
Hello {{who}}.
"""

BROKEN = "---\nname: broken\nsummary: x\n---\n{{undeclared}}\n"


class ServiceTestCase(unittest.TestCase):
    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self.addCleanup(self._home.cleanup)
        self.home = Path(self._home.name)
        (self.home / "templates").mkdir()
        self._old_home = os.environ.get("QUICK_PROMPT_HOME")
        os.environ["QUICK_PROMPT_HOME"] = str(self.home)
        self.addCleanup(self._restore_home)

        self.httpd = server.make_server("127.0.0.1", 0)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self._stop, thread)

    def _restore_home(self):
        if self._old_home is None:
            os.environ.pop("QUICK_PROMPT_HOME", None)
        else:
            os.environ["QUICK_PROMPT_HOME"] = self._old_home

    def _stop(self, thread):
        self.httpd.shutdown()
        self.httpd.server_close()
        thread.join(timeout=5)

    def put(self, name, text):
        (self.home / "templates" / f"{name}.md").write_text(text, encoding="utf-8")

    def get(self, path):
        try:
            with urllib.request.urlopen(f"{self.url}{path}") as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8")

    def cli(self, *args, stdin=None):
        env = {**os.environ, "QUICK_PROMPT_URL": self.url}
        proc = subprocess.run([sys.executable, str(CLI), *args], input=stdin, capture_output=True, text=True, env=env)
        return proc.returncode, proc.stdout, proc.stderr


class ServerTests(ServiceTestCase):
    def test_port_comes_from_env_then_local_file_and_is_otherwise_required(self):
        old = os.environ.pop("QUICK_PROMPT_PORT", None)
        self.addCleanup(lambda: os.environ.update({"QUICK_PROMPT_PORT": old}) if old else os.environ.pop("QUICK_PROMPT_PORT", None))
        with self.assertRaises(RuntimeError):
            server.port()
        (self.home / "port").write_text("1234\n", encoding="utf-8")
        self.assertEqual(server.port(), 1234)
        os.environ["QUICK_PROMPT_PORT"] = "5678"
        self.assertEqual(server.port(), 5678)

    def test_health_names_the_service(self):
        status, body = self.get("/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["service"], "quick-prompt")
        self.assertTrue(server.healthy(self.url))

    def test_list_returns_valid_templates_and_skips_invalid_ones(self):
        self.put("greet", GREET)
        self.put("broken", BROKEN)
        status, body = self.get("/templates")
        self.assertEqual(status, 200)
        self.assertEqual([t["name"] for t in json.loads(body)], ["greet"])

    def test_unknown_template_is_404_with_cli_error_code(self):
        status, body = self.get("/templates/nope")
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)["error"], "not_found")

    def test_invalid_template_is_422(self):
        self.put("broken", BROKEN)
        status, body = self.get("/templates/broken")
        self.assertEqual(status, 422)
        self.assertEqual(json.loads(body)["error"], "invalid_template")

    def send(self, method, path, text=None):
        request = urllib.request.Request(f"{self.url}{path}", data=text.encode() if text is not None else None, method=method)
        try:
            with urllib.request.urlopen(request) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_post_adds_then_conflicts_and_put_replaces(self):
        self.assertEqual(self.send("POST", "/templates/greet", GREET)[0], 201)
        self.assertEqual((self.home / "templates" / "greet.md").read_text(), GREET)
        status, body = self.send("POST", "/templates/greet", GREET)
        self.assertEqual((status, body["error"]), (409, "already_exists"))
        changed = GREET.replace("Hello", "Hi")
        self.assertEqual(self.send("PUT", "/templates/greet", changed)[0], 200)
        self.assertIn("Hi {{who}}", json.loads(self.get("/templates/greet")[1])["body"])

    def test_put_to_missing_template_is_404(self):
        self.assertEqual(self.send("PUT", "/templates/greet", GREET)[0], 404)

    def test_invalid_write_is_422_and_stores_nothing(self):
        status, body = self.send("POST", "/templates/broken", BROKEN)
        self.assertEqual((status, body["error"]), (422, "invalid_template"))
        self.assertFalse((self.home / "templates" / "broken.md").exists())

    def test_name_in_path_must_match_template_name(self):
        status, body = self.send("POST", "/templates/other", GREET)
        self.assertEqual(status, 422)
        self.assertFalse((self.home / "templates" / "other.md").exists())

    def test_path_traversal_name_is_rejected(self):
        status, _ = self.send("POST", "/templates/..%2Fescape", GREET)
        self.assertEqual(status, 400)
        self.assertFalse((self.home / "escape.md").exists())

    def test_delete_removes_and_second_delete_is_404(self):
        self.put("greet", GREET)
        self.assertEqual(self.send("DELETE", "/templates/greet")[0], 200)
        self.assertFalse((self.home / "templates" / "greet.md").exists())
        self.assertEqual(self.send("DELETE", "/templates/greet")[0], 404)

    def test_edits_on_disk_show_without_restart(self):
        self.assertEqual(json.loads(self.get("/templates")[1]), [])
        self.put("greet", GREET)
        self.assertEqual([t["name"] for t in json.loads(self.get("/templates")[1])], ["greet"])


class RemoteCliTests(ServiceTestCase):
    def test_index_show_and_render_work_through_the_service(self):
        self.put("greet", GREET)
        code, out, err = self.cli("index")
        self.assertEqual((code, out), (0, "greet\tGreet someone\n"), err)
        code, out, _ = self.cli("show", "greet")
        self.assertEqual((code, out), (0, GREET))
        code, out, _ = self.cli("render", "greet", "--values-json", '{"who": "Ana"}')
        self.assertEqual((code, out), (0, "Hello Ana.\n"))

    def test_missing_template_keeps_exit_code_4(self):
        code, _, err = self.cli("show", "nope")
        self.assertEqual(code, 4)
        self.assertEqual(json.loads(err)["error"], "not_found")

    def test_missing_required_value_keeps_exit_code_3(self):
        self.put("greet", GREET)
        code, _, err = self.cli("render", "greet", "--values-json", "{}")
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(err)["missing"][0]["name"], "who")

    def test_add_update_show_remove_round_trip_through_the_service(self):
        code, out, err = self.cli("add", "greet", "--file", "-", stdin=GREET)
        self.assertEqual(code, 0, err)
        self.assertTrue((self.home / "templates" / "greet.md").is_file())
        code, out, _ = self.cli("render", "greet", "--values-json", '{"who": "Ana"}')
        self.assertEqual((code, out), (0, "Hello Ana.\n"))
        code, _, err = self.cli("add", "greet", "--file", "-", stdin=GREET)
        self.assertEqual((code, json.loads(err)["error"]), (2, "already_exists"))
        code, _, err = self.cli("update", "greet", "--file", "-", stdin=GREET.replace("Hello", "Yo"))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.cli("render", "greet", "--values-json", '{"who": "Ana"}')[1], "Yo Ana.\n")
        code, _, err = self.cli("remove", "greet")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.cli("show", "greet")[0], 4)

    def test_invalid_template_add_keeps_exit_code_5(self):
        code, _, err = self.cli("add", "broken", "--file", "-", stdin=BROKEN)
        self.assertEqual(code, 5)
        self.assertEqual(json.loads(err)["error"], "invalid_template")

    def test_unreachable_service_is_reported(self):
        env = {**os.environ, "QUICK_PROMPT_URL": "http://127.0.0.1:1"}
        proc = subprocess.run([sys.executable, str(CLI), "index"], capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stderr)["error"], "service_unreachable")


if __name__ == "__main__":
    unittest.main()
