"""Text geometry, reading order and selected text, as SumatraPDF has them (see sumatra.py)."""

from __future__ import annotations

from dataclasses import dataclass, replace
import re
from statistics import median
import unicodedata
from math import ceil, floor

from .sumatra import HYPHENS


Point = tuple[float, float]
Box = tuple[float, float, float, float]
Quad = tuple[Point, Point, Point, Point]


@dataclass(frozen=True, slots=True)
class Glyph:
    text: str
    box: Box
    quad: Quad
    raised: bool = False


@dataclass(frozen=True, slots=True)
class Line:
    glyphs: tuple[Glyph, ...]
    box: Box
    size: float
    horizontal: bool
    paragraph: int
    kind: str = ""
    leading_bold: bool = False
    # The separator after this line when the next line of the page follows it in the PDF: "-" (a hyphen that joins
    # the next line; the hyphen goes), " " (a soft wrap) or a new line. See sumatra.joint.
    joint: str = "\n"

    @property
    def text(self) -> str:
        return "".join(glyph.text for glyph in self.glyphs)


@dataclass(frozen=True, slots=True)
class Exclusion:
    page: int
    kind: str
    text: str


@dataclass(frozen=True, slots=True)
class Selection:
    source: str
    quads: dict[int, list[Quad]]
    boxes: dict[int, list[Box]]
    skipped: tuple[str, ...]
    exclusions: tuple[Exclusion, ...] = ()
    layout_failed_pages: tuple[int, ...] = ()


def bounds(boxes) -> Box:
    boxes = tuple(boxes)
    return (
        min(box[0] for box in boxes), min(box[1] for box in boxes),
        max(box[2] for box in boxes), max(box[3] for box in boxes),
    )


def _int_box(box):
    """Glyph boxes as SumatraPDF keeps them: whole page units, rounded outward."""
    return floor(box[0]), floor(box[1]), ceil(box[2]), ceil(box[3])


