"""SumatraPDF's rules for turning MuPDF's structured text into page text.

Ported from SumatraPDF (GPL-3.0), src/shared/EngineMupdf.cpp: NewTextPageOptions, AppendStextTextBlock, AddCharUtf8,
HasSeenGlyph, IsTrackingSpace, MovedSpaceAfter, IsSoftLineBreak, FirstWordWidth and EndsSentence. The thresholds are
SumatraPDF's. A line here is a line of MuPDF's "rawdict" output; each character is (span, char) so that its size is
known.

A line ends in one of three joints to the next line of its block, as SumatraPDF copies text:
  "-"   the line ends in a hyphen that MuPDF marks as a join (FZ_STEXT_DEHYPHENATE); the hyphen goes, no separator
  " "   a soft wrap of the same paragraph
  "\\n"  anything else, and the last line of a block
"""

from __future__ import annotations

import unicodedata

import pymupdf as mu


# NewTextPageOptions: SumatraPDF reads page text with FZ_STEXT_DEHYPHENATE and nothing else.
TEXT_FLAGS = mu.TEXT_DEHYPHENATE
# fz_is_unicode_hyphen, IsUnicodeHyphenRune
HYPHENS = frozenset("-­‐‑")
# EndsSentence: . : ; ! ? ) ] } " ' and their CJK forms
_ENDERS = frozenset(".:;!?)]}\"'…”’。！？：；」』")
# str::IsWs on an ASCII character
_WHITESPACE = frozenset(" \t\n\r\f\v")
_FIRST_CJK = 0x2E80


def is_whitespace(text: str) -> bool:
    return len(text) == 1 and text in _WHITESPACE


def is_rtl(text: str) -> bool:
    return bool(text) and unicodedata.bidirectional(text[0]) in ("R", "AL")


def _box(char):
    return char["bbox"]


def _tracking_space(space, following, direction) -> bool:
    """IsTrackingSpace: a space that is only tracking or justification between syllables, not a word break.

    SumatraPDF measures the gap along x. Here it is measured along the line, which is the same for horizontal text
    and keeps the spaces of rotated text (whose origins all share one x)."""
    if following is None:
        return False
    span, char = following
    if is_rtl(char["c"]):
        return False
    gap = ((char["origin"][0] - space[1]["origin"][0]) * direction[0]
           + (char["origin"][1] - space[1]["origin"][1]) * direction[1])
    size = space[0]["size"] if space[0]["size"] > 0 else span["size"]
    if size <= 0:
        size = 1.0
    return gap < size * .1


def _moved_space_after(chars):
    """MovedSpaceAfter: the letter after which a right-to-left line's leading space is drawn, or None."""
    if len(chars) < 2 or chars[0][1]["c"] != " " or not is_rtl(chars[1][1]["c"]):
        return None
    space = _box(chars[0][1])
    tolerance = max(chars[0][0]["size"], 1.0) * .1
    if space[0] >= _box(chars[1][1])[2] - tolerance:
        return None
    for index in range(1, len(chars)):
        if chars[index][1]["c"] in (" ", "­"):
            continue
        if abs(_box(chars[index][1])[0] - space[2]) <= tolerance:
            return index
    return None


def _seen(seen, rune, box) -> bool:
    """HasSeenGlyph: a glyph drawn on top of an earlier one with the same character (faux bold, a shadow)."""
    area = (box[2] - box[0]) * (box[3] - box[1])
    if area <= 0:
        return False
    for other_rune, other in seen:
        if other_rune != rune:
            continue
        width = min(box[2], other[2]) - max(box[0], other[0])
        height = min(box[3], other[3]) - max(box[1], other[1])
        if width <= 0 or height <= 0:
            continue
        smallest = min(area, (other[2] - other[0]) * (other[3] - other[1]))
        if smallest > 0 and width * height * 2 > smallest:
            return True
    return False


