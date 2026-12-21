"""Export pages of the open document as Markdown, a few pages at a time, in the PDF child process."""

from __future__ import annotations

import re

CHUNK = 6  # pages per request, so that rendering and other requests can run between chunks


def parse_pages(text, count):
    """0-based page numbers for text such as "1-5, 8, 10-". Empty text means every page. Raises ValueError."""
    text = text.strip()
    if not text:
        return list(range(count))
    pages = set()
    for part in re.split(r"[,，、\s]+", text):
        if not part:
            continue
        match = re.fullmatch(r"(\d*)\s*[-–—~〜～]\s*(\d*)", part)
        if match and (match[1] or match[2]):
            first, last = int(match[1] or 1), int(match[2] or count)
        elif part.isdigit():
            first = last = int(part)
        else:
            raise ValueError(part)
        if not 1 <= first <= last <= count:
            raise ValueError(part)
        pages.update(range(first - 1, last))
    return sorted(pages)


class MarkdownExport:
    """Collect Markdown chunk by chunk, then have the child process write the file (temporary file, then replace)."""

    def __init__(self, window, document, pages, destination):
        self.window, self.document, self.pages, self.destination = window, document, pages, destination
        self.parts = []
        self.done = 0

    def start(self):
        self.window.show_message(self.window.t("Markdown に書き出しています…", "Exporting to Markdown…"))
        self.step()

    def step(self):
        if self.done >= len(self.pages):
            self.document.request("write_markdown", ("\n".join(self.parts), self.destination), self.written, priority=3)
            return
        chunk = self.pages[self.done:self.done + CHUNK]
        self.document.request("markdown_pages", (chunk,), lambda text, error: self.received(chunk, text, error),
                              priority=3)

    def received(self, chunk, text, error):
        window = self.window
        if error or text is None:
            window.show_error(error or window.t("Markdown に書き出せませんでした。", "Could not export to Markdown."))
            return
        self.parts.append(text)
        self.done += len(chunk)
        window.show_message(window.t(f"Markdown に書き出しています… {self.done}／{len(self.pages)} ページ",
                                     f"Exporting to Markdown… {self.done} of {len(self.pages)} pages"))
        self.step()

    def written(self, result, error):
        window = self.window
        if error:
            window.show_error(error)
            return
        window.show_message(window.t(f"Markdown に書き出しました：{self.destination}",
                                     f"Exported to Markdown: {self.destination}"))