def nearest(lines: tuple[Line, ...], x: float, y: float) -> tuple[int, int] | None:
    """The glyph at (x, y), as SumatraPDF's FindClosestGlyphIn finds it: a glyph that contains the point wins, and
    among those, or else among all, the one whose centre is nearest (in whole page units)."""
    px, py = round(x), round(y)
    best, best_distance, over = None, None, False
    for row, line in enumerate(lines):
        for index, glyph in enumerate(line.glyphs):
            x0, y0, x1, y1 = _int_box(glyph.box)
            inside = x0 <= px < x1 and y0 <= py < y1
            if over and not inside:
                continue
            distance = (int(x) - (x0 + (x1 - x0) // 2)) ** 2 + (int(y) - (y0 + (y1 - y0) // 2)) ** 2
            if best is None or distance < best_distance or (not over and inside):
                best, best_distance = (row, index), distance
            over = over or inside
    return best


def glyph_spot(lines, row: int, glyph: int) -> Point | None:
    """The centre of a glyph, or None when the position lies outside the lines (an end of "select all")."""
    if row >= len(lines) or glyph >= len(lines[row].glyphs):
        return None
    x0, y0, x1, y1 = lines[row].glyphs[glyph].box
    return (x0 + x1) / 2, (y0 + y1) / 2


def past_middle(line: Line, glyph: int, x: float) -> bool:
    """Tell whether x lies past the middle of a glyph, along the text (FindClosestGlyphIn: then the selection
    starts at the next glyph)."""
    x0, _, x1, _ = _int_box(line.glyphs[glyph].box)
    return x > x0 + .5 * (x1 - x0)


def _word_char(char: str) -> bool:
    """isWordChar: a letter or a digit of the Basic Multilingual Plane, or an underscore."""
    return bool(char) and ((ord(char) <= 0xFFFF and char.isalnum()) or char == "_")


def _digits(chars, position, limit, step):
    """CountDigits: how many digits follow position (step 1) or precede it (step -1), up to limit."""
    count = 0
    while count < limit:
        index = position + count * step if step > 0 else position - count - 1
        if not 0 <= index < len(chars) or not "0" <= chars[index] <= "9":
            break
        count += 1
    return count


def _comma_groups(chars, position, step):
    """ExtendAcrossCommaGroups: extend a word boundary across groups such as ",234"."""
    while position >= 2 if step < 0 else position < len(chars):
        comma = position - 1 if step < 0 else position
        if chars[comma] != ",":
            break
        if step < 0:
            count = _digits(chars, comma, position - 1, -1)
        else:
            count = _digits(chars, comma + 1, len(chars) - position - 1, 1)
        if count == 0:
            break
        position += step * (count + 1)
    return position


def word_bounds(line: Line, index: int) -> tuple[int, int] | None:
    """The word around glyph boundary `index` of a line, both ends included, or None (GetWordBoundsAt).

    Words are runs of word characters; a number keeps its thousands commas and decimal point (1,234.56)."""
    chars = [glyph.text[:1] for glyph in line.glyphs]
    i, all_digits, char = index, True, ""
    while i > 0:
        char = chars[i - 1]
        if not _word_char(char):
            break
        all_digits = all_digits and "0" <= char <= "9"
        i -= 1
    start = number_start = i
    if all_digits and char in (".", ","):
        count = _digits(chars, i - 1, i - 1, -1)
        if count:
            number_start = _comma_groups(chars, i - count - 1, -1)
        else:
            all_digits = False
    while i < len(chars) and _word_char(chars[i]):
        all_digits = all_digits and "0" <= chars[i] <= "9"
        i += 1
    end = i
    if all_digits:
        end = _comma_groups(chars, end, 1)
        if end < len(chars) and chars[end] == ".":
            count = _digits(chars, end + 1, len(chars) - end - 1, 1)
            if count:
                end += count + 1
        start = min(number_start, _comma_groups(chars, start, -1))
    return (start, end - 1) if end > start else None


def line_run(lines, row: int) -> tuple[int, int]:
    """The rows from one new line to the next around `row` (SelectLineAt): lines joined softly or by a hyphen
    belong together."""
    first = last = row
    while first > 0 and lines[first - 1].joint != "\n":
        first -= 1
    while last + 1 < len(lines) and lines[last].joint != "\n":
        last += 1
    return first, last


def _bands(lines: list[Line], axis: int) -> list[list[Line]]:
    ordered = sorted(lines, key=lambda line: line.box[axis])
    groups: list[list[Line]] = []
    edge = float("-inf")
    for line in ordered:
        if line.box[axis] > edge + 1:
            groups.append([])
        groups[-1].append(line)
        edge = max(edge, line.box[axis + 2])
    return groups


def _shares_row(line, other):
    """Tell whether two text objects sit on one printed line side by side. Superscripts and inline formulas can be
    separate text objects whose bounding boxes start above or below their printed line."""
    return (line.horizontal and other.horizontal
            and min(line.box[3], other.box[3]) - max(line.box[1], other.box[1])
            >= min(line.box[3] - line.box[1], other.box[3] - other.box[1]) * .35
            and (min(line.box[2], other.box[2]) - max(line.box[0], other.box[0]) <= 2
                 or min(line.box[2] - line.box[0], other.box[2] - other.box[0]) < 1.5 * min(line.size, other.size))
            and abs(line.box[1] + line.box[3] - other.box[1] - other.box[3]) <= 1.1 * max(line.size, other.size))


def _horizontal_order(lines):
    rows = []
    for line in sorted(lines, key=lambda item: (item.box[1], item.box[0])):
        row = rows[-1] if rows else None
        if row and all(_shares_row(line, other) for other in row):
            row.append(line)
        else:
            rows.append([line])
    return [line for row in rows for line in sorted(row, key=lambda item: item.box[0])]


def reading_regions(lines, width):
    """Return the columns and full-width bands of a page, found by geometry alone.

    The rules that classify lines and captions look at a page column by column. The reading order does not use
    these regions: it is the PDF's own order (see reading_order)."""
    if len(lines) < 2:
        return [list(lines)] if lines else []
    horizontal = [line for line in lines if line.horizontal]
    vertical = [line for line in lines if not line.horizontal]
    if sum(len(line.glyphs) for line in vertical) > sum(len(line.glyphs) for line in horizontal):
        return [sorted(column, key=lambda line: (-line.box[2], line.box[1]))
                for column in reversed(_bands(lines, 0))]
    if not horizontal:
        return [sorted(lines, key=lambda line: (line.box[1], line.box[0]))]
    typical = median(line.size for line in horizontal)
    # Estimate a gutter with evidence from rows on both sides. Spanning material
    # stays in its own band so headings and equations keep their vertical place.
    best = None
    for step in range(36, 65, 2):
        center = width * step / 100
        gutter = max(typical * 0.6, width * 0.012)
        left = [line for line in horizontal if line.box[2] < center - gutter / 2]
        right = [line for line in horizontal if line.box[0] > center + gutter / 2]
        if len(left) < 2 or len(right) < 2:
            continue
        # Separate text objects on a single printed row do not establish columns.
        if any(max(l.box[1] for l in side) - min(l.box[1] for l in side) < typical * .65
               for side in (left, right)):
            continue
        overlap = min(max(l.box[3] for l in left), max(l.box[3] for l in right))
        overlap -= max(min(l.box[1] for l in left), min(l.box[1] for l in right))
        if overlap < typical:
            continue
        score = len(left) + len(right), overlap, -abs(step - 50)
        if best is None or score > best[0]:
            best = score, center, gutter
    if best is None:
        return [_horizontal_order(lines)]

    _, center, gutter = best
    span_margin = max(typical * 2, width * .055)
    spanning = [line for line in horizontal if line.box[0] < center - span_margin
                and line.box[2] > center + span_margin
                and line.box[3] - line.box[1] < typical * 2.1]
    spanning_ids = {id(line) for line in spanning}
    side = [line for line in lines if id(line) not in spanning_ids]
    regions = []

    # Entry numbers sit left of their text, so they may start inside the gutter. Anything that starts after the
    # left column has ended belongs to the right column.
    left_edge = max((line.box[2] for line in horizontal if line.box[2] < center - gutter / 2), default=center)

    def emit_columns(group):
        left, right = [], []
        for line in group:
            (right if line.box[0] > min(center, left_edge) else left).append(line)
        regions.extend(_horizontal_order(column) for column in (left, right) if column)

    # Consecutive full-width lines (e.g. an abstract) form one region.
    bands = []
    for line in sorted(spanning, key=lambda item: item.box[1]):
        if not bands or line.box[1] - max(item.box[3] for item in bands[-1]) > typical * .75:
            bands.append([])
        bands[-1].append(line)
    for band in bands:
        top, bottom = min(l.box[1] for l in band), max(l.box[3] for l in band)
        # A label ("Figure 2.") printed in its own text object on the first row of the band can sit a little higher
        # than the text beside it; it still belongs to that row.
        first_row = top - typical * .35
        emit_columns(line for line in side if line.box[1] < first_row)
        within = [line for line in side if first_row <= line.box[1] < bottom and line.horizontal]
        regions.append(_horizontal_order([*band, *within]))
        claimed = {id(line) for line in within}
        side = [line for line in side if line.box[1] >= first_row and id(line) not in claimed]
    emit_columns(side)
    return regions


def reading_order(lines, width, graphics=()):
    """The lines in reading order: the PDF's own order, as SumatraPDF reads it, with two repairs.

    Pieces of one printed line that follow each other in the PDF (a superscript or an inline formula written as its
    own text object) are put left to right, and a stream that crosses between two columns again and again is put
    column by column (correct_stream_order). Nothing else is moved."""
    ordered, row = [], []
    for line in lines:
        if row and all(_shares_row(line, other) for other in row):
            row.append(line)
            continue
        ordered.extend(sorted(row, key=lambda item: item.box[0]))
        row = [line]
    ordered.extend(sorted(row, key=lambda item: item.box[0]))
    return correct_stream_order(tuple(ordered), width, graphics)


def correct_stream_order(lines, width, graphics=()):
    """Repair repeated column crossings while preserving the PDF's order elsewhere."""
    main = [line for line in lines if line.horizontal and not line.kind]
    if len(main) < 6:
        return lines
    typical = median(line.size for line in main)
    gutter = max(typical * .75, width * .012)
    evidence = [line for line in main if line.box[2] - line.box[0] >= width * .13
                and not any(g[0] <= line.box[0] and line.box[2] <= g[2]
                            and g[1] <= line.box[1] and line.box[3] <= g[3] for g in graphics)]
    rows = []
    for line in sorted(evidence, key=lambda item: item.box[1] + item.box[3]):
        y = (line.box[1] + line.box[3]) / 2
        if not rows or y - rows[-1][0] > typical * .65:
            rows.append((y, []))
        rows[-1][1].append(line)
    candidates = set()
    for _, row in rows:
        right = None
        for line in sorted(row, key=lambda item: item.box[0]):
            left = line.box[0]
            if right is not None and left - right >= gutter:
                candidates.add(round((left + right) / 2, 1))
            right = max(line.box[2], right if right is not None else left)

    # A gutter can disappear behind a figure, leaving only one occupied side.
    # A body line crossing the gutter, in contrast, bounds the repair vertically.
    bands = []
    for x in sorted(candidates):
        top, pairs = float("-inf"), 0
        for y, row in (*rows, (float("inf"), ())):
            left = any(line.box[2] <= x - gutter / 2 for line in row)
            right = any(line.box[0] >= x + gutter / 2 for line in row)
            barrier = not row or any(line.box[0] < x < line.box[2] for line in row)
            if barrier:
                if pairs >= 3:
                    bands.append((pairs, top, y, x))
                top, pairs = y, 0
            elif left and right:
                pairs += 1
    if not bands:
        return lines

    ordered = list(lines)
    stable_ids = {id(line) for line in evidence}
    # The strongest split first. Further splits can repair a third column.
    for _, top, bottom, x in sorted(bands, key=lambda band: (-band[0], abs(band[3] - width / 2))):
        slots, sides = [], []
        for index, line in enumerate(ordered):
            y = (line.box[1] + line.box[3]) / 2
            if line.kind or not line.horizontal or not top < y < bottom:
                continue
            if line.box[2] <= x or line.box[0] >= x:
                slots.append(index)
                sides.append(line.box[0] >= x)
        sequence = [right for index, right in zip(slots, sides) if id(ordered[index]) in stable_ids]
        if sum(a != b for a, b in zip(sequence, sequence[1:])) < 3:
            continue
        left_column = [ordered[index] for index, right in zip(slots, sides) if not right]
        right_column = [ordered[index] for index, right in zip(slots, sides) if right]
        for index, line in zip(slots, (*left_column, *right_column)):
            ordered[index] = line
    return tuple(ordered)


def furniture_key(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"\s+", " ", re.sub(r"\d+", "#", text)).strip()


def edge_band(line: Line, height: float, fraction: float = .12) -> int:
    return -1 if line.box[3] <= height * fraction else (1 if line.box[1] >= height * (1 - fraction) else 0)


_WHITESPACE = frozenset(" \t\n\r\f\v")
_CJK = re.compile(r"[　-ヿ㐀-鿿＀-￯]")
_WORD_BEFORE = re.compile(r"(\w+)\W?$")
_WORD_AFTER = re.compile(r"^(\w+)")


def _keeps_hyphen(text, following, hyphenated):
    """A hyphen at the end of a line stays when the word is printed with it elsewhere in the document
    (state-of-the-art) or the next part starts with a digit or a capital."""
    left, right = _WORD_BEFORE.search(text), _WORD_AFTER.match(following)
    if not left or not right:
        return True
    word = f"{left[1]}-{right[1]}"
    return word.casefold() in hyphenated or right[1][0].isdigit() or right[1][0].isupper()


def _join(out, joint, following, hyphenated):
    """Add the separator between two lines (SumatraPDF's AddLineSepUtf8 and MaybeDropTrailingSoftHyphen).

    Two repairs: a hyphen that joins a word printed with a hyphen elsewhere stays, and Japanese and Chinese lines
    join without a space."""
    if joint == "-":
        if out and out[-1] in HYPHENS and not _keeps_hyphen("".join(out[-40:]), following, hyphenated):
            out.pop()
        return
    if out and out[-1] == " ":
        out.pop()
    if joint == " " and out and (_CJK.match(out[-1]) or _CJK.match(following[:1])):
        return
    out.append(joint)


def _append(out, text):
    """Add the text of a line, a run of whitespace becoming one space (AddCharUtf8)."""
    for char in text:
        if char in _WHITESPACE:
            if not out or out[-1] in _WHITESPACE:
                continue
            char = " "
        out.append(char)


def joined_text(rows, hyphenated=frozenset()) -> str:
    """The text of (page, index, line, text) rows in order, joined as SumatraPDF copies them: the joint of a line
    when the next row is the next line of its page, and a new line otherwise (another page, or lines between that
    were left out)."""
    out: list[str] = []
    previous = None
    for page, index, line, text in rows:
        if previous is not None:
            following = (previous[0], previous[1] + 1) == (page, index)
            joint = previous[2].joint if following else "\n"
            if (following and joint == "\n" and previous[2].kind == line.kind == "caption"
                    and out and out[-1] in HYPHENS and text.lstrip()[:1].islower()):
                # A caption whose hyphenated word ends in a PDF block of its own (see captions._continues_caption).
                joint = "-"
            _join(out, joint, text.lstrip(), hyphenated)
        _append(out, text)
        previous = page, index, line
    return "".join(out).strip()


def hyphenated_words(lines) -> set[str]:
    return {word.casefold() for line in lines for word in re.findall(r"\w+-\w+", line.text)}


def join_selections(parts: list[Selection]) -> Selection:
    """One selection from the selections of several pages. SumatraPDF starts each page on a new line."""
    if len(parts) == 1:
        return parts[0]
    return Selection("\n".join(part.source for part in parts if part.source),
                     {key: value for part in parts for key, value in part.quads.items()},
                     {key: value for part in parts for key, value in part.boxes.items()},
                     tuple(sorted({kind for part in parts for kind in part.skipped})),
                     exclusions=tuple(item for part in parts for item in part.exclusions),
                     layout_failed_pages=tuple(page for part in parts for page in part.layout_failed_pages))


def select(pages: dict[int, tuple[Line, ...]], first: tuple[int, int, int],
           last: tuple[int, int, int], include_skipped: bool = False, *, origin="legacy", rules=None) -> Selection:
    """The text and the highlight of the glyphs from `first` to `last` (page, line, glyph), both included.

    The text is joined as SumatraPDF copies it (see joined_text). Lines whose kind the rules exclude are left out;
    a selection that starts on a caption keeps the caption only, and one that starts on another excluded part, such
    as a footnote, leaves out only running heads and line numbers. A kind that the rules turn off counts as body
    text, also where the selection starts."""
    start, end = sorted((first, last))
    if origin not in ("legacy", "") and rules is not None and not rules.get(origin, True):
        origin = ""
    rows = []
    skipped: set[str] = set()
    exclusions: list[Exclusion] = []
    quads: dict[int, list[Quad]] = {}
    boxes: dict[int, list[Box]] = {}
    hyphenated: set[str] = set()
    last_run = None

    for page in sorted(p for p in pages if start[0] <= p <= end[0]):
        lines = pages[page]
        hyphenated |= hyphenated_words(lines)
        for index, line in enumerate(lines):
            position = page, index
            if position < start[:2] or position > end[:2]:
                continue
            edge = position in (start[:2], end[:2])
            kind = line.kind
            left = start[2] if position == start[:2] else 0
            right = end[2] + 1 if position == end[:2] else len(line.glyphs)
            selected = list(line.glyphs[left:right])
            while selected and not selected[0].text.strip():
                selected.pop(0)
            while selected and not selected[-1].text.strip():
                selected.pop()
            if not selected:
                continue
            if not include_skipped:
                enabled = bool(kind and (rules is None or rules.get(kind, True)))
                if origin in ("legacy", "furniture", "line_number"):
                    omit = enabled and (not edge or kind in ("furniture", "line_number"))
                elif origin == "caption":
                    omit = kind != "caption" and (not kind or enabled)
                elif not origin:
                    omit = enabled
                else:
                    # Started on another part than the body, such as a footnote or a small line that the rules did
                    # not join to the caption above it: copy every line but the running heads and line numbers.
                    # Keeping only the ends of the excluded parts would drop the middle of a footnote or caption.
                    omit = enabled and kind in ("furniture", "line_number")
                if omit:
                    value = "".join(glyph.text for glyph in selected).strip()
                    if value:
                        skipped.add(kind or "body")
                        exclusions.append(Exclusion(page, kind or "body", value))
                    last_run = None
                    continue
            rows.append((page, index, line, "".join(glyph.text for glyph in selected)))
            a, b = selected[0].quad, selected[-1].quad
            box = bounds(glyph.box for glyph in selected)
            if not line.horizontal:
                quads.setdefault(page, []).append((a[0], b[1], a[2], b[3]))
                boxes.setdefault(page, []).append(box)
                last_run = None
                continue
            # Glyph quads are in the unrotated coordinate system required by PDF annotations.
            geometry = bounds((x, y, x, y) for glyph in selected for x, y in glyph.quad)
            merge = False
            if last_run and last_run[0] == page and last_run[1] != index:
                _, _, previous_geometry, previous_size, previous_kind = last_run
                px0, py0, px1, py1 = previous_geometry
                x0, y0, x1, y1 = geometry
                size = max(line.size, previous_size)
                merge = (kind == previous_kind and px0 <= x0 and -size * .45 <= x0 - px1 <= size * .85
                         and min(py1, y1) > max(py0, y0)
                         and abs(py0 + py1 - y0 - y1) <= size * 1.1)
                if merge:
                    geometry = bounds((previous_geometry, geometry))
                    box = bounds((boxes[page][-1], box))
            x0, y0, x1, y1 = geometry
            quad = ((x0, y0), (x1, y0), (x0, y1), (x1, y1))
            if merge:
                quads[page][-1] = quad
                boxes[page][-1] = box
            else:
                quads.setdefault(page, []).append(quad)
                boxes.setdefault(page, []).append(box)
            last_run = page, index, geometry, line.size, kind
    return Selection(joined_text(rows, hyphenated), quads, boxes, tuple(sorted(skipped)), tuple(exclusions))