def _printable(text: str) -> str:
    """AddCharUtf8: a character that cannot be shown becomes "?"; whitespace stays."""
    code = ord(text)
    whitespace = text in _WHITESPACE
    noncharacter = code <= 0xFFFF and (0xFDD0 <= code <= 0xFDEF or code & 0xFFFE == 0xFFFE)
    scalar = code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF
    if not scalar or ((code <= 32 or noncharacter) and not whitespace):
        return "?"
    return text


def line_characters(raw):
    """The characters of a line that SumatraPDF keeps, in order, as (span, char, text).

    Soft hyphens, tracking spaces, glyphs drawn twice and a run of spaces after the first are dropped, and a space
    that a right-to-left line writes first is put after the letter it is drawn beside. A space at the start of the
    line is dropped too: in SumatraPDF it follows the separator of the line before."""
    chars = [(span, char) for span in raw["spans"] for char in span["chars"]]
    moved = _moved_space_after(chars)
    kept, seen = [], []

    def add(span, char):
        text = _printable(char["c"])
        if _seen(seen, char["c"], _box(char)):
            return
        if is_whitespace(text):
            if not kept or is_whitespace(kept[-1][2]):
                return
            text = " "
        kept.append((span, char, text))
        seen.append((char["c"], _box(char)))

    for index, (span, char) in enumerate(chars):
        if moved is not None and index == 0:
            continue
        if char["c"] == "­":
            continue
        if is_whitespace(char["c"]):
            following = next((item for item in chars[index + 1:] if not is_whitespace(item[1]["c"])), None)
            if _tracking_space((span, char), following, raw["dir"]):
                continue
        add(span, char)
        if index == moved:
            add(*chars[0])
    return kept


def _line_height(raw) -> float:
    """StextLineHeight: the size of the first character, else the height of the line box."""
    chars = [char for span in raw["spans"] for char in span["chars"]]
    spans = [span for span in raw["spans"] if span["chars"]]
    if chars and spans[0]["size"] > .5:
        return spans[0]["size"]
    height = raw["bbox"][3] - raw["bbox"][1]
    return height if height > .5 else 10.0


def _first_word_width(raw) -> float:
    """FirstWordWidth: a CJK character is a word of its own, as those scripts wrap anywhere."""
    started, x0, x1 = False, 0.0, 0.0
    for span in raw["spans"]:
        for char in span["chars"]:
            if char["c"] in (" ", "\t"):
                if started:
                    return x1 - x0
                continue
            if not started:
                x0, started = char["bbox"][0], True
            x1 = char["bbox"][2]
            if ord(char["c"][0]) >= _FIRST_CJK:
                return x1 - x0
    return x1 - x0 if started else 0.0


def _ends_sentence(raw) -> bool:
    last = ""
    for span in raw["spans"]:
        for char in span["chars"]:
            if char["c"] not in (" ", "\t"):
                last = char["c"]
    return last in _ENDERS


def _soft_line_break(line, following, block) -> bool:
    """IsSoftLineBreak: `following` is a soft wrap of the paragraph of `line`."""
    height = _line_height(line)
    if following["bbox"][1] - line["bbox"][3] > height * .55:
        return False
    block_width = block["bbox"][2] - block["bbox"][0]
    line_width = line["bbox"][2] - line["bbox"][0]
    if block_width > 1 and line_width < block_width * .82:
        room = block["bbox"][2] - line["bbox"][2]
        if room > _first_word_width(following) + height * .3 or _ends_sentence(line):
            return False
    return following["bbox"][0] - line["bbox"][0] <= height * .4


def joint(line, following, block, kept) -> str:
    """The separator after `line` (AppendStextTextBlock); `following` is the next line of its block or None and
    `kept` the characters of `line` that line_characters keeps."""
    if following is None:
        return "\n"
    chars = [char for span in line["spans"] for char in span["chars"]]
    # FZ_STEXT_LINE_FLAGS_JOINED: MuPDF sets it when the last character before a new line is a hyphen.
    joined = bool(chars) and chars[-1]["c"] in HYPHENS
    if joined or _soft_line_break(line, following, block):
        had_hyphen = bool(kept) and kept[-1][2] in HYPHENS
        return "-" if joined or had_hyphen else " "
    return "\n"
