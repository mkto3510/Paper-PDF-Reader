"""Fixed error messages that cross module or process boundaries as plain text, in both display languages.

The PDF worker process and the translation service raise errors without knowing the display language,
so each fixed message is written once here as a (Japanese, English) pair and converted when it is shown.
Messages that depend on the run (a server's reply, an operating-system error) are shown as they are.
"""

from .chrome_translation import (
    API_MISSING, BRIDGE_FAILED, CHROME_BUSY, CHROME_EXITED, CHROME_MISSING, CHROME_START_FAILED,
    CHROME_TIMEOUT, INVALID_PAIR, NEEDS_SETUP, SETUP_CLOSED, SETUP_FAILED, TRANSLATION_FAILED, UNAVAILABLE,
)

PAIRS = (
    ("ページのある PDF を指定してください。", "Select a PDF containing pages."),
    ("注釈が見つかりません。", "Annotation not found."),
    ("別のアプリで PDF が変更されました。名前を付けて保存してください。",
     "Another application changed the PDF. Save a copy."),
    ("PDF を開けませんでした。", "Could not open the PDF."),
    ("PDF を開いている間に内容が変わりました。", "PDF changed while it was being opened."),
    ("PDF 処理を終了しました。", "PDF processing has stopped."),
    ("PDF 処理が途中で終了しました。アプリを開き直してください。",
     "PDF processing stopped unexpectedly. Restart the app."),
    ("翻訳サービスの URL が正しくありません。", "Invalid translation service URL."),
    ("設定で翻訳サービスの接続先を確認してください。", "Check the translation service URL in Settings."),
    ("設定で翻訳モデルを選んでください。", "Choose a translation model in Settings."),
    ("サービスからモデル一覧を取得できませんでした。", "The service could not list models."),
    ("訳文が空でした。", "Empty translation."),
    ("この言語の組み合わせで Chrome 翻訳を準備してください。", NEEDS_SETUP),
    ("端末内翻訳を使うには、Google Chrome をインストールしてください。", CHROME_MISSING),
    ("この Chrome では端末内翻訳を利用できません。Chrome を更新してください。", API_MISSING),
    ("この言語の組み合わせまたは端末では翻訳を利用できません。言語と Chrome の設定を確認してください。", UNAVAILABLE),
    ("Chrome 翻訳の言語は en や ja などの言語コードで指定してください。", INVALID_PAIR),
    ("翻訳用の Chrome を起動できませんでした。", CHROME_START_FAILED),
    ("翻訳用の Chrome が閉じました。もう一度実行してください。", CHROME_EXITED),
    ("Chrome で実行中の準備や翻訳が終わってから、もう一度実行してください。", CHROME_BUSY),
    ("Chrome 翻訳用のローカルページを開けませんでした。", BRIDGE_FAILED),
    ("Chrome 翻訳の制限時間を超えました。もう一度実行してください。", CHROME_TIMEOUT),
    ("準備が完了する前に Chrome の画面が閉じました。", SETUP_CLOSED),
    ("Chrome で言語パックを準備できませんでした。インターネット接続を確認して、もう一度お試しください。", SETUP_FAILED),
    ("Chrome で翻訳できませんでした。もう一度実行してください。", TRANSLATION_FAILED),
    ("Chrome 翻訳の準備ができました。翻訳を再試行してください。", "Chrome translation is ready. Retry the translation."),
    ("文書のプロパティを読み取れませんでした。", "Could not read document properties."),
)

TO_ENGLISH = dict(PAIRS)
TO_JAPANESE = {english: japanese for japanese, english in PAIRS}


def localize(language, message):
    """The message in the display language, or unchanged when it is not a known fixed message."""
    if not isinstance(message, str):
        return message
    table = TO_ENGLISH if language == "en" else TO_JAPANESE
    return table.get(message, message)
