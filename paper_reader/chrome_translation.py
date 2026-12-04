"""Run Chrome's Translator API through an authenticated, loopback-only page."""

from collections import deque
from dataclasses import dataclass
from functools import partial
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
from secrets import token_urlsafe
from threading import Lock, Thread
from uuid import uuid4

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from .paths import write_json


CHROME_PROFILE_ID = "chrome-local"
CHROME_PROFILE_NAME = ("Chrome（端末内）", "Chrome (on-device)")
NEEDS_SETUP = "Prepare Chrome translation for this language pair."
CHROME_MISSING = "Install Google Chrome to use on-device translation."
API_MISSING = "This version of Chrome does not provide on-device translation. Update Chrome to use it."
UNAVAILABLE = "Chrome translation is unavailable for this language pair or device. Check the languages and Chrome settings."
INVALID_PAIR = "Enter valid Chrome translation language codes, such as en and ja."
CHROME_START_FAILED = "Could not start the Chrome translation browser."
CHROME_EXITED = "The Chrome translation browser closed. Try again."
CHROME_BUSY = "Finish the current Chrome preparation or translation first."
BRIDGE_FAILED = "Could not open the local Chrome translation page."
CHROME_TIMEOUT = "The Chrome translation request timed out. Try again."
SETUP_CLOSED = "Chrome preparation closed before it was complete."
SETUP_FAILED = "Chrome could not prepare this language pair. Check your internet connection and try again."
TRANSLATION_FAILED = "Chrome could not translate this text. Try again."

ERRORS = {
    "setup_required": NEEDS_SETUP,
    "api_missing": API_MISSING,
    "unavailable": UNAVAILABLE,
    "invalid_pair": INVALID_PAIR,
    "setup_failed": SETUP_FAILED,
    "translation_failed": TRANSLATION_FAILED,
}

LINE_BREAK = re.compile(r"[^\S\r\n]*(?:\r\n?|\n)(?:[^\S\r\n]*(?:\r\n?|\n))*[^\S\r\n]*")
CJK = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\u3400-\u9fff\uf900-\ufaff\uff66-\uff9f\U00020000-\U000323af]")
ASSETS = Path(__file__).with_name("chrome_translation_page")
MAX_MESSAGE_BYTES = 64 * 1024 * 1024


def fold_line_breaks(source):
    def separator(match):
        left, right = match.span()
        if left == 0 or right == len(source):
            return ""
        return "" if CJK.fullmatch(source[left - 1]) and CJK.fullmatch(source[right]) else " "

    return LINE_BREAK.sub(separator, source).strip()


def translation_parts(source, preserve):
    if preserve:
        return source.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return [fold_line_breaks(source)]


def find_chrome():
    if os.name != "nt":
        return None
    import winreg

    key_name = r"Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(root, key_name, 0, winreg.KEY_READ | view) as key:
                    path = Path(os.path.expandvars(winreg.QueryValueEx(key, "")[0].strip('"')))
                if path.is_absolute() and path.is_file():
                    return path
            except (OSError, TypeError, AttributeError):
                continue
    for folder in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if base := os.environ.get(folder):
            path = Path(base, "Google", "Chrome", "Application", "chrome.exe")
            if path.is_file():
                return path
    return None


class BridgeHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(4)
        super().setup()

    def log_message(self, *_):
        pass

    def do_GET(self):
        asset = self.server.assets.get(self.path)
        if self.headers.get("Host") != self.server.host or asset is None:
            self.reply(404)
            return
        body, content_type = asset
        self.reply(200, body, content_type)

    def do_POST(self):
        server = self.server
        token = self.headers.get("Authorization", "").encode("latin-1")
        if self.path != "/poll" and self.path != "/report":
            self.reply(404)
            return
        with server.lock:
            current = server.token
        allowed = (self.headers.get("Host") == server.host and self.headers.get("Origin") == server.origin
                   and current and compare_digest(token, b"Bearer " + current.encode("ascii")))
        try:
            length = int(self.headers.get("Content-Length", ""))
            if not allowed:
                # Drain small denied requests so Windows does not reset the connection before the reply arrives.
                if 0 < length <= 4096:
                    self.rfile.read(length)
                self.reply(403)
                return
            if not 0 < length <= MAX_MESSAGE_BYTES:
                raise ValueError("Invalid message length")
            event = json.loads(self.rfile.read(length))
            if not isinstance(event, dict):
                raise ValueError("Invalid event")
        except (OSError, ValueError):
            self.reply(400)
            return
        if self.path == "/poll":
            batch = server.poll(current, event.get("ack"))
            if batch is None:
                self.reply(403)
            else:
                self.reply(200, json.dumps(batch, ensure_ascii=True).encode("ascii"))
            return
        server.report(current, event)
        self.reply(200, b"{}")

    def reply(self, status, body=b"", content_type="application/json"):
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; connect-src 'self'; "
                             "style-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass  # A browser can close a connection while stopping.


