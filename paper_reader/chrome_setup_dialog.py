"""Guide the user from the viewer to Chrome's language pack preparation page."""

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout


class ChromeSetupDialog(QDialog):
    prepared = Signal()

    def __init__(self, parent, preferences, translations, pair, *, start=False):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.preferences = preferences
        self.translations = translations
        self.pair = pair
        self.cancel_preparation = None
        t = preferences.tr_text
        self.setWindowTitle(t("Chrome 翻訳の準備", "Prepare Chrome translation"))
        layout = QVBoxLayout(self)
        self.status = QLabel(t("この言語の組み合わせで Chrome 翻訳を準備してください。",
                               "Prepare Chrome translation for this language pair."))
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        pair_label = QLabel(f"{pair[0]} → {pair[1]}")
        pair_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(pair_label)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox()
        self.start = buttons.addButton(t("準備する", "Prepare"), QDialogButtonBox.ButtonRole.ActionRole)
        self.close_button = buttons.addButton(t("閉じる", "Close"), QDialogButtonBox.ButtonRole.RejectRole)
        self.start.clicked.connect(self.prepare)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.finished.connect(self.stop)
        if start:
            QTimer.singleShot(0, self, self.prepare)

    def prepare(self):
        if self.cancel_preparation is None:
            cancel = self.translations.prepare_chrome(self.pair, self.preferences.data["language"], self.update_status)
            if not self.start.isEnabled():
                self.cancel_preparation = cancel

    def update_status(self, state, error):
        t = self.preferences.tr_text
        labels = {
            "opening": t("Chrome の準備画面を開いています…", "Opening the Chrome setup page…"),
            "waiting": t("Chrome の画面で「言語パックを準備」を押してください。",
                         "Click Prepare language pack in Chrome."),
            "downloading": t("準備の進み具合は Chrome の画面で確認できます。",
                             "You can follow the progress in Chrome."),
            "ready": t("準備ができました。Chrome の準備画面を閉じてください。",
                       "Translation is ready. Close the Chrome setup window."),
            "finished": t("準備ができました。この画面を閉じて、もう一度翻訳を実行してください。",
                          "Translation is ready. Close this dialog and run the translation again."),
        }
        self.status.setText(self.preferences.localize(error) if error else labels[state])
        terminal = state in ("finished", "failed")
        self.start.setEnabled(state == "failed")
        self.close_button.setText(t("閉じる", "Close") if terminal else t("中止", "Cancel"))
        if terminal:
            self.cancel_preparation = None
        if state == "finished":
            self.prepared.emit()

    def stop(self):
        cancel, self.cancel_preparation = self.cancel_preparation, None
        if cancel:
            cancel()
