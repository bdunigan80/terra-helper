"""Local graphical interface for the Terraform wizard."""

import json
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files

from .common import WizardError, prompt_handler
from .wizard import PLATFORMS, format_configuration


class Cancelled(Exception):
    pass


class Session:
    def __init__(self):
        self.condition = threading.Condition()
        self.state = {"kind": "start", "options": list(PLATFORMS)}
        self.answer = None
        self.sequence = 0
        self.cancelled = False

    def ask(self, kind, label, options=None, *, help_text=None):
        with self.condition:
            self.sequence += 1
            self.state = {"kind": kind, "label": label, "options": options, "id": self.sequence}
            if help_text:
                self.state["help_text"] = help_text
            self.condition.wait_for(lambda: self.answer is not None or self.cancelled)
            if self.cancelled:
                self.cancelled = False
                raise Cancelled
            answer, self.answer = self.answer, None
            return answer

    def run(self, platform):
        context = prompt_handler.set(self.ask)
        try:
            result = format_configuration(PLATFORMS[platform]())
            state = {"kind": "result", "configuration": result}
        except Cancelled:
            state = {"kind": "start", "options": list(PLATFORMS)}
        except (WizardError, OSError, ValueError) as exc:
            state = {"kind": "error", "label": str(exc)}
        except Exception:
            state = {"kind": "error", "label": "Discovery failed unexpectedly. Check the platform connection and try again."}
        finally:
            prompt_handler.reset(context)
        with self.condition:
            self.state = state

    def submit(self, payload):
        with self.condition:
            kind = self.state["kind"]
            if payload.get("action") == "reset" and kind in ("error", "result"):
                self.state = {"kind": "start", "options": list(PLATFORMS)}
                return True
            value = payload.get("value")
            if kind == "start" and isinstance(value, str) and value in PLATFORMS:
                self.state = {"kind": "busy"}
                threading.Thread(target=self.run, args=(value,), daemon=True).start()
                return True
            if payload.get("id") != self.state.get("id"):
                return False
            if "id" in self.state and payload.get("action") == "cancel":
                self.cancelled = True
                self.state = {"kind": "busy"}
                self.condition.notify()
                return True
            if kind == "choice":
                valid = type(value) is int and 0 <= value < len(self.state["options"])
            elif kind == "inventory":
                groups = self.state["options"]
                valid = isinstance(value, list) and len(value) == len(groups) and all(
                    type(index) is int and 0 <= index < len(group["options"])
                    for index, group in zip(value, groups)
                )
            elif kind == "confirm":
                valid = type(value) is bool
            elif kind in ("text", "secret", "visible_secret", "optional"):
                valid = isinstance(value, str) and (kind == "optional" or bool(value.strip()))
            else:
                return False
            if not valid:
                return False
            self.answer = value
            self.state = {"kind": "busy"}
            self.condition.notify()
            return True


def handler_for(session, token):
    prefix = "/" + token + "/"
    assets = {
        "": ("index.html", "text/html; charset=utf-8"),
        "style.css": ("style.css", "text/css; charset=utf-8"),
        "wizard.js": ("wizard.js", "text/javascript; charset=utf-8"),
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body=b"", content_type="text/plain"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def local_host(self):
            return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

        def do_GET(self):
            if not self.local_host() or not self.path.startswith(prefix):
                return self.reply(404)
            route = self.path[len(prefix):]
            if route == "state":
                with session.condition:
                    body = json.dumps(session.state).encode()
                return self.reply(200, body, "application/json")
            if route in assets:
                name, content_type = assets[route]
                return self.reply(200, files("terra_helper").joinpath("web", name).read_bytes(), content_type)
            self.reply(404)

        def do_POST(self):
            origin = f"http://127.0.0.1:{self.server.server_port}"
            if not self.local_host() or self.path != prefix + "submit" or self.headers.get("Origin") != origin:
                return self.reply(403)
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= 16384 or self.headers.get_content_type() != "application/json":
                    return self.reply(400)
                payload = json.loads(self.rfile.read(size))
            except (ValueError, UnicodeError):
                return self.reply(400)
            if not isinstance(payload, dict) or not session.submit(payload):
                return self.reply(409)
            self.reply(204)

    return Handler


def main():
    token = secrets.token_urlsafe(24)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler_for(Session(), token)) as server:
        url = f"http://127.0.0.1:{server.server_port}/{token}/"
        print(f"Terra Helper is running at {url}\nPress Ctrl+C to quit.", flush=True)
        webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
