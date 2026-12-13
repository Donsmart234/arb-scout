"""Live 'loading screen' for manual scans: one Telegram message edited in place (throttled)."""
from __future__ import annotations

import asyncio
import logging
import time
from html import escape as esc

import config

log = logging.getLogger("progress")
BAR_LEN = 10
ICONS = {"ok": "✅", "blocked": "⛔", "nodata": "⚠️", "running": "⏳", "pending": "▫️"}
WORD = {"blocked": "blocked", "nodata": "no data"}


def bar(frac: float, n: int = BAR_LEN) -> str:
    frac = max(0.0, min(1.0, frac))
    full = int(round(frac * n))
    return "▰" * full + "▱" * (n - full) + f" {int(round(frac * 100))}%"


def _fmt_elapsed(sec: float) -> str:
    sec = int(round(sec))
    return f"{sec // 60}m {sec % 60:02d}s" if sec >= 60 else f"{sec}s"


def format_progress(title: str, sources: list[dict], elapsed: float) -> str:
    """sources: [{name, state: pending|running|ok|blocked|nodata, count, unit, note}] in display order."""
    done = sum(1 for s in sources if s["state"] in ("ok", "blocked", "nodata"))
    total = max(1, len(sources))
    running = [s["name"] for s in sources if s["state"] == "running"]
    now = ", ".join(running) if running else ("finishing…" if done < total else "done")
    lines = [f"<b>{esc(title)}</b>",
             f"<code>{bar(done / total)}</code>",
             f"Now: <b>{esc(now)}</b> · ⏱ {_fmt_elapsed(elapsed)} · {done}/{len(sources)}",
             ""]
    for s in sources:
        st, name = s["state"], esc(s["name"])
        if st == "ok":
            cnt = s.get("count")
            what = f"{cnt} {s.get('unit', '')}".rstrip() if cnt is not None else s.get("unit", "")
            lines.append(f"✅ {name} · {esc(what)}")
        elif st in ("blocked", "nodata"):
            note = f" ({esc(s['note'])})" if s.get("note") else ""
            lines.append(f"{'⛔' if st == 'blocked' else '⚠️'} {name} · {WORD[st]}{note}")
        elif st == "running":
            lines.append(f"⏳ {name}…")
        else:
            lines.append(f"▫️ <i>{name}</i>")
    return "\n".join(lines)


class Progress:
    """Collects per-source state; calls `on_change` (sync) whenever something changes."""

    def __init__(self, title: str, names: list[str], on_change=None):
        self.title = title
        self.t0 = time.monotonic()
        self.sources = {n: {"name": n, "state": "pending", "count": 0, "unit": "", "note": ""} for n in names}
        self.on_change = on_change

    def add(self, name):
        self.sources.setdefault(name, {"name": name, "state": "pending", "count": 0, "unit": "", "note": ""})

    def start(self, name):
        self.add(name)
        self.sources[name]["state"] = "running"
        self._changed()

    def done(self, name, state: str, count: int = 0, unit: str = "", note: str = ""):
        self.add(name)
        if state == "ok" and count == 0:
            state, note = "nodata", note or "0 read"
        self.sources[name].update(state=state, count=count, unit=unit, note=note[:40])
        self._changed()

    def text(self) -> str:
        return format_progress(self.title, list(self.sources.values()), time.monotonic() - self.t0)

    def summary_counts(self):
        ok = [s["name"] for s in self.sources.values() if s["state"] == "ok"]
        bad = [s["name"] for s in self.sources.values() if s["state"] in ("blocked", "nodata")]
        return ok, bad

    def _changed(self):
        if self.on_change:
            self.on_change()


class LiveMessage:
    """Edits one message at most every `interval` seconds; the last state is always flushed."""

    def __init__(self, bot, chat_id, message_id, render, interval: float = 2.0):
        self.bot, self.chat_id, self.message_id = bot, chat_id, message_id
        self.render, self.interval = render, interval
        self.last = 0.0
        self.last_text = ""
        self._task: asyncio.Task | None = None
        self._closed = False

    def poke(self):
        if self._closed or (self._task and not self._task.done()):
            return
        self._task = asyncio.get_running_loop().create_task(self._flush_later())

    async def _flush_later(self):
        wait = self.interval - (time.monotonic() - self.last)
        if wait > 0:
            await asyncio.sleep(wait)
        if not self._closed:
            await self._edit(self.render())

    async def _edit(self, text, **kw):
        if text == self.last_text and not kw:
            return
        try:
            await self.bot.edit_message_text(text, chat_id=self.chat_id, message_id=self.message_id,
                                             parse_mode="HTML", disable_web_page_preview=True, **kw)
            self.last_text = text
        except Exception as e:  # noqa: BLE001
            if "not modified" not in str(e).lower():
                log.warning("progress edit failed: %s", type(e).__name__)
                m = str(e).lower()
                if "retry after" in m or "flood" in m:
                    self.last = time.monotonic() + 3
                    return
        self.last = time.monotonic()

    def stop(self):
        """Stop live edits without a final edit (caller edits the message itself)."""
        self._closed = True
        if self._task and not self._task.done():
            self._task.cancel()

    async def finish(self, text, **kw):
        self._closed = True
        if self._task and not self._task.done():
            self._task.cancel()
        wait = self.interval - (time.monotonic() - self.last)
        if wait > 0:
            await asyncio.sleep(wait)
        await self._edit(text, **kw)


class ScanLog(Progress):
    """Progress that also keeps a terminal-style log for the Mini App (polled by the page)."""

    def __init__(self, names: list[str]):
        super().__init__("scan", names)
        self.lines: list[dict] = []
        self.finished = False
        self.failed = False
        self.log("sys", f"{config.BRAND.lower()} scan --sources {len(names)}")
        self.log("sys", "queue: " + ", ".join(names))

    def log(self, kind: str, text: str):
        self.lines.append({"t": round(time.monotonic() - self.t0, 2), "k": kind, "x": text})

    def start(self, name):
        if self.sources.get(name, {}).get("state") != "running":
            self.log("run", f"GET  {name}")
        super().start(name)

    def done(self, name, state: str, count: int = 0, unit: str = "", note: str = ""):
        super().done(name, state, count, unit, note)
        s = self.sources[name]
        if s["state"] == "ok":
            what = f"{s['count']} {s['unit']}".strip() if s["count"] is not None else s["unit"]
            self.log("ok", f"200  {name}  {what}")
        else:
            self.log("err" if s["state"] == "blocked" else "warn",
                     f"{'ERR' if s['state'] == 'blocked' else 'NIL'}  {name}  {s['note'] or s['state']}")

    def finish(self, summary: dict | None, deals: list | None = None, error: str = ""):
        if error:
            self.failed = True
            self.log("err", f"scan aborted: {error}")
        else:
            summary = summary or {}
            self.log("sys", f"matched {summary.get('events', 0)} events, {summary.get('prices', 0)} prices")
            for d in (deals or [])[:6]:
                self.log("hit", f"#{d.num}  {d.margin:+.2f}%  {d.title}")
            self.log("sys", f"done in {summary.get('seconds', 0):.1f}s  ·  {len(deals or [])} deal(s)")
        self.finished = True
