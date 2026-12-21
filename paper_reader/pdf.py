"""MuPDF operations. A single child process owns the open document."""

from __future__ import annotations

from collections import OrderedDict
from contextlib import redirect_stdout
from datetime import datetime
import io
from itertools import count
from math import isnan
import os
from pathlib import Path
import shutil
import sys
from tempfile import NamedTemporaryFile
from time import sleep

import pymupdf as mu

from .pdf_analysis import PdfAnalysis
from .selection import bounds, select


def _signature(path: Path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, stat.st_ino


def _repair_structure_tree(doc):
    """Repair a tagged PDF's structure tree before the undo journal starts.

    While drawing a page, MuPDF repairs a broken structure tree once (for example, it adds the missing /P
    parent of an element that only the ParentTree refers to). With the journal on, that write happens outside
    any operation, and MuPDF 1.28.2 corrupts its heap on the resulting error, which kills this process.
    Repairing first leaves nothing for MuPDF to change during drawing.
    """
    try:
        mu.mupdf.pdf_check_structure_tree(mu._as_pdf_document(doc))
    except Exception:
        pass  # A tree MuPDF cannot repair is still drawn; only its tags are unusable.


class PdfEngine:
    def __init__(self, working_directory=None):
        self.working_directory = working_directory
        self.path: Path | None = None
        self.doc = None
        self.analysis_doc = None
        self.markdown_headers = None
        self.temp: Path | None = None
        self.password = ""
        self.signature = None
        self.backed_up = False
        self.analysis = PdfAnalysis(self._analysis_page)
        self.display_lists = OrderedDict()
        self.history = []
        self.state_ids = count(1)
        self.saved_revision = 0

    def open(self, filename: str, password: str = "", expected=None):
        path = Path(filename).resolve(strict=True)
        stamp = _signature(path)
        if expected is not None and stamp != tuple(expected):
            # A second reader of the same document must see the file the first one saw.
            raise ValueError("PDF changed while it was being opened.")
        # MuPDF's Windows file handles prevent atomic replacement of an open PDF.
        # Keep a private disk snapshot so editors can freely replace the original.
        with NamedTemporaryFile(suffix=".pdf", dir=self.working_directory, delete=False) as handle:
            snapshot = Path(handle.name)
        doc = None
        try:
            shutil.copyfile(path, snapshot)
            if _signature(path) != stamp:
                raise ValueError("PDF changed while it was being opened.")
            doc = mu.open(snapshot)
            if not doc.is_pdf or not doc.page_count:
                raise ValueError("ページのある PDF を指定してください。")
            if doc.needs_pass and not doc.authenticate(password):
                return {"password": True}
            pages = [tuple(doc[index].rect)[2:] for index in range(doc.page_count)]
            outline = [(level, title, number, tuple(dest["to"]) if dest.get("to") else None)
                       for level, title, number, dest in doc.get_toc(simple=False)]
            _repair_structure_tree(doc)
            doc.journal_enable()
            self.close()
            self.path, self.doc, self.password, self.signature = path, doc, password, stamp
            self.temp = snapshot
            self.backed_up = False
            self.history = [(0, ())]
            self.state_ids = count(1)
            self.saved_revision = 0
            self.analysis.attach(doc)
            return {"pages": pages, "outline": outline, "name": path.name, "signature": stamp,
                    "snapshot": str(snapshot)}
        finally:
            if self.temp != snapshot:
                if doc is not None:
                    doc.close()
                snapshot.unlink(missing_ok=True)

    def close(self):
        self.analysis.detach()
        self.display_lists.clear()
        self.markdown_headers = None
        if self.analysis_doc is not None:
            self.analysis_doc.close()
            self.analysis_doc = None
        if self.doc is not None:
            self.doc.close()
            self.doc = None
        if self.temp is not None:
            self.temp.unlink(missing_ok=True)
            self.temp = None

    def _display_list(self, index, hide_highlights):
        key = index, hide_highlights
        if key in self.display_lists:
            self.display_lists.move_to_end(key)
            return self.display_lists[key]
        page = self.doc[index]
        if not hide_highlights:
            result = page.get_displaylist()
        else:
            ml = mu.mupdf
            internal = ml.pdf_page_from_fz_page(page.this)
            display = ml.fz_new_display_list(ml.FzRect(*page.rect))
            device = ml.fz_new_list_device(display)
            matrix, cookie = ml.FzMatrix(), ml.FzCookie()
            ml.pdf_run_page_contents(internal, device, matrix, cookie)
            annot = ml.pdf_first_annot(internal)
            while annot.m_internal is not None:
                if ml.pdf_annot_type(annot) != ml.PDF_ANNOT_HIGHLIGHT:
                    ml.pdf_run_annot(annot, device, matrix, cookie)
                annot = ml.pdf_next_annot(annot)
            ml.pdf_run_page_widgets(internal, device, matrix, cookie)
            ml.fz_close_device(device)
            result = mu.DisplayList(display)
        self.display_lists[key] = result
        if len(self.display_lists) > 8:
            self.display_lists.popitem(last=False)
        return result

    def render(self, page, scale, tile, rotation=0, hide_highlights=False):
        display = self._display_list(page, hide_highlights)
        matrix = mu.Matrix(scale, scale).prerotate(rotation)
        scaled = display.rect * matrix
        matrix.e -= scaled.x0
        matrix.f -= scaled.y0
        clip = mu.Rect(tile) * ~matrix
        pixmap = display.get_pixmap(matrix=matrix, clip=clip, colorspace=mu.csRGB, alpha=False)
        return pixmap.width, pixmap.height, pixmap.stride, pixmap.x, pixmap.y, pixmap.samples

    def update_rules(self, settings):
        self.analysis.update_rules(settings)

    def content_bounds(self, index):
        page = self.doc[index]
        entries = [tuple(mu.Rect(rect) * page.rotation_matrix) for kind, rect in page.get_bboxlog()
                   if kind in ("fill-text", "stroke-text", "fill-image", "stroke-path") and not mu.Rect(rect).is_empty]
        crop = mu.Rect(bounds(entries)) & page.rect if entries else page.rect
        return tuple(crop)

    def page_links(self, index):
        """Links of a page. MuPDF resolves each internal destination (fz_resolve_link_dest) to a page and a point in
        that page's coordinates, crop box and rotation applied; a coordinate the destination leaves open is NaN, and
        a destination that leaves both open (Fit, FitB, FitH null, XYZ null null) shows only the page."""
        page = self.doc[index]
        uris = []
        link = mu.mupdf.fz_load_links(page.this)
        while link.m_internal:
            uris.append(link.uri())
            link = link.next()
        result = []
        for link, uri in zip(page.get_links(), uris):
            if link["kind"] in (mu.LINK_GOTO, mu.LINK_NAMED):
                destination = mu.mupdf.ll_fz_resolve_link_dest(self.doc.this.m_internal, uri)
                target = destination.loc.page
                if not 0 <= target < self.doc.page_count:
                    continue
                x, y = destination.x, destination.y
                entry = {"box": tuple(link["from"]), "page": target,
                         "point": (0.0 if isnan(x) else x, 0.0 if isnan(y) else y)}
                if isnan(x) and isnan(y):
                    entry["page_only"] = True
                result.append(entry)
            elif link["kind"] == mu.LINK_URI:
                result.append({"box": tuple(link["from"]), "uri": link.get("uri", "")})
        return result

    @property
    def references(self):
        return self.analysis.references

    @property
    def figure_pages(self):
        return self.analysis.figure_pages

    @property
    def text_cache(self):
        return self.analysis.text_cache

    @property
    def citation_cache(self):
        return self.analysis.citation_cache

    def citation_at(self, page, x, y):
        return self.analysis.citation_at(page, x, y)

    def reference_step(self, budget_ms=None):
        return self.analysis.reference_step(budget_ms)

    def reference_targets(self, position, keys, ordered=False):
        return self.analysis.reference_targets(position, keys, ordered=ordered)

    def figure_step(self, budget_ms=None):
        return self.analysis.figure_step(budget_ms)

    def figure_targets(self, position, keys, ordered=True):
        return self.analysis.figure_targets(position, keys, ordered=ordered)

    def figure_nearby(self, position, keys):
        return self.analysis.figure_nearby(position, keys)

    def named_figure_target(self, position, page):
        return self.analysis.named_figure_target(position, page)

    def properties(self):
        return dict(self.doc.metadata or {}) | {"filename": str(self.path), "size": self.path.stat().st_size,
                                                "pages": self.doc.page_count}

    def fonts(self, index):
        return [(base, face, encoding, xref != 0 and extension not in ("n/a", ""))
                for xref, extension, face, base, _, encoding, *_ in self.doc.get_page_fonts(index, full=True)]

    def reload(self, password=None):
        backed_up = self.backed_up
        result = self.open(str(self.path), self.password if password is None else password)
        if "pages" in result:
            self.backed_up = backed_up
        return result

    def _analysis_document(self):
        """A copy of the opened file that is never edited, so it has no journal and may be written to freely."""
        if self.analysis_doc is None:
            doc = mu.open(self.temp)
            if doc.needs_pass and not doc.authenticate(self.password):
                doc.close()
                raise ValueError("PDF を開けませんでした。")
            self.analysis_doc = doc
        return self.analysis_doc

    def _analysis_page(self, index):
        page = self.doc[index]
        if not page.rotation:
            return page
        # PyMuPDF temporarily writes /Rotate during text extraction. Use the
        # immutable snapshot for that work so it doesn't enter the edit history.
        return self._analysis_document()[index]

    def markdown_pages(self, pages):
        """Markdown of the given 0-based pages. PyMuPDF4LLM runs without its ONNX layout model (use_layout(False))."""
        import pymupdf4llm

        pymupdf4llm.use_layout(False)
        doc = self._analysis_document()
        if self.markdown_headers is None:
            # Header levels come from all pages, so every chunk of one export agrees on them.
            self.markdown_headers = pymupdf4llm.IdentifyHeaders(doc, body_limit=1)
        # The legacy converter ignores header/footer and prints a notice about them.
        with redirect_stdout(io.StringIO()):
            return pymupdf4llm.to_markdown(doc, pages=[int(page) for page in pages], hdr_info=self.markdown_headers,
                                           header=False, footer=False, write_images=False, embed_images=False)

    def write_markdown(self, text, destination):
        """Write text as UTF-8 next to the destination first, then replace it, so a failure leaves the old file."""
        target = Path(destination)
        with NamedTemporaryFile(suffix=".md", dir=target.parent, delete=False) as handle:
            draft = Path(handle.name)
        try:
            draft.write_bytes(text.encode("utf-8"))
            self._replace_saved_file(draft, target, False)
        finally:
            draft.unlink(missing_ok=True)

    def text(self, index, *, quads=True):
        return self.analysis.text(index, quads=quads)

    def quick_text(self, index):
        return self.analysis.quick_text(index)

    def selection_page(self, index, first, last, origin=None):
        return self.analysis.selection_page(index, first, last, origin)

    def search(self, index, query, match_case, whole, match_marks, fuzzy=False):
        return self.analysis.search(index, query, match_case, whole, match_marks, fuzzy)

    def table_at(self, index, x, y):
        """The text of the smallest table under a displayed point, as tab-separated rows, or None.

        Tables are read from the never-edited copy: the table search may write to the page, and the edited
        document's journal must not see that."""
        page = self._analysis_document()[index]
        # find_tables reports boxes in the displayed (rotated) page space, so the point needs no conversion.
        point = mu.Point(x, y)

        def smallest(finder):
            tables = [table for table in finder.tables if mu.Point(point) in mu.Rect(table.bbox)]
            return min(tables, key=lambda table: mu.Rect(table.bbox).get_area(), default=None)

        table = smallest(page.find_tables(use_layout=False))
        if table is None:
            page = self._analysis_document()[index]  # a fresh page: the first search leaves state on the old one
            table = smallest(page.find_tables(union=True, refine=True))
        if table is None:
            return None
        rows = [["" if cell is None else " ".join(str(cell).split()) for cell in row] for row in table.extract()]
        return "\n".join("\t".join(row) for row in rows)

    def annotation_list(self, index: int | None = None):
        indices = range(self.doc.page_count) if index is None else (index,)
        result = []
        for page_index in indices:
            page = self.doc[page_index]
            for annot in page.annots(types=(mu.PDF_ANNOT_HIGHLIGHT,)):
                color = annot.colors["stroke"]
                if len(color) == 1:
                    color = color * 3
                if len(color) == 4:
                    cyan, magenta, yellow, black = color
                    color = tuple(1 - min(1, channel + black) for channel in (cyan, magenta, yellow))
                if len(color) != 3:
                    color = (1, 0.83, 0)
                hex_color = "#" + "".join(f"{round(255 * component):02x}" for component in color)
                vertices = annot.vertices or ()
                matrix = page.rotation_matrix
                quads = [tuple(tuple(mu.Point(*p) * matrix) for p in vertices[i:i + 4])
                         for i in range(0, len(vertices) - 3, 4)]
                result.append({"page": page_index, "xref": annot.xref, "comment": annot.info["content"],
                               "color": hex_color, "box": tuple(annot.bounds * matrix), "quads": quads,
                               "opacity": annot.opacity if annot.opacity >= 0 else 1.0})
        return result

    def _set_annotation(self, annot, color: str | None, comment: str | None):
        if color is not None:
            annot.set_colors(stroke=tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)))
        if comment is not None:
            annot.set_info(content=comment)
        annot.update()

    def _pdf(self):
        return mu.mupdf.pdf_document_from_fz_document(self.doc.this)

    def _annotation(self, page, xref):
        try:
            annot = page.load_annot(xref)
        except Exception as error:
            raise ValueError("注釈が見つかりません。") from error
        if annot is None or annot.type[0] != mu.PDF_ANNOT_HIGHLIGHT:
            raise ValueError("注釈が見つかりません。")
        return annot

    def _history_result(self, step, keys, value=None, discarded=()):
        for page, _ in keys:
            self.display_lists.pop((page, False), None)
        return {"value": value, "state": self.history[step][0], "undo": step > 0,
                "redo": step + 1 < len(self.history), "keys": keys, "discarded": discarded}

    def edit(self, command, args):
        step, _ = self.doc.journal_position()
        self.doc.journal_start_op(command)
        try:
            if command == "add_highlight":
                result = self.add_highlight(*args)
                keys = result
            elif command == "modify_highlight":
                result = self.modify_highlight(*args)
                keys = args[0]
            elif command == "resize_highlight":
                result = self.resize_highlight(*args)
                keys = {args[:2], (args[0], result)}
            else:
                raise ValueError(command)
        except Exception:
            mu.mupdf.pdf_abandon_operation(self._pdf())
            raise
        self.doc.journal_stop_op()
        current, _ = self.doc.journal_position()
        if current == step:
            return self._history_result(current, (), result)
        discarded = [state for state, _ in self.history[current:]]
        keys = tuple(keys)
        self.history[current:] = [(next(self.state_ids), keys)]
        return self._history_result(current, keys, result, discarded)

    def move_history(self, redo):
        step, steps = self.doc.journal_position()
        if (redo and step == steps) or (not redo and step == 0):
            return self._history_result(step, ())
        moved, keys = self.history[step + int(redo)]
        if redo:
            self.doc.journal_redo()
        else:
            self.doc.journal_undo()
        return self._history_result(step + (1 if redo else -1), keys, moved)

    def add_highlight(self, quads: dict, color: str, comment: str):
        added = []
        for index, points in quads.items():
            page = self.doc[index]
            annot = page.add_highlight_annot([mu.Quad(*quad) for quad in points])
            added.append((index, annot.xref))
            self._set_annotation(annot, color, comment)
        return added

    def modify_highlight(self, targets: list, color: str | None = None, comment: str | None = None,
                         delete: bool = False):
        page = None
        for index, xref in targets:
            if page is None or page.number != index:
                page = self.doc[index]
            annot = self._annotation(page, xref)
            if delete:
                page.delete_annot(annot)
            else:
                new_comment = comment if comment is not None and comment != annot.info["content"] else None
                new_color = color
                if color is not None:
                    rgb = annot.colors["stroke"]
                    if len(rgb) == 3 and color.lower() == "#" + "".join(f"{round(c * 255):02x}" for c in rgb):
                        new_color = None
                if new_color is not None or new_comment is not None:
                    self._set_annotation(annot, new_color, new_comment)

    def resize_highlight(self, index, xref, quads):
        page = self.doc[index]
        annot = self._annotation(page, xref)
        if not quads:
            return xref
        color, opacity, info, flags = annot.colors["stroke"], annot.opacity, annot.info, annot.flags
        blend = annot.blendmode
        new = page.add_highlight_annot([mu.Quad(*quad) for quad in quads])
        if color:
            new.set_colors(stroke=color)
        new.set_info({key: value for key, value in info.items()
                      if key in ("content", "title", "subject", "creationDate", "modDate")})
        new.set_flags(flags)
        new.update(opacity=opacity, blend_mode=blend)
        new_xref = new.xref
        page.delete_annot(annot)
        return new_xref

    def highlight_text(self, index: int, quads):
        from .selection import hyphenated_words, joined_text

        rectangles = [mu.Quad(*quad).rect for quad in quads]
        lines = self.text(index)
        rows = []
        for number, line in enumerate(lines):
            selected = []
            for glyph in line.glyphs:
                center = (glyph.box[0] + glyph.box[2]) / 2, (glyph.box[1] + glyph.box[3]) / 2
                if any(center in rectangle for rectangle in rectangles):
                    selected.append(glyph.text)
            if selected:
                rows.append((index, number, line, "".join(selected)))
        return joined_text(rows, hyphenated_words(lines))

    def _check_original(self):
        if _signature(self.path) != self.signature:
            raise ValueError("別のアプリで PDF が変更されました。名前を付けて保存してください。")

    def _backup(self, folder: Path, keep: int):
        if self.backed_up or not keep:
            return
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = folder / f"{stamp}-{self.path.name}"
        try:
            shutil.copy2(self.path, backup)
        except OSError:
            backup.unlink(missing_ok=True)
            raise
        self.backed_up = True
        for obsolete in sorted(folder.glob("????????-??????-??????-*.pdf"), reverse=True)[keep:]:
            obsolete.unlink(missing_ok=True)

    def _signature_needs_copy(self, incremental):
        ml = mu.mupdf
        root = ml.pdf_dict_gets(ml.pdf_trailer(self._pdf()), "Root")
        certification = ml.pdf_dict_gets(ml.pdf_dict_gets(root, "Perms"), "DocMDP")
        if not ml.pdf_is_null(certification):
            references = ml.pdf_dict_gets(certification, "Reference")
            for index in range(ml.pdf_array_len(references)):
                reference = ml.pdf_array_get(references, index)
                if ml.pdf_to_name(ml.pdf_dict_gets(reference, "TransformMethod")) == "DocMDP":
                    permission = ml.pdf_to_int(ml.pdf_dict_gets(ml.pdf_dict_gets(reference, "TransformParams"), "P"))
                    return not incremental or permission != 3
            return True
        if incremental:
            return False
        flags = self.doc.get_sigflags()
        return (flags >= 0 and bool(flags & 2)) or any(
            widget.is_signed for page in self.doc for widget in page.widgets(types=(mu.PDF_WIDGET_TYPE_SIGNATURE,)))

    def save(self, backup_directory: str, keep: int, destination: str | None = None,
             allow_signature_loss: bool = False):
        target = Path(destination).resolve() if destination else self.path
        overwrite = target == self.path
        step, _ = self.doc.journal_position()
        revision = self.history[step][0]
        if overwrite:
            if revision == self.saved_revision:
                return {"stamp": self.signature, "state": revision}
            self._check_original()
        incremental = self.doc.can_save_incrementally()
        if (overwrite or not allow_signature_loss) and self._signature_needs_copy(incremental):
            if overwrite:
                return {"signature_blocked": True}
            return {"confirm_signature_loss": True}
        if overwrite:
            self._backup(Path(backup_directory), keep)
        with NamedTemporaryFile(suffix=".pdf", dir=target.parent, delete=False) as handle:
            draft = Path(handle.name)
        try:
            self._write_draft(draft, incremental)
            self._replace_saved_file(draft, target, overwrite)
            if overwrite:
                self.signature = _signature(self.path)
                self.saved_revision = revision
            return {"stamp": self.signature, "state": revision}
        finally:
            draft.unlink(missing_ok=True)

    def _replace_saved_file(self, draft, target, overwrite):
        # A Windows file scanner can temporarily prevent atomic replacement.
        # Check the source again after each wait so a concurrent edit is safe.
        for delay in (0, .05, .1, .2, .4):
            if delay:
                sleep(delay)
            if overwrite:
                self._check_original()
            try:
                os.replace(draft, target)
                return
            except PermissionError as error:
                if getattr(error, "winerror", None) not in (5, 32, 33) or delay == .4:
                    raise

    def _write_draft(self, draft, incremental):
        # MuPDF may journal bookkeeping for xref streams during serialization.
        # Roll back that bookkeeping in the live document after writing the draft.
        pdf = self._pdf()
        incremental_sections = pdf.m_internal.num_incremental_sections
        self.doc.journal_start_op("Save PDF")
        try:
            if incremental:
                self.doc.save_snapshot(draft)
            else:
                # Skip PyMuPDF's pre-save catalog edits outside the annotation journal.
                options = mu.mupdf.PdfWriteOptions()
                options.do_encrypt = mu.PDF_ENCRYPT_KEEP
                options.dont_regenerate_id = 1
                mu.mupdf.pdf_save_document(pdf, str(draft), options)
        finally:
            # MuPDF 1.28.7 marks the live document's incremental xref sections as saved when it writes the draft.
            # The draft is a separate file, so the live document still needs them: without them, undoing an edit
            # made between two saves no longer restores it. Restore them before abandoning the operation.
            pdf.m_internal.num_incremental_sections = incremental_sections
            mu.mupdf.pdf_abandon_operation(pdf)

    def smoke(self, folder: str):
        root = Path(folder)
        source = root / "二段組の試験.pdf"
        with mu.open() as sample:
            for index in range(3):
                page = sample.new_page()
                page.insert_text((45, 35), "Journal Header")
                for line in range(5):
                    page.insert_text((45, 120 + line * 20), f"Left column {index + 1} line {line + 1}")
                    page.insert_text((340, 120 + line * 20), f"Right column {index + 1} line {line + 1}")
                page.insert_text((285, 810), str(index + 1))
            sample.save(source)
        self.open(str(source))
        for index in range(3):
            self.text(index)
            assert index not in self.analysis.layout_failures, "Local PP-DocLayout-S inference failed."
        assert any(self.analysis.layout_cache.values()), "PP-DocLayout-S returned no regions on the sample."
        assert self.search(0, "Left column", False, False, False), "The analyzed text was not searchable."
        pages = {index: self.analysis.text(index, navigation=True) for index in range(3)}
        assert all(page[0].kind for page in pages.values()), 'Running headers were not detected.'
        assert pages[0][5].text.startswith("Left column") and pages[0][6].text.startswith("Right column"), "Column order differs."
        selection = select(pages, (0, 1, 0), (2, 10, 18))
        assert set(selection.quads) == {0, 1, 2} and "Journal Header" not in selection.source, "Three-page selection differs."
        comment = "日本語の注釈"
        self.edit("add_highlight", (selection.quads, "#ffd400", comment))
        self.save(str(root / "backups"), 1)
        self.open(str(source))
        assert [item["comment"] for item in self.annotation_list()] == [comment] * 3, "Annotations did not survive reopen."
        assert len(tuple((root / "backups").glob("*.pdf"))) == 1, "The original PDF was not backed up."
        raster = self.render(0, 1.0, (0, 0, 500, 500))
        fixture = root / "文書内の参照.pdf"
        with mu.open() as sample:
            body = sample.new_page()
            body.insert_text((55, 90), "Figure 2.6 shows one result [1].")
            body.insert_text((55, 120), "The measurements are in Table I.")
            body.insert_text((55, 260), "Figure 2.6: A radar drawing.")
            refs = sample.new_page()
            refs.insert_text((55, 120), "Table I: Measurements.")
            refs.insert_text((55, 320), "References")
            refs.insert_text((55, 370), "[1] Smith, A. (2024). Radar measurements.")
            sample.save(fixture)
        self.open(str(fixture))
        for label, expected in (("Figure 2.6", "Figure 2.6:"), ("Table I", "Table I:"), ("[1]", "[1]")):
            rect = self.doc[0].search_for(label)[0]
            source = 0, (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
            marker = self.citation_at(*source)
            assert marker, f"The reference marker {label} was not detected."
            step = self.figure_step if marker.kind == "figure" else self.reference_step
            while not step():
                pass
            lookup = self.figure_targets if marker.kind == "figure" else self.reference_targets
            targets = lookup(source, marker.keys)
            assert (len(targets) == 1 and targets[0] and targets[0].label.startswith(expected)), label
        # PyMuPDF4LLM must be in the build and must run without the ONNX layout model.
        guide = root / "書き出しの試験.pdf"
        with mu.open() as sample:
            for number in range(2):
                page = sample.new_page()
                page.insert_text((55, 90), "Export Heading", fontsize=22)
                for line in range(6):
                    page.insert_text((55, 130 + line * 14), f"Body text of page {number + 1}, line {line + 1}.", fontsize=10)
            sample.save(guide)
        self.open(str(guide))
        markdown = self.markdown_pages([0, 1])
        assert "Export Heading" in markdown and "Body text of page 2, line 6." in markdown, "Markdown export failed."
        assert markdown.lstrip().startswith("#"), "Markdown export lost the heading level."
        self.write_markdown("# 試験\n", str(root / "書き出し.md"))
        assert (root / "書き出し.md").read_bytes() == "# 試験\n".encode("utf-8"), "The Markdown file differs."
        assert not any(name == "onnxruntime" or name.startswith("pymupdf.layout") for name in sys.modules), \
            "The ONNX layout model was loaded."
        return raster


def worker(pipe, working_directory):
    engines = {None: PdfEngine(working_directory)}
    try:
        while True:
            request = pipe.recv()
            if request is None:
                break
            name, arguments = request
            try:
                engine = engines[None]
                if name == "document":
                    identifier, name, arguments = arguments
                    if name == "open":
                        engine = engines.setdefault(identifier, PdfEngine(working_directory))
                    else:
                        engine = engines[identifier]
                    if name == "close":
                        engines.pop(identifier)
                pipe.send((getattr(engine, name)(*arguments), None))
            except Exception as error:
                pipe.send((None, str(error) or type(error).__name__))
    except (EOFError, BrokenPipeError):
        pass
    finally:
        for engine in engines.values():
            engine.close()
        pipe.close()
