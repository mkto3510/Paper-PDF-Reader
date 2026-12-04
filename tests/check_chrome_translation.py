"""Exercise Chrome's translation transport and the viewer's translation entry points."""

from http.client import HTTPConnection
import json
from multiprocessing import freeze_support
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

import pymupdf
from PySide6.QtWidgets import QApplication

from check_chrome_notes import wait
from paper_reader.application import Application
from paper_reader.chrome_setup_dialog import ChromeSetupDialog
from paper_reader.chrome_translation import (
    Bridge, CHROME_MISSING, CHROME_PROFILE_ID, NEEDS_SETUP, fold_line_breaks, translation_parts,
)
from paper_reader.preferences import Preferences
from paper_reader.settings_dialog import SettingsDialog


def check_transport():
    events = []
    bridge = Bridge(0, lambda *event: events.append(event))
    bridge.new_session("test-session")
    bridge.send({"kind": "check", "id": "job"})
    Thread(target=bridge.serve_forever, kwargs={"poll_interval": .05}, daemon=True).start()

    def post(path, token, data, upsert=None):
        headers = {"Origin": bridge.origin, "Authorization": f"Bearer {token}"}
        if upsert:
            headers.update(upsert)
        with_request = HTTPConnection(bridge.host, timeout=3)
        try:
            with_request.request("POST", path, json.dumps(data), headers)
            response = with_request.getresponse()
            return response.status, response.read()
        finally:
            with_request.close()

    try:
        assert post("/poll", "wrong", {})[0] == 403
        assert post("/poll", "test-session", {}, {"Origin": "http://example.invalid"})[0] == 403
        assert post("/poll", "test-session", {}, {"Host": "example.invalid"})[0] == 403
        status, data = post("/poll", "test-session", {"ack": 0})
        assert status == 200 and json.loads(data) == {"sequence": 1, "commands": [{"kind": "check", "id": "job"}]}
        assert post("/poll", "test-session", {"ack": 0}) == (200, data)
        bridge.cancel("job")
        assert json.loads(post("/poll", "test-session", {"ack": 1})[1]) == {
            "sequence": 2, "commands": [{"kind": "cancel", "id": "job"}]}
        report = {"kind": "result", "id": "job"}
        assert post("/report", "test-session", report)[0] == 200
        assert events == [("test-session", report)]
        bridge.new_session("next-session")
        assert post("/report", "test-session", report)[0] == 403
    finally:
        bridge.shutdown()
        bridge.server_close()


def check_profiles(directory):
    settings = directory / "settings.json"
    settings.write_text(json.dumps({"profiles": {"custom": {"name": "Existing", "model": "custom-model"}},
                                    "activeProfile": "custom"}), encoding="utf-8")
    preferences = Preferences(directory)
    assert preferences.data["activeProfile"] == "custom"
    assert preferences.data["profiles"]["custom"]["model"] == "custom-model"
    chrome = preferences.data["profiles"][CHROME_PROFILE_ID]
    assert chrome["preserveLineBreaks"] is False
    chrome["preserveLineBreaks"] = True
    preferences.save(preferences.data | {"activeProfile": CHROME_PROFILE_ID})
    stored = json.loads(settings.read_text(encoding="utf-8"))
    assert set(stored["profiles"]) == {"custom"}
    reloaded = Preferences(directory).data
    assert reloaded["activeProfile"] == CHROME_PROFILE_ID
    assert reloaded["profiles"][CHROME_PROFILE_ID]["preserveLineBreaks"] is True


def create_pdf(path):
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for line, text in enumerate(("The sensor detected a signal.", "A second reading confirmed it.")):
            page.insert_text((60, 110 + 45 * line), text)
            highlight = page.add_highlight_annot(page.search_for(text))
            highlight.set_info(content=f"Previous comment {line}")
            highlight.update()
        pdf.save(path)


def check_success_event(chrome):
    chrome._open_bridge()
    chrome.mode = "worker"
    chrome.token = "test-connection"
    chrome.bridge.new_session(chrome.token)
    status = []
    chrome.check(("en", "ja"), lambda *event: status.append(event))
    event = {"kind": "result", "id": next(iter(chrome.pending)), "error": ""}
    chrome._received(chrome.token, event)
    assert status == [("", False)]
    chrome._exited()


def check_preparation(chrome):
    def launch(mode, _language):
        chrome.mode = mode
        chrome.token = "preparation-test"
        chrome.bridge.new_session(chrome.token)
        return ""

    with patch.object(chrome, "_launch", side_effect=launch):
        pending = []
        cancel = chrome.prepare(("en", "ja"), "en", lambda *event: pending.append(event))
        assert chrome.bridge.poll(chrome.token, 0)["commands"] == [{"kind": "prepare", "pair": ("en", "ja")}]
        cancel()
        chrome._exited()
        assert pending == [("opening", "")]

        events = []
        chrome.prepare(("en", "fr"), "en", lambda *event: events.append(event))
        assert chrome.bridge.poll(chrome.token, 0)["commands"] == [{"kind": "prepare", "pair": ("en", "fr")}]
        chrome._received(chrome.token, {"kind": "prepare", "state": "ready"})
        chrome._exited()
        assert events == [("opening", ""), ("ready", ""), ("finished", "")]


