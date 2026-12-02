"""Regression checks for model-driven exclusions and the repair of the PDF's own order."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pymupdf as mu

from paper_reader.analysis_rules import DEFAULT_RULES, MODEL_KINDS
from paper_reader.doclayout import LABELS, Region, _page_regions
from paper_reader.pdf import PdfEngine
from paper_reader.preferences import load_preferences
from paper_reader.selection import Glyph, Line, join_selections, reading_order


def line(text, x, y, width, kind=""):
    box = (x, y, x + width, y + 10)
    return Line((Glyph(text, box, ()),), box, 10, True, 0, kind)


def check_column_repair():
    """The PDF's order is kept unless it crosses between columns again and again; then it goes column by column."""
    columns = [[line(f"{name}{row}", x, 100 + row * 17, 145) for row in range(5)]
               for name, x in (("A", 35), ("B", 220), ("C", 420))]
    columns[0][2] = line("Short line in the left column", 35, 134, 48)
    flattened = tuple(item for column in columns for item in column)
    for count in (2, 3):
        native = tuple(item for column in columns[:count] for item in column)
        mixed = tuple(item for row in zip(*columns[:count]) for item in row)
        assert reading_order(native, 600) == native
        assert reading_order(mixed, 600) == native
    title = line("A full-width heading between the column groups", 40, 220, 520)
    lower = [[line(f"second {name}{row}", x, 255 + row * 16, 145) for row in range(5)]
             for name, x in (("L", 50), ("R", 345))]
    mixed = [item for row in zip(*columns) for item in row]
    caption = line("Fig. 1", 50, 185, 45, "caption")
    mixed.insert(4, caption)
    mixed.extend((title, *(item for row in zip(*lower) for item in row)))
    expected = list(flattened)
    expected.insert(4, caption)
    expected.extend((title, *(item for column in lower for item in column)))
    assert reading_order(tuple(mixed), 600) == tuple(expected)
    short_title = line("Centered heading", 125, 220, 320)
    mixed[mixed.index(title)] = short_title
    expected[expected.index(title)] = short_title
    assert reading_order(tuple(mixed), 600) == tuple(expected)
    # A superscript written after its line in the PDF stays next to it; lines elsewhere keep the PDF's order.
    body = line("A sentence with a note", 35, 400, 140)
    note = Line((Glyph("1", (176, 397, 180, 404), (), raised=True),), (176, 397, 180, 404), 6, True, 0)
    lower_first = line("Lower line first in the file", 35, 500, 140)
    assert reading_order((lower_first, note, body), 600) == (lower_first, body, note)


def check_coordinates():
    with mu.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.set_cropbox(mu.Rect(20, 30, 575, 776))
        source = mu.Rect(35, 60, 135, 105)
        scale = 1.37
        for rotation in (0, 90, 180, 270):
            page.set_rotation(rotation)
            matrix = mu.Matrix(scale, scale)
            pixmap = page.get_pixmap(matrix=matrix)
            transformed = source * page.rotation_matrix * matrix
            box = [transformed.x0 - pixmap.x, transformed.y0 - pixmap.y,
                   transformed.x1 - pixmap.x, transformed.y1 - pixmap.y]
            output = [(8, .9, *box)]
            region, = _page_regions(output, pixmap, scale, page.derotation_matrix)
            assert max(abs(a - b) for a, b in zip(region.box, source)) < .001, (rotation, region)


