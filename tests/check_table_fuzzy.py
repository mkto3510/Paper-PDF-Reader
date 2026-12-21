"""Check table copying (PdfEngine.table_at) and fuzzy search on synthetic PDFs."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import pymupdf as mu

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paper_reader.pdf import PdfEngine


def ruled(page, left, top, rows, width=80, height=24):
    """Draw a grid and put each cell's text in it; return the table's centre."""
    columns = len(rows[0])
    for r in range(len(rows) + 1):
        page.draw_line((left, top + r * height), (left + columns * width, top + r * height))
    for c in range(columns + 1):
        page.draw_line((left + c * width, top), (left + c * width, top + len(rows) * height))
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            page.insert_text((left + c * width + 6, top + r * height + 16), text, fontsize=11)
    return left + columns * width / 2, top + len(rows) * height / 2


def unruled(page, left, top, rows, width=110, height=22):
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            page.insert_text((left + c * width, top + r * height), text, fontsize=11)
    return left + width * (len(rows[0]) - 1) / 2 + 20, top + height * (len(rows) - 1) / 2


def make(path, build, rotation=0):
    with mu.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        points = build(page)
        if rotation:
            page.set_rotation(rotation)
        pdf.save(path)
    return points


def displayed(path, point):
    with mu.open(path) as pdf:
        return tuple(mu.Point(point) * pdf[0].rotation_matrix)


def table(directory, name, build, rotation=0, which=0):
    path = str(Path(directory, name))
    points = make(path, build, rotation)
    engine = PdfEngine(directory)
    assert "pages" in engine.open(path, "")
    return engine, displayed(path, points[which])


def main():
    with TemporaryDirectory() as directory:
        grid = [["A1", "B1"], ["A2", "B2"]]
        engine, (x, y) = table(directory, "ruled.pdf", lambda page: [ruled(page, 60, 80, grid)])
        assert engine.table_at(0, x, y) == "A1\tB1\nA2\tB2", engine.table_at(0, x, y)
        assert engine.table_at(0, 5, 480) is None
        engine.close()

        loose = [["Name", "Value", "Unit"], ["Mass", "12", "kg"], ["Length", "3", "m"]]
        engine, (x, y) = table(directory, "loose.pdf", lambda page: [unruled(page, 60, 100, loose)])
        text = engine.table_at(0, x, y)
        assert text == "Name\tValue\tUnit\nMass\t12\tkg\nLength\t3\tm", text
        engine.close()

        first, second = [["P1", "Q1"], ["P2", "Q2"]], [["X1", "Y1", "Z1"], ["X2", "Y2", "Z2"]]
        build = lambda page: [ruled(page, 40, 60, first), ruled(page, 40, 250, second)]
        for which, expected in ((0, "P1\tQ1\nP2\tQ2"), (1, "X1\tY1\tZ1\nX2\tY2\tZ2")):
            engine, (x, y) = table(directory, "two.pdf", build, which=which)
            assert engine.table_at(0, x, y) == expected, (which, engine.table_at(0, x, y))
            engine.close()

        # The table is read as displayed: turning the page turns rows into columns.
        for rotation, expected in ((90, "A2\tA1\nB2\tB1"), (270, "B1\tB2\nA1\tA2")):
            engine, (x, y) = table(directory, f"turned{rotation}.pdf", lambda page: [ruled(page, 60, 80, grid)], rotation)
            assert engine.table_at(0, x, y) == expected, (rotation, engine.table_at(0, x, y))
            engine.close()
        print("PASS table copy: ruled, unruled, two tables, rotated, none")

        def words(page):
            page.insert_text((60, 100), "Photosynthesis is a process.", fontsize=12)
            page.insert_text((60, 140), "The cat sat.", fontsize=12)

        for rotation in (0, 90):
            path = str(Path(directory, f"words{rotation}.pdf"))
            make(path, words, rotation)
            engine = PdfEngine(directory)
            assert "pages" in engine.open(path, "")
            assert not engine.search(0, "Photosynthesys", False, False, False)
            hits = engine.search(0, "Photosynthesys", False, False, False, True)
            assert len(hits) == 1, hits
            exact = engine.search(0, "Photosynthesis", False, False, False)
            assert len(exact) == 1
            # The fuzzy box lands on the exact word's box, rotated page included.
            word = mu.Rect(exact[0][0])
            assert (mu.Rect(hits[0][0]) & word).get_area() > .8 * word.get_area(), (hits, exact)
            # Under five letters the search stays exact.
            assert not engine.search(0, "cut", False, False, False, True)
            assert len(engine.search(0, "cat", False, False, False, True)) == 1
            engine.close()
        print("PASS fuzzy search: one typo, short words exact, rotated page")


if __name__ == "__main__":
    main()