def check_application(app, directory):
    path = directory / "sample.pdf"
    create_pdf(path)
    control = Application(app, directory)
    settings = control.preferences.data
    settings.update(activeProfile=CHROME_PROFILE_ID, autoSave=False)
    manager = control.documents.translations
    pending = []
    cancellations = []
    ready = False

    def fake_request(kind, pair, callback, payload=None):
        if kind == "check":
            callback({}, "" if ready else NEEDS_SETUP, not ready)
        else:
            pending.append((pair, payload["parts"], callback))
        return lambda: cancellations.append(kind)

    def deliver():
        pair, parts, callback = pending.pop(0)
        assert pair == ("en", "ja")
        callback({"translations": [f"訳 {part}" for part in parts]}, "", False)

    try:
        with patch("paper_reader.chrome_translation.find_chrome", return_value=None):
            failures = []
            manager.chrome.check(("en", "ja"), lambda *result: failures.append(result))
            assert failures == [(CHROME_MISSING, False)]
        check_success_event(manager.chrome)
        check_preparation(manager.chrome)
        with patch.object(manager.chrome, "_worker_request", side_effect=fake_request):
            window = control.new_window()
            window.open_paths([str(path)])
            wait(lambda: window.pane and len(window.pane.document.annotations.get(0, {})) == 2, "PDF did not load")
            pane = window.pane
            doc = pane.document
            original = list(doc.annotations[0])
            pane.view.select_all()
            pane.translate_to_note()
            wait(lambda: any(isinstance(child, ChromeSetupDialog) and child.isVisible()
                             for child in pane.findChildren(ChromeSetupDialog)), "Missing annotation prep prompt")
            assert len(doc.annotations[0]) == 2 and not doc.jobs and not pending
            next(child for child in pane.findChildren(ChromeSetupDialog) if child.isVisible()).reject()

            pane.translate_selection()
            wait(lambda: pane.annotation_dialog is not None, "Translation preview did not open")
            preview = pane.annotation_dialog
            preview.source.setPlainText("Alpha\n\nBeta")
            preview.preview()
            assert preview.job.needs_setup and preview.prepare_button.isVisible() and not pending
            ready = True
            preview.preview()
            assert pending[0][1] == ["Alpha Beta"]
            deliver()
            assert preview.output.toPlainText() == "訳 Alpha Beta"

            options = SettingsDialog(window)
            options.select_profile(CHROME_PROFILE_ID)
            options.preserve_line_breaks.setChecked(True)
            options.commit()
            assert control.preferences.data["profiles"][CHROME_PROFILE_ID]["preserveLineBreaks"]
            assert Preferences(directory).data["profiles"][CHROME_PROFILE_ID]["preserveLineBreaks"]
            preview.preview()
            assert pending[0][1] == ["Alpha", "Beta"]
            deliver()
            assert preview.output.toPlainText() == "訳 Alpha\n\n訳 Beta"
            preview.dismiss()

            pane.view.select_all()
            pane.translate_to_note()
            wait(lambda: pending, "Selection did not reach Chrome")
            wait(lambda: len(doc.annotations[0]) > len(original), "New highlight did not reach the annotation list")
            deliver()
            wait(lambda: any(note["comment"].startswith("訳 ") for note in doc.annotations[0].values()),
                 "Chrome output did not reach the new annotation")

            targets = original
            pane.translate_notes(targets)
            wait(lambda: len(pending) == 1 and len(doc.jobs) == 2, "Expected one active and one queued Chrome job")
            jobs = tuple(doc.jobs.values())
            active = next(job for job in jobs if job.state == "running")
            active.cancel()
            assert cancellations[-1] == "translate" and len(pending) == 2
            deliver()
            deliver()
            wait(lambda: not doc.jobs and any(doc.get_note(key)["comment"].startswith("訳 ") for key in targets),
                 "Batch translation did not finish")
            comments = [doc.get_note(key)["comment"] for key in targets]
            assert sum(comment.startswith("訳 ") for comment in comments) == 1
            assert sum(comment.startswith("Previous comment") for comment in comments) == 1
    finally:
        control.shutdown()


def main():
    assert fold_line_breaks("Alpha \r\n \r\n  Beta") == "Alpha Beta"
    assert fold_line_breaks("日本語\nの本文と\r\n中文") == "日本語の本文と中文"
    assert fold_line_breaks("Alpha\n中文\rBeta") == "Alpha 中文 Beta"
    assert translation_parts("Alpha\r\n\r\nBeta\r\n", True) == ["Alpha", "", "Beta", ""]
    check_transport()
    app = QApplication([])
    with TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        check_profiles(root)
        (root / "settings.json").unlink()
        check_application(app, root)
    print("PASS Chrome profiles, loopback authorization, preparation prompts, line breaks, preview, annotations and cancellation")


if __name__ == "__main__":
    freeze_support()
    main()