def check_engine(folder):
    path = folder / "layout.pdf"
    with mu.open() as doc:
        page = doc.new_page(width=600, height=800)
        for x, y, value in ((100, 100, "The first body line is ordinary prose."),
                            (100, 130, "Table 1. Reported measurements"),
                            (100, 150, "Ground truth"),
                            (100, 180, "The next body line is ordinary prose."),
                            (100, 710, "The footnote appears below the body."),
                            (100, 18, "Running header")):
            page.insert_text((x, y), value, fontsize=10)
        page = doc.new_page(width=600, height=800)
        page.insert_text((100, 150), "This line remains when the model cannot run.")
        page = doc.new_page(width=600, height=800)
        page.insert_text((100, 150), "A valid empty detection leaves this line in the text.")
        page = doc.new_page(width=600, height=800)
        for x, text in ((200, "Left column"), (350, "Middle column"), (470, "Right column")):
            page.insert_text((x, 220), text, rotate=90)
        doc.save(path)

    def detect(page):
        if page.number == 1:
            return None
        if page.number == 2:
            return ()
        if page.number == 3:
            return (Region("text", (170, 0, 500, 250), .91),)
        return (
            Region("text", (90, 87, 350, 105), .90),
            Region("table", (90, 117, 350, 155), .95),
            Region("table_title", (90, 117, 350, 135), .89),
            Region("text", (90, 167, 350, 185), .90),
            Region("footnote", (90, 697, 350, 715), .85),
            Region("header", (90, 3, 350, 25), .80),
        )

    engine = PdfEngine(folder)
    try:
        engine.open(str(path))
        with patch("paper_reader.pdf_analysis.detect_layout", side_effect=detect) as model:
            engine.quick_text(0)
            engine.citation_at(0, 100, 100)
            assert model.call_count == 0
            first, full = engine.selection_page(0, (0, 0, 0), (0, 999, 999), "")
            # The running header is written last in the file and stays there: the PDF's order is kept.
            assert [line.kind for line in engine.text(0)] == ["", "caption", "table", "", "footnote", "furniture"]
            assert "Ground truth" in full.source and "Ground truth" not in first.source
            assert "reported measurements" not in first.source.casefold()
            assert [item.kind for item in first.exclusions] == ["caption", "table", "footnote", "furniture"]
            assert engine.search(0, "Ground truth", False, False, False)
            engine.update_rules(dict(DEFAULT_RULES, table=False))
            assert "Ground truth" in engine.selection_page(0, (0, 0, 0), (0, 999, 999), "")[0].source
            assert model.call_count == 1
            bad = engine.selection_page(1, (1, 0, 0), (1, 999, 999), "")[0]
            empty = engine.selection_page(2, (2, 0, 0), (2, 999, 999), "")[0]
            assert bad.layout_failed_pages == (1,) and "cannot run" in bad.source
            assert not empty.layout_failed_pages and empty.source.startswith("A valid empty")
            assert join_selections([bad, empty]).layout_failed_pages == (1,)
            assert model.call_count == 3
            # Vertical text keeps the file's order too, as SumatraPDF reads it.
            assert [line.text for line in engine.text(3)] == ["Left column", "Middle column", "Right column"]
            assert [line.text for line in engine.text(3)] == [
                line.text for line in engine.analysis.text(3, navigation=True)
            ]
    finally:
        engine.close()


def check_rule_aids(folder):
    """Rules back up the model: the page edge, text repeated at the page edge, and paragraphs that open with a label."""
    path = folder / "rules.pdf"
    with mu.open() as doc:
        for number in range(5):
            page = doc.new_page(width=600, height=800)
            page.insert_text((100, 80), f"Journal of Tests {number + 10}", fontsize=10)   # repeats, 9% from the top
            if number != 2:
                continue
            page.insert_text((100, 22), "Odd running head the model missed", fontsize=10)  # inside the 4% edge band
            page.insert_text((100, 790), "Odd footer", fontsize=10)
            for y, text in ((200, "The first body paragraph of this page is ordinary prose that fills one line."),
                            (212, "It goes on for a second line so that a paragraph has an interior."),
                            (260, "Figure 3. A caption that the model did not find and that wraps onto"),
                            (272, "a second line of the same block."),
                            (320, "Figure 4. A caption whose first line the model found and whose end"),
                            (332, "it did not, so the model decides where it stops."),
                            (380, "Back to ordinary prose after the figures, which stays in the text.")):
                page.insert_text((100, y), text, fontsize=10)
        doc.save(path)

    def detect(page):
        if page.number != 2:
            return ()
        return (Region("figure_title", (90, 308, 520, 322), .9),)

    engine = PdfEngine(folder)
    try:
        engine.open(str(path))
        with patch("paper_reader.pdf_analysis.detect_layout", side_effect=detect):
            kinds = {line.text: line.kind for line in engine.text(2, quads=False)}
        assert kinds["Odd running head the model missed"] == "furniture", kinds
        assert kinds["Odd footer"] == "furniture", kinds
        assert kinds["Journal of Tests 12"] == "furniture", kinds                 # repeats on the pages around
        assert kinds["The first body paragraph of this page is ordinary prose that fills one line."] == ""
        assert kinds["Figure 3. A caption that the model did not find and that wraps onto"] == "caption", kinds
        assert kinds["a second line of the same block."] == "caption", kinds
        assert kinds["Figure 4. A caption whose first line the model found and whose end"] == "caption", kinds
        assert kinds["it did not, so the model decides where it stops."] == "caption", kinds   # the rest of its block follows
        assert kinds["Back to ordinary prose after the figures, which stays in the text."] == "", kinds
        engine.update_rules(dict(DEFAULT_RULES, edge_cut=0))
        with patch("paper_reader.pdf_analysis.detect_layout", side_effect=detect):
            assert {line.text: line.kind for line in engine.text(2, quads=False)}["Odd footer"] == "", "edge_cut=0 turns it off"
    finally:
        engine.close()


