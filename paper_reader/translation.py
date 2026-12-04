"""Saved services and the translation queue shared by previews and annotations."""

from __future__ import annotations

from collections import deque
from copy import deepcopy
from dataclasses import dataclass
import json

from PySide6.QtCore import QByteArray, QObject, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from .chrome_translation import CHROME_PROFILE_NAME, ChromeTranslations

DEFAULT_PROFILE = {
    "name": "LM Studio",
    "endpoint": "http://localhost:1234",
    "model": "plamo-3-translate-0.8b",
    "apiKey": "",
    "systemPrompt": "[plamo-translate]\ntarget_lang=${langTo}\nform=plain",
    "prompt": "${sourceText}",
    "temperature": 0.0,
    "stream": True,
    "extra": {},
}


def is_chrome(profile):
    return profile.get("provider") == "chrome"


def profile_name(profile, translate):
    return translate(*CHROME_PROFILE_NAME) if is_chrome(profile) else profile["name"]


def request_url(endpoint, models=False):
    url = QUrl(endpoint.strip())
    if not url.isValid() or url.scheme() not in ("http", "https") or not url.host():
        raise ValueError("Invalid translation service URL.")
    path = url.path().rstrip("/")
    if path.endswith("/chat/completions"):
        base = path.removesuffix("/chat/completions")
    else:
        base = path if path.endswith("/v1") else path + "/v1"
    url.setPath(base + ("/models" if models else "/chat/completions"))
    return url


