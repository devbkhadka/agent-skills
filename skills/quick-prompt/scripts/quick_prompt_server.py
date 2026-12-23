#!/usr/bin/env python3
"""
Quick Prompt service: serves the template library over HTTP so agents that cannot see
~/.quick-prompt (for example inside the drover container) can read and manage it.

    quick_prompt_server.py serve        run the server in the foreground
    quick_prompt_server.py ensure       start the server detached unless /health already answers
    quick_prompt_server.py register     register start-at-login + keepalive schedules with mac-scheduler
    quick_prompt_server.py unregister   remove those schedules

Environment:
    QUICK_PROMPT_PORT   listen port (default: the number in $QUICK_PROMPT_HOME/port; one of the two is required)
    QUICK_PROMPT_BIND   listen address (default 127.0.0.1)
    QUICK_PROMPT_HOME   template library root (default ~/.quick-prompt)

Endpoints:
    GET    /health                 {"service": "quick-prompt", "version": 1}
    GET    /templates              list of validated templates (name, summary, tags, placeholders, body)
    GET    /templates/<name>       one validated template
    GET    /templates/<name>/raw   the template file, as stored
    POST   /templates/<name>       add: body is the template file text; 409 if it exists
    PUT    /templates/<name>       update: body is the template file text; 404 if it does not exist
    DELETE /templates/<name>       remove

Writes are validated exactly as the CLI does. The service has no authentication: it binds loopback by
default, so only processes on this Mac (and containers through host.docker.internal) can reach it.

Errors are JSON {"error", "message", ...} with the same codes the CLI prints on stderr.
"""

import json
import os
import shlex
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import quick_prompt as qp  # noqa: E402

SERVICE = "quick-prompt"
DEFAULT_BIND = "127.0.0.1"
START_JOB = "quick-prompt-service-start"
KEEPALIVE_JOB = "quick-prompt-service-keepalive"
KEEPALIVE_CRON = "*/5 * * * *"

HTTP_STATUS = {"not_found": 404, "invalid_name": 400, "invalid_template": 422, "already_exists": 409}
MAX_BODY = 1024 * 1024


def home():
    return Path(os.environ.get("QUICK_PROMPT_HOME") or Path.home() / ".quick-prompt").expanduser()


def port():
    """The port is machine-local configuration and is deliberately not stored in the repository."""
    value = os.environ.get("QUICK_PROMPT_PORT")
    source = home() / "port"
    if not value and source.is_file():
        value = source.read_text(encoding="utf-8").strip()
    if not value or not value.isdigit():
        raise RuntimeError(f"no valid port: set QUICK_PROMPT_PORT or write it to {source}")
    return int(value)


def bind():
    return os.environ.get("QUICK_PROMPT_BIND") or DEFAULT_BIND


def log_path():
    return home() / "logs" / "service.log"


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "quick-prompt"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    def _send(self, status, body, content_type="application/json"):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status, payload):
        self._send(status, json.dumps(payload))

    def do_GET(self):  # noqa: N802 (http.server API)
        parts = [p for p in self.path.split("?", 1)[0].split("/") if p]
        store = qp.TemplateStore()  # fresh per request: edits on disk show up immediately
        try:
            if parts == ["health"]:
                return self._json(200, {"service": SERVICE, "version": 1})
            if parts == ["templates"]:
                templates = []
                for name, template, exc in store.load_all():
                    if exc is None:
                        templates.append(template)
                return self._json(200, templates)
            if len(parts) == 2 and parts[0] == "templates":
                return self._json(200, store.load(parts[1]))
            if len(parts) == 3 and parts[0] == "templates" and parts[2] == "raw":
                store.load(parts[1])  # validates; raises not_found/invalid
                return self._send(200, store.path(parts[1]).read_text(encoding="utf-8"), "text/markdown")
            return self._json(404, {"error": "no_route", "message": f"no route for {self.path}"})
        except qp.QuickPromptError as exc:
            self._json(HTTP_STATUS.get(exc.code, 400), json.loads(exc.to_json()))

    def _template_name(self):
        parts = [p for p in self.path.split("?", 1)[0].split("/") if p]
        return parts[1] if len(parts) == 2 and parts[0] == "templates" else None

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise qp.QuickPromptError("too_large", qp.EXIT_USAGE, f"body exceeds {MAX_BODY} bytes")
        try:
            return self.rfile.read(length).decode("utf-8")
        except UnicodeDecodeError:
            raise qp.QuickPromptError("bad_body", qp.EXIT_USAGE, "body must be UTF-8 text")

    def _write(self, must_exist):
        name = self._template_name()
        if name is None:
            return self._json(404, {"error": "no_route", "message": f"no route for {self.path}"})
        try:
            qp.TemplateStore().write(name, self._body(), must_exist=must_exist)
            self._json(200 if must_exist else 201, {"updated" if must_exist else "added": name})
        except qp.QuickPromptError as exc:
            self._json(HTTP_STATUS.get(exc.code, 400), json.loads(exc.to_json()))

    def do_POST(self):  # noqa: N802
        self._write(must_exist=False)

    def do_PUT(self):  # noqa: N802
        self._write(must_exist=True)

    def do_DELETE(self):  # noqa: N802
        name = self._template_name()
        if name is None:
            return self._json(404, {"error": "no_route", "message": f"no route for {self.path}"})
        try:
            qp.TemplateStore().remove(name)
            self._json(200, {"removed": name})
        except qp.QuickPromptError as exc:
            self._json(HTTP_STATUS.get(exc.code, 400), json.loads(exc.to_json()))


