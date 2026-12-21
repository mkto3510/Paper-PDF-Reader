"""Check Markdown export (PyMuPDF4LLM, no layout model)."""

from multiprocessing import freeze_support
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import pymupdf as mu

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paper_reader.markdown_export import parse_pages
from paper_reader.pdf import PdfEngine

BODY = "The quick brown fox jumps over the lazy dog."
# (text, size, page) of each heading and the 0-based page it sits on.
HEADINGS = [("1 Introduction", 16, 0), ("1.1 Background", 13, 0), ("2 Methods", 16, 1), ("2.1 Data", 13, 1),
            ("2.2 Model", 13, 1), ("3 Results", 16, 2), ("3.1 Summary", 13, 2)]


def build(path, bookmarks=False):
    """Three pages: a two-line title, running header, page-number footer, two heading levels, body and a caption."""
    positions = {}
    with mu.open() as pdf:
        for number in range(3):
            page = pdf.new_page(width=420, height=595)
            page.insert_text((72, 30), "Journal Header", fontsize=9)
            page.insert_text((200, 575), f"- {number + 1} -", fontsize=9)
            y = 90
            if number == 0:
                page.insert_text((72, 70), "A Synthetic Study of", fontsize=24, fontname="hebo")
                page.insert_text((72, 98), "Many Different Things", fontsize=24, fontname="hebo")
                y = 140
            for text, size, home in HEADINGS:
                if home != number:
                    continue
                page.insert_text((72, y), text, fontsize=size, fontname="hebo")
                positions[text] = (72, y)
                y += 28
                for _ in range(4):
                    page.insert_text((72, y), BODY, fontsize=10)
                    y += 14
                y += 10
            page.insert_text((72, y), f"Figure {number + 1}: A caption of the page.", fontsize=10, fontname="hebo")
        if bookmarks:
            pdf.set_toc([(1, "Marked intro", 1)])
        pdf.save(path)
    return positions


def main():
    with TemporaryDirectory() as directory:
        path = str(Path(directory, "plain.pdf"))
        build(path)
        engine = PdfEngine(directory)
        info = engine.open(path, "")
        assert info["outline"] == [], "A PDF without bookmarks has an empty outline."

        # Markdown: headings by size, body text, no image files, one string.
        text = engine.markdown_pages([0, 1, 2])
        assert isinstance(text, str)
        text = text.replace("**", "")  # bold headings keep their emphasis marks
        assert "## 1 Introduction" in text and "### 1.1 Background" in text, text
        assert "## 3 Results" in text and "### 3.1 Summary" in text, text
        assert BODY in text and "![" not in text and "data:image" not in text
        assert not list(Path(directory).glob("*.png"))
        second = engine.markdown_pages([1]).replace("**", "")
        assert "2 Methods" in second and "1 Introduction" not in second and "3 Results" not in second, second
        # Pages given in chunks agree with one call, because header levels come from the whole document.
        chunked = "\n".join(engine.markdown_pages([index]) for index in range(3)).replace("**", "")
        assert "## 2 Methods" in chunked and "### 2.2 Model" in chunked, chunked

        # The file is UTF-8 and replaces an old one; a failure leaves the old one and no stray file.
        target = Path(directory, "out.md")
        target.write_text("old", encoding="utf-8")
        engine.write_markdown("# 日本語の題\n本文\n", str(target))
        assert target.read_bytes() == "# 日本語の題\n本文\n".encode("utf-8")
        engine._replace_saved_file = lambda *args: (_ for _ in ()).throw(PermissionError("locked"))
        try:
            engine.write_markdown("new", str(target))
        except PermissionError:
            pass
        else:
            raise AssertionError("A failed replacement must raise.")
        del engine._replace_saved_file
        assert target.read_bytes() == "# 日本語の題\n本文\n".encode("utf-8")
        assert sorted(item.name for item in Path(directory).glob("*.md")) == ["out.md"]
        assert parse_pages("", 5) == [0, 1, 2, 3, 4]
        assert parse_pages("1-2, 4", 5) == [0, 1, 3] and parse_pages("4-", 5) == [3, 4] and parse_pages("3", 5) == [2]
        for bad in ("0", "6", "3-2", "a", "1-9"):
            try:
                parse_pages(bad, 5)
            except ValueError:
                continue
            raise AssertionError(bad)

        engine.close()
        print("PASS markdown export on a synthetic paper")

        # A PDF with bookmarks keeps them, and offers no guess.
        marked = str(Path(directory, "marked.pdf"))
        build(marked, bookmarks=True)
        engine = PdfEngine(directory)
        assert [item[:3] for item in engine.open(marked, "")["outline"]] == [(1, "Marked intro", 1)]
        engine.close()

        gui(directory, path, marked)


def gui(directory, plain, marked):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from paper_reader.application import Application

    app = QApplication([])
    failures = []
    sys.excepthook = lambda kind, error, trace: failures.append(error)

    def wait(predicate, description):
        for _ in range(300):
            if failures:
                raise failures[0]
            if predicate():
                return
            QTest.qWait(30)
        raise AssertionError(description)

    root = Path(directory, "settings")
    root.mkdir()
    controller = Application(app, root)
    try:
        window = controller.new_window()
        window.open_paths([plain, marked])
        wait(lambda: window.tabs.count() == 2 and window.pane and window.pane.document.info, "Documents did not open")
        panes = [window.tabs.widget(index) for index in range(2)]
        by_name = {pane.document.path.name: pane for pane in panes}
        wait(lambda: all(pane.document.info for pane in panes), "Documents did not load")
        marked_pane, pane = by_name["marked.pdf"], by_name["plain.pdf"]
        window.tabs.setCurrentWidget(marked_pane)
        assert marked_pane.outline.topLevelItemCount() == 1
        assert marked_pane.outline.topLevelItem(0).text(0) == "Marked intro"
        assert "export_markdown" in window.menus.actions and window.menus.actions["export_markdown"][0].isEnabled()

        window.tabs.setCurrentWidget(pane)
        assert pane.outline.topLevelItemCount() == 0, "A PDF without bookmarks has an empty outline."

        # Export through the window's request chain.
        from paper_reader.markdown_export import MarkdownExport

        destination = Path(directory, "export.md")
        MarkdownExport(window, pane.document, [0, 1, 2], str(destination)).start()
        wait(lambda: destination.exists(), "The Markdown file was not written")
        content = destination.read_text(encoding="utf-8").replace("**", "")
        assert "## 2 Methods" in content and BODY in content
        assert sorted(item.name for item in Path(directory).glob("*.md")) == ["export.md", "out.md"]
        print("PASS bookmarked PDF, empty outline, export chain")
    finally:
        controller.shutdown()


if __name__ == "__main__":
    freeze_support()
    import traceback
    try:
        main()
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