class Bridge(ThreadingHTTPServer):
    def __init__(self, port, report):
        self.report = report
        self.token = ""
        self.lock = Lock()
        self.commands = deque()
        self.sequence = 0
        self.delivering = []
        self.assets = {
            url: ((ASSETS / name).read_bytes(), content_type)
            for url, name, content_type in (
                ("/", "index.html", "text/html; charset=utf-8"),
                ("/page.js", "page.js", "text/javascript; charset=utf-8"),
                ("/page.css", "page.css", "text/css; charset=utf-8"),
            )
        }
        super().__init__(("127.0.0.1", port), BridgeHandler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = f"http://{self.host}"

    def new_session(self, token):
        with self.lock:
            self.token = token
            self.commands.clear()
            self.sequence = 0
            self.delivering = []

    def poll(self, token, ack):
        with self.lock:
            if token != self.token:
                return None
            if ack == self.sequence:
                self.delivering = list(self.commands)
                self.commands.clear()
                if self.delivering:
                    self.sequence += 1
            return {"sequence": self.sequence, "commands": self.delivering}

    def send(self, command):
        with self.lock:
            self.commands.append(command)

    def cancel(self, identifier):
        with self.lock:
            for command in self.commands:
                if command.get("id") == identifier:
                    self.commands.remove(command)
                    return
            self.commands.append({"kind": "cancel", "id": identifier})


@dataclass
class Preparation:
    pair: tuple
    language: str
    notify: object
    success: bool = False
    error: str = ""


class ChromeTranslations(QObject):
    report = Signal(str, object)

    def __init__(self, parent, directory):
        super().__init__(parent)
        self.directory = directory / "chrome-translation"
        self.bridge = None
        self.token = ""
        self.mode = None
        self.pending = {}
        self.preparation = None
        self.stopping = False
        self.closed = False
        self.process = QProcess(self)
        self.process.setStandardOutputFile(QProcess.nullDevice())
        self.process.setStandardErrorFile(QProcess.nullDevice())
        self.process.finished.connect(self._exited)
        self.process.errorOccurred.connect(self._process_error)
        self.report.connect(self._received)
        self.stop_timer = QTimer(self, singleShot=True, interval=3000)
        self.stop_timer.timeout.connect(self._force_stop)
        self.setup_timer = QTimer(self, singleShot=True, interval=15000)
        self.setup_timer.timeout.connect(self._setup_timeout)

    def _open_bridge(self):
        if self.bridge:
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        config = self.directory / "bridge.json"
        try:
            port = json.loads(config.read_text(encoding="utf-8"))["port"]
            if type(port) is not int or not 1024 <= port <= 65535:
                port = 0
        except (OSError, ValueError, KeyError, TypeError):
            port = 0
        try:
            bridge = Bridge(port, self.report.emit)
        except OSError:
            if not port:
                raise
            bridge = Bridge(0, self.report.emit)
        try:
            if port != bridge.server_port:
                write_json(config, {"port": bridge.server_port})
            Thread(target=bridge.serve_forever, kwargs={"poll_interval": .1}, daemon=True).start()
        except BaseException:
            bridge.server_close()
            raise
        self.bridge = bridge

    def _launch(self, mode, language="en"):
        chrome = find_chrome()
        if chrome is None:
            return CHROME_MISSING
        try:
            self._open_bridge()
        except OSError:
            return BRIDGE_FAILED
        self.token = token_urlsafe(32)
        self.bridge.new_session(self.token)
        self.mode = mode
        locale = "ja" if language == "ja" else "en"
        url = f"{self.bridge.origin}/#{self.token}/{locale}"
        arguments = ["--no-first-run", "--no-default-browser-check", "--disable-background-mode",
                     f"--user-data-dir={self.directory / 'profile'}"]
        # Chrome's app window can leave the language pack download pending on Windows.
        arguments += ["--new-window" if mode == "setup" else "--headless", url]
        self.process.start(str(chrome), arguments)
        return ""

    def _worker_request(self, kind, pair, callback, payload=None):
        if self.closed or self.preparation or self.stopping or self.mode == "setup":
            callback({}, CHROME_BUSY, False)
            return lambda: None
        if self.mode is None and (error := self._launch("worker")):
            callback({}, error, False)
            return lambda: None
        identifier = uuid4().hex
        timer = QTimer(self, singleShot=True, interval=120000 if kind == "translate" else 15000)
        timer.timeout.connect(partial(self._timed_out, identifier))
        self.pending[identifier] = (callback, timer)
        timer.start()
        self.bridge.send({"kind": kind, "id": identifier, "pair": pair, **(payload or {})})
        return partial(self._cancel_request, identifier)

    def check(self, pair, callback):
        return self._worker_request("check", pair, lambda _, error, setup: callback(error, setup))

    def start(self, request, progress, done):
        parts = translation_parts(request.source, request.profile.get("preserveLineBreaks", False))
        indices = [index for index, part in enumerate(parts) if part.strip()]
        if not indices:
            done("", "Empty translation.", False)
            return lambda: None

        def translated(event, error, setup):
            if not error:
                result = event.get("translations")
                if (not isinstance(result, list) or len(result) != len(indices)
                        or any(not isinstance(item, str) or not item.strip() for item in result)):
                    error = TRANSLATION_FAILED
                else:
                    for index, item in zip(indices, result, strict=True):
                        parts[index] = fold_line_breaks(item)
            done("" if error else "\n".join(parts), error, setup)

        pair = request.lang_from, request.lang_to
        return self._worker_request("translate", pair, translated, {"parts": [parts[i] for i in indices]})

    def _take(self, identifier):
        entry = self.pending.pop(identifier, None)
        if entry is not None:
            callback, timer = entry
            timer.stop()
            timer.deleteLater()
            return callback

    def _cancel_request(self, identifier):
        if self._take(identifier):
            self.bridge.cancel(identifier)

    def _timed_out(self, identifier):
        if callback := self._take(identifier):
            self.bridge.cancel(identifier)
            callback({}, CHROME_TIMEOUT, False)

    def prepare(self, pair, language, notify):
        if self.closed or self.preparation or self.pending or self.stopping:
            notify("failed", CHROME_BUSY)
            return lambda: None
        preparation = self.preparation = Preparation(pair, language, notify)
        notify("opening", "")
        if self.mode == "worker":
            self._stop_process()
        else:
            self._launch_setup()
        return partial(self._cancel_preparation, preparation)

    def _launch_setup(self):
        preparation = self.preparation
        if error := self._launch("setup", preparation.language):
            self._finish_preparation("failed", error)
            return
        self.setup_timer.start()
        self.bridge.send({"kind": "prepare", "pair": preparation.pair})

    def _setup_timeout(self):
        self._stop_process()
        self._finish_preparation("failed", CHROME_TIMEOUT)

    def _cancel_preparation(self, preparation):
        if self.preparation is preparation:
            self.preparation = None
            self.setup_timer.stop()
            if self.mode == "setup":
                self._stop_process()

    def _finish_preparation(self, state, error):
        self.setup_timer.stop()
        preparation, self.preparation = self.preparation, None
        if preparation:
            preparation.notify(state, error)

    def _received(self, token, event):
        if token != self.token or self.closed:
            return
        kind = event.get("kind")
        reason = event.get("error")
        error = ERRORS.get(reason, TRANSLATION_FAILED) if isinstance(reason, str) and reason else ""
        if self.mode == "setup" and kind == "prepare" and self.preparation:
            self.setup_timer.stop()
            state = event.get("state")
            if state in ("waiting", "downloading", "ready", "error") and not self.preparation.success:
                self.preparation.error = error
                self.preparation.success = state == "ready"
                self.preparation.notify(state, error)
        elif self.mode == "worker" and kind == "result":
            identifier = event.get("id")
            if isinstance(identifier, str) and (callback := self._take(identifier)):
                callback(event, error, reason == "setup_required")

    def _stop_process(self):
        if self.mode and not self.stopping:
            self.stopping = True
            self.bridge.send({"kind": "close"})
            self.stop_timer.start()

    def _force_stop(self):
        if self.stopping:
            self.process.kill()

    def _process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self._ended(CHROME_START_FAILED)

    def _exited(self, *_):
        self._ended(CHROME_EXITED)

    def _ended(self, error):
        mode, self.mode = self.mode, None
        self.stopping = False
        self.stop_timer.stop()
        self.token = ""
        if self.bridge:
            self.bridge.new_session("")
        if self.closed:
            return
        for identifier in tuple(self.pending):
            if callback := self._take(identifier):
                callback({}, error, False)
        if self.preparation:
            if mode == "worker":
                self._launch_setup()
            elif self.preparation.success:
                self._finish_preparation("finished", "")
            else:
                failure = CHROME_START_FAILED if error == CHROME_START_FAILED else self.preparation.error or SETUP_CLOSED
                self._finish_preparation("failed", failure)

    def shutdown(self):
        if self.closed:
            return
        self.closed = True
        self.preparation = None
        self.setup_timer.stop()
        self.stop_timer.stop()
        for identifier in tuple(self.pending):
            self._cancel_request(identifier)
        if self.mode and self.process.state() != QProcess.ProcessState.NotRunning:
            self._stop_process()
            if not self.process.waitForFinished(1500):
                self.process.kill()
                self.process.waitForFinished(1000)
        if self.bridge:
            self.bridge.shutdown()
            self.bridge.server_close()
            self.bridge = None