def make_server(host=None, listen_port=None):
    return ThreadingHTTPServer((host or bind(), port() if listen_port is None else listen_port), Handler)


def cmd_serve():
    server = make_server()
    print(f"quick-prompt service listening on {server.server_address[0]}:{server.server_address[1]}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


# ---------------------------------------------------------------------------
# Lifecycle (run by mac-scheduler)
# ---------------------------------------------------------------------------

def healthy(url=None, timeout=1.0):
    url = url or f"http://127.0.0.1:{port()}"
    try:
        with urllib.request.urlopen(f"{url}/health", timeout=timeout) as resp:
            return json.load(resp).get("service") == SERVICE
    except (urllib.error.URLError, OSError, ValueError):
        return False


def cmd_ensure():
    """Idempotent: exit 0 when the service answers, starting it detached first if it does not."""
    if healthy():
        return 0
    log = log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "ab") as out:
        subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "serve"],
            stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True, close_fds=True,
        )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if healthy():
            return 0
        time.sleep(0.25)
    print(json.dumps({"error": "start_failed", "message": f"service did not answer on port {port()}; see {log}"}), file=sys.stderr)
    return 1


def _sched():
    explicit = os.environ.get("SCHED_CLI_PATH")
    if explicit and os.access(explicit, os.X_OK):
        return explicit
    resolver = Path(__file__).resolve().parents[2] / "scheduler" / "scripts" / "sched-path.sh"
    if resolver.is_file():
        result = subprocess.run([str(resolver)], capture_output=True, text=True)
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    found = shutil.which("sched")
    if found:
        return found
    raise RuntimeError("mac-scheduler `sched` CLI not found; install mac-scheduler or set SCHED_CLI_PATH")


def _run(args):
    result = subprocess.run(args, capture_output=True, text=True)
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    return result.returncode


def cmd_register():
    """Register with mac-scheduler: one run at login (reconciler) and a keepalive every 5 minutes."""
    sched = _sched()
    command = f"{shlex.quote(sys.executable)} {shlex.quote(str(Path(__file__).resolve()))} ensure"
    code = _run([sched, "schedule", START_JOB, "--on-startup", "--missed-policy", "catchUpOnce", "--command", command, "--run-now"])
    if code:
        return code
    return _run([sched, "schedule", KEEPALIVE_JOB, "--cron", KEEPALIVE_CRON, "--missed-policy", "skip", "--command", command])


def cmd_unregister():
    sched = _sched()
    codes = [_run([sched, "remove", job]) for job in (START_JOB, KEEPALIVE_JOB)]
    return 0 if all(c == 0 for c in codes) else 1


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    commands = {"serve": cmd_serve, "ensure": cmd_ensure, "register": cmd_register, "unregister": cmd_unregister}
    if len(argv) != 1 or argv[0] not in commands:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        return commands[argv[0]]() or 0
    except RuntimeError as exc:
        print(json.dumps({"error": "service_setup_failed", "message": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
