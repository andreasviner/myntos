"""Shared multi-page A4 flow writer over :class:`_Page` for statutory reports."""

from __future__ import annotations

from .canvas import _Page
from .metrics import MARGIN, PAGE_HEIGHT, PAGE_WIDTH, wrap

CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
RIGHT_X = PAGE_WIDTH - MARGIN


class PdfFlowWriter:
    """Simple multi-page flow writer with running headers and section headings."""

    def __init__(self, title: str, subtitle: str, *, bottom_margin_pad: float = 24) -> None:
        self._title = title
        self._subtitle = subtitle
        self._bottom_margin_pad = bottom_margin_pad
        self.pages: list[_Page] = []
        self.y = 0.0
        self._new_page(first=True)

    @property
    def page(self) -> _Page:
        return self.pages[-1]

    def _new_page(self, *, first: bool = False) -> None:
        p = _Page()
        self.pages.append(p)
        top = PAGE_HEIGHT - MARGIN
        if first:
            p.text(MARGIN, top, self._title, size=15, bold=True)
            p.text(MARGIN, top - 18, self._subtitle, size=9.5)
            p.line(MARGIN, top - 28, RIGHT_X, width=0.8, grey=0.35)
            self.y = top - 46
        else:
            p.text(MARGIN, top, self._title, size=9, bold=True)
            p.right(RIGHT_X, top, self._subtitle, size=8.5)
            p.line(MARGIN, top - 8, RIGHT_X, width=0.5, grey=0.7)
            self.y = top - 26

    def ensure(self, height: float) -> None:
        if self.y - height < MARGIN + self._bottom_margin_pad:
            self._new_page()

    def heading(self, text: str, *, space_before: float = 10) -> None:
        self.y -= space_before
        self.ensure(24)
        self.page.text(MARGIN, self.y, text, size=11, bold=True)
        self.page.line(MARGIN, self.y - 4, RIGHT_X, width=0.5, grey=0.65)
        self.y -= 18

    def paragraph(self, text: str, *, size: float = 9, leading: float = 13) -> None:
        for para in text.split("\n"):
            stripped = para.strip()
            if not stripped:
                self.y -= leading * 0.5
                continue
            for line in wrap(stripped, size, CONTENT_WIDTH):
                self.ensure(leading)
                self.page.text(MARGIN, self.y, line, size=size)
                self.y -= leading