def check_front_by_model(folder):
    """A first page without an "Abstract" heading: the model's abstract region marks where the front matter ends."""
    path = folder / "front.pdf"
    with mu.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text((100, 80), "A Study of Something Quite Useful", fontsize=18)
        page.insert_text((100, 120), "Anna Becker, Carl Dietrich and Eva Fischer", fontsize=10)
        page.insert_text((450, 60), "Check for updates", fontsize=8)
        for row in range(4):
            page.insert_text((100, 200 + row * 14),
                             f"Ordinary abstract sentence number {row} that runs on for a while about a study of faults.", fontsize=10)
        doc.save(path)

    def detect(page):
        return (Region("abstract", (90, 188, 520, 260), .9),)

    engine = PdfEngine(folder)
    try:
        engine.open(str(path))
        with patch("paper_reader.pdf_analysis.detect_layout", side_effect=detect):
            kinds = {line.text: line.kind for line in engine.text(0, quads=False)}
        assert kinds["Anna Becker, Carl Dietrich and Eva Fischer"] == "front", kinds
        assert kinds["Check for updates"] == "front", kinds
        assert kinds["A Study of Something Quite Useful"] == "front", kinds   # the title is front matter too
        assert all(kind == "" for text, kind in kinds.items() if text.startswith("Ordinary abstract")), kinds
    finally:
        engine.close()
    engine = PdfEngine(folder)
    try:
        engine.open(str(path))
        with patch("paper_reader.pdf_analysis.detect_layout", return_value=()):
            kinds = {line.text: line.kind for line in engine.text(0, quads=False)}
        # Without the model the start of the first four-line run of prose still tells where the text begins.
        assert kinds["Anna Becker, Carl Dietrich and Eva Fischer"] == "front", kinds
    finally:
        engine.close()


def check_policy(folder):
    """The extraction policy: front matter above the abstract (title included), keyword blocks, side columns,
    author biographies and notes under a table are out; a table of contents and the running text are in."""
    path = folder / "policy.pdf"
    with mu.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text((100, 90), "A Title That Is Not Running Text", fontsize=18)
        page.insert_text((100, 125), "Anna Becker, Carl Dietrich and Eva Fischer", fontsize=10)
        page.insert_text((100, 150), "Received 3 May 2024; accepted 1 June 2024", fontsize=10)
        for row in range(5):
            page.insert_text((150, 200 + row * 13),
                             f"Abstract sentence number {row} that goes on about a study of faults in the crust.", fontsize=10)
        page.insert_text((150, 290), "Keywords: faults, crust, strain", fontsize=10)
        page.insert_text((150, 302), "and more keywords on the next line", fontsize=10)
        for row in range(10):
            page.insert_text((150, 350 + row * 13),
                             f"Running text line {row} of a section that continues for the width of a column here.", fontsize=10)
        for row in range(3):
            page.insert_text((20, 360 + row * 13), f"Side note {row} here", fontsize=7)
        page.insert_text((150, 520), "Note: values are in millimetres.", fontsize=8)
        page = doc.new_page(width=600, height=800)
        for row in range(8):
            page.insert_text((60, 100 + row * 20), f"5.07.{row + 1}", fontsize=9)
            page.insert_text((130, 100 + row * 20), f"Section title number {row}", fontsize=9)
            page.insert_text((520, 100 + row * 20), str(220 + row), fontsize=9)
        doc.save(path)

    def detect(page):
        if page.number == 0:
            return (Region("abstract", (140, 188, 520, 262), .9),)
        return tuple(Region("table", (60, 90 + row * 20, 540, 105 + row * 20), .9) for row in range(8))

    engine = PdfEngine(folder)
    try:
        engine.open(str(path))
        with patch("paper_reader.pdf_analysis.detect_layout", side_effect=detect):
            first = {line.text: line.kind for line in engine.text(0, quads=False)}
            contents = [line.kind for line in engine.text(1, quads=False)]
        assert first["A Title That Is Not Running Text"] == "front", first
        assert first["Anna Becker, Carl Dietrich and Eva Fischer"] == "front", first
        assert first["Received 3 May 2024; accepted 1 June 2024"] == "front", first
        assert first["Abstract sentence number 0 that goes on about a study of faults in the crust."] == "", first
        assert first["Keywords: faults, crust, strain"] == "front", first
        assert first["and more keywords on the next line"] == "front", first
        assert first["Running text line 0 of a section that continues for the width of a column here."] == "", first
        assert first["Side note 0 here"] == "margin", first
        assert first["Note: values are in millimetres."] == "table", first
        assert "table" not in contents and contents.count("") >= 16, contents   # the model's "table" is overruled
    finally:
        engine.close()


if __name__ == "__main__":
    assert set(MODEL_KINDS) == set(LABELS) - {"seal"}
    check_column_repair()
    check_coordinates()
    with TemporaryDirectory() as temporary:
        folder = Path(temporary)
        check_engine(folder)
        check_rule_aids(folder)
        check_front_by_model(folder)
        check_policy(folder)
        settings = folder / "settings.json"
        settings.write_text('{"rules":{"ruby":false,"table":false}}', encoding="utf-8")
        rules = load_preferences(settings)["rules"]
        assert "ruby" not in rules and rules["table"] is False
    print("PASS model precedence, column repair, CropBox and rotation, shared order/cache, and fallback")
