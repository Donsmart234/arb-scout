"""Parimatch Nigeria has closed: parimatch.ng shows "Sorry, we're closed" (checked 2026-12-13), and parimatch.com
answers 403 from outside its licensed markets. A Nigerian member can't bet there, so the book makes no requests and
always reports why. Remove it from books.ALL if it is never coming back."""
from __future__ import annotations

from books.base import Book
from net import Blocked

REASON = "Parimatch Nigeria has closed (parimatch.ng: \"Sorry, we're closed\"); nothing to read"


class Parimatch(Book):
    name = "Parimatch"

    async def fetch(self, http, sports=None):
        raise Blocked(REASON)