def service_reason(body):
    """The reason an OpenAI-compatible service gave for an HTTP error, or "" when the body has none."""
    try:
        data = json.loads(bytes(body))
    except (TypeError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    error = data.get("error")
    for candidate in (error.get("message") if isinstance(error, dict) else error, data.get("message"), data.get("detail")):
        if isinstance(candidate, str) and candidate.strip():
            return " ".join(candidate.split())[:300]
    return ""


REDIRECT_STATUSES = (301, 302, 303, 307, 308)
MAX_REDIRECTS = 3
DEFAULT_PORTS = {"http": 80, "https": 443}


def same_origin(first, second):
    def origin(url):
        scheme = url.scheme().lower()
        return scheme, url.host().lower(), url.port(DEFAULT_PORTS.get(scheme, -1))
    return origin(first) == origin(second)


def http_error(status, body):
    reason = service_reason(body)
    return f"HTTP {status}: {reason}" if reason else f"HTTP {status}"


def api_request(profile, models=False):
    request = QNetworkRequest(request_url(profile["endpoint"], models))
    request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
    request.setTransferTimeout(15_000 if models else 120_000)
    # Redirects are followed by Translations._start, not by Qt: Qt turns a POST into a body-less GET on
    # 301/302/303, which a chat endpoint rejects. They are followed only within the same origin.
    request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                         QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
    if key := profile["apiKey"].strip():
        request.setRawHeader(QByteArray(b"Authorization"), QByteArray(f"Bearer {key}".encode()))
    return request


def chat_request(profile, source, lang_from="en", lang_to="ja"):
    variables = {"${sourceText}": source, "${langFrom}": lang_from, "${langTo}": lang_to}

    def expand(template):
        # A variable-like string in the source itself must not be expanded.
        import re
        return re.sub(r"\$\{(?:sourceText|langFrom|langTo)\}", lambda m: variables[m[0]], template)

    system = expand(profile["systemPrompt"])
    messages = [{"role": "system", "content": system}] if system else []
    messages.append({"role": "user", "content": expand(profile["prompt"])})
    payload = {"model": profile["model"], "messages": messages,
               "temperature": profile["temperature"], "stream": profile["stream"]} | profile["extra"]
    return api_request(profile), json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")


@dataclass(frozen=True)
class Request:
    profile: dict
    source: str
    lang_from: str
    lang_to: str


@dataclass
class Attempt:
    cancel: object = None


class Job(QObject):
    changed = Signal()

    def __init__(self, manager, request):
        super().__init__()
        self.manager = manager
        self.request = request
        self.state = "waiting"
        self.output = ""
        self.error = ""
        self.needs_setup = False

    def set_state(self, state, output="", error="", *, needs_setup=False):
        self.state, self.output, self.error = state, output, error
        self.needs_setup = needs_setup
        self.changed.emit()

    def cancel(self):
        self.manager.cancel(self)

    def retry(self):
        self.manager.enqueue(self)


class Translations(QObject):
    def __init__(self, parent, limit=2):
        super().__init__(parent)
        self.openai = OpenAITranslations(self)
        self.chrome = ChromeTranslations(self, parent.preferences.directory)
        self.limit = limit
        self.waiting = deque()
        self.active = {}
        self.pumping = False
        self.closed = False

    def create(self, profile, source, settings):
        source_request = Request(deepcopy(profile), source, settings["langFrom"], settings["langTo"])
        return Job(self, source_request)

    def check(self, profile, source, settings, callback):
        if is_chrome(profile):
            return self.chrome.check((settings["langFrom"], settings["langTo"]), callback)
        error = self.openai.validate(profile, source, settings["langFrom"], settings["langTo"])
        callback(error, False)
        return lambda: None

    def enqueue(self, job):
        if self.closed or job in self.active or job in self.waiting:
            return
        self.waiting.append(job)
        job.set_state("waiting")
        self.pump()

    def cancel(self, job):
        if job in self.waiting:
            self.waiting.remove(job)
        attempt = self.active.pop(job, None)
        if attempt is not None and attempt.cancel is not None:
            attempt.cancel()
        job.set_state("canceled")
        self.pump()

    def pump(self):
        if self.closed or self.pumping:
            return
        self.pumping = True
        try:
            while self.waiting and len(self.active) < self.limit:
                chrome_busy = any(is_chrome(job.request.profile) for job in self.active)
                job = next((item for item in self.waiting if not chrome_busy or not is_chrome(item.request.profile)), None)
                if job is None:
                    break
                self.waiting.remove(job)
                self._start(job)
        finally:
            self.pumping = False

    def _start(self, job):
        attempt = self.active[job] = Attempt()
        job.set_state("running")
        if self.active.get(job) is not attempt:
            return

        def progress(output):
            if self.active.get(job) is attempt:
                job.set_state("running", output)

        def done(output, error, needs_setup=False):
            if self.active.get(job) is attempt:
                self.active.pop(job)
                job.set_state("failed" if error else "finished", output, error, needs_setup=needs_setup)
                self.pump()

        backend = self.chrome if is_chrome(job.request.profile) else self.openai
        attempt.cancel = backend.start(job.request, progress, done)
        if self.active.get(job) is not attempt:
            attempt.cancel()

    def models(self, profile, callback):
        return self.openai.models(profile, callback)

    def prepare_chrome(self, pair, language, callback):
        return self.chrome.prepare(pair, language, callback)

    def shutdown(self):
        self.closed = True
        for job in tuple(self.waiting) + tuple(self.active):
            self.cancel(job)
        self.chrome.shutdown()


class OpenAITranslations(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.network = QNetworkAccessManager(self)

    @staticmethod
    def validate(profile, source, lang_from, lang_to):
        try:
            chat_request(profile, source, lang_from, lang_to)
        except (TypeError, ValueError):
            return "Check the translation service URL in Settings."
        return "" if profile["model"].strip() else "Choose a translation model in Settings."

    def models(self, profile, callback):
        """List the service's models. Returns a function that abandons the request without calling back."""
        try:
            reply = self.network.get(api_request(profile, models=True))
        except ValueError as error:
            callback(None, str(error))
            return lambda: None
        abandoned = False

        def done():
            reply.deleteLater()
            if abandoned:
                return
            names = error = None
            try:
                body = bytes(reply.readAll())
                status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
                if status not in (None, 200):
                    raise ValueError(http_error(status, body))
                if reply.error() != QNetworkReply.NetworkError.NoError:
                    raise ValueError(reply.errorString())
                if status != 200:
                    raise ValueError("The service could not list models.")
                items = json.loads(body)["data"]
                names = list(dict.fromkeys(item["id"] for item in items if isinstance(item.get("id"), str)))
            except (AttributeError, KeyError, TypeError, ValueError) as failure:
                error = str(failure)
            callback(names, error)

        def abandon():
            nonlocal abandoned
            abandoned = True
            reply.abort()

        reply.finished.connect(done)
        return abandon

    def start(self, source, progress, done):
        try:
            request, payload = chat_request(source.profile, source.source, source.lang_from, source.lang_to)
        except (TypeError, ValueError) as error:
            done("", str(error))
            return lambda: None

        current = None

        def start_request(request, redirects):
            nonlocal current
            reply = self.network.post(request, QByteArray(payload))
            current = reply
            self._read_reply(reply, request, redirects, lambda: current is reply, start_request, progress, complete)

        def complete(text, error):
            nonlocal current
            current = None
            done(text, error)

        def cancel():
            nonlocal current
            reply, current = current, None
            if reply is not None:
                reply.abort()

        start_request(request, 0)
        return cancel

    @staticmethod
    def _read_reply(reply, request, redirects, is_current, start_request, progress, complete):
        buffer = bytearray()
        chunks = []
        service_error = ""
        streamed = False

        def parse_data(line):
            nonlocal service_error
            if not line.startswith(b"data:") or line[5:].strip() in (b"", b"[DONE]"):
                return
            try:
                packet = json.loads(line[5:])
                if error := packet.get("error"):
                    service_error = error.get("message", str(error)) if isinstance(error, dict) else str(error)
                choices = packet.get("choices") or []
                if choices:
                    item = choices[0]
                    token = item.get("delta", {}).get("content") or item.get("message", {}).get("content") or item.get("text")
                    if isinstance(token, str):
                        chunks.append(token)
            except (AttributeError, IndexError, TypeError, ValueError) as error:
                service_error = str(error)

        def read():
            nonlocal streamed
            if not is_current():
                return
            buffer.extend(bytes(reply.readAll()))
            mime = reply.header(QNetworkRequest.KnownHeaders.ContentTypeHeader)
            if "text/event-stream" not in str(mime).lower() and not buffer.lstrip().startswith(b"data:"):
                return
            streamed = True
            count = len(chunks)
            lines = buffer.split(b"\n")
            buffer[:] = lines.pop()
            for line in lines:
                parse_data(line.strip())
            if len(chunks) != count:
                progress("".join(chunks))

        def done():
            if not is_current():
                reply.deleteLater()
                return
            read()
            if not is_current():
                reply.deleteLater()
                return
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            if status in REDIRECT_STATUSES and redirects < MAX_REDIRECTS:
                # (PySide6 returns None for the typed Location header, so read the raw one.)
                location = bytes(reply.rawHeader("Location")).decode("latin-1").strip()
                target = reply.url().resolved(QUrl(location)) if location else None
                if target is not None and same_origin(target, reply.url()):
                    # Send the same request again, body included, to the new address on the same server.
                    reply.deleteLater()
                    moved = QNetworkRequest(request)
                    moved.setUrl(target)
                    start_request(moved, redirects + 1)
                    return
            if streamed and buffer:
                parse_data(buffer.strip())
            error = service_error
            if reply.error() != QNetworkReply.NetworkError.NoError or status != 200:
                error = error or (reply.errorString() if status is None else http_error(status, buffer))
            if not streamed and not error:
                try:
                    item = json.loads(buffer)["choices"][0]
                    chunks.append(item.get("message", {}).get("content") or item.get("text") or "")
                except (AttributeError, KeyError, IndexError, TypeError, ValueError) as failure:
                    error = str(failure)
            text = "".join(chunk for chunk in chunks if isinstance(chunk, str)).strip()
            reply.deleteLater()
            if not text:
                error = error or "Empty translation."
            complete(text, error)

        reply.readyRead.connect(read)
        reply.finished.connect(done)
