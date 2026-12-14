"""Settings + alert dedupe.

Persistence, in order of preference (Render's disk is ephemeral, so nothing important is kept on disk):
* Supabase row `arb:state` in table fra_records when SUPABASE_URL + SUPABASE_KEY are set;
* otherwise one bot message in the owner chat, NOT pinned (so the chat bar stays clean), edited in place; its
  message id is kept in the bot description for language code 'ie' (Interlingue), which no real client shows.
The owner id (when OWNER_CHAT_ID is not set) is kept in the bot description for language code 'ia'.
The old pinned state message is migrated on first start, then unpinned (and deleted once Supabase holds it).
A local JSON file is used for tests/smoke."""
from __future__ import annotations

import copy
import json
import logging
import time
from pathlib import Path

import config
from store import Store

log = logging.getLogger("state")
MARKER = "#arbscout-state"
OWNER_LANG = "ia"
OWNER_PREFIX = "arbscout-owner:"
MSG_LANG = "ie"
MSG_PREFIX = "arbscout-state-msg:"
STATE_ID = "arb:state"
DEFAULTS = {"bank": config.BANK_NGN, "min": config.MIN_MARGIN, "cbank": config.CBANK_USD,
            "crypto": config.CRYPTO_ON, "nft": config.NFT_ON, "sent": {}, "pin_id": None,
            "list_msg": None, "scan_msg": None, "bets": [], "subs": {}, "payinfo": "", "refs": {}, "plays": {},
            "min_v": 1}
# Keys saved with the state but without a default above (their modules build them on first use). Without this
# list a restart dropped them: Stars charges and prices, loyalty, USDT toggle/address, books switched off, the
# admin log and the alerts switch.
EXTRA_KEYS = ("stars", "usdt_on", "loyalty", "books_off", "pay", "pay_addr", "plans", "admin_log", "alerts_on")
# min_v: version of the saved minimum margin. Saved state from before v1 (2% era) is moved to MIN_MARGIN_V1 once.
MIN_V = 1
MIN_MARGIN_V1 = 1.0
MAX_SENT = 50
SENT_TTL = 4 * 86400


def should_alert(sent: dict, key: str, margin: float, step: float = 1.0) -> bool:
    prev = sent.get(key)
    return prev is None or margin >= prev[0] + step


def mark_sent(sent: dict, key: str, margin: float, now: float | None = None):
    now = time.time() if now is None else now
    sent[key] = [round(margin, 2), int(now)]
    for k in [k for k, v in sent.items() if now - v[1] > SENT_TTL]:
        del sent[k]
    if len(sent) > MAX_SENT:
        for k, _ in sorted(sent.items(), key=lambda kv: kv[1][1])[:len(sent) - MAX_SENT]:
            del sent[k]


class State:
    def __init__(self, path: str | None = None, store=None):
        self.owner: int | None = int(config.OWNER_CHAT_ID) if config.OWNER_CHAT_ID.lstrip("-").isdigit() else None
        self.data = copy.deepcopy(DEFAULTS)
        self.data["min"] = min(float(self.data["min"]), MIN_MARGIN_V1)   # a stale MIN_MARGIN=2 env var can't undo it
        self.path = Path(path) if path else None
        self.bot = None
        self.store = store if store is not None else (None if path else Store())
        self.backend = "file" if path else "telegram"

    @property
    def remote(self) -> bool:
        return bool(self.store is not None and getattr(self.store, "remote", False))

    def __getitem__(self, k):
        return self.data[k]

    def __setitem__(self, k, v):
        self.data[k] = v

    def plain(self) -> dict:
        return {k: v for k, v in self.data.items() if k != "pin_id"}

    def compact(self) -> str:
        return MARKER + "\n" + json.dumps(self.plain(), separators=(",", ":"))

    def load_dict(self, d: dict):
        for k in (*DEFAULTS, *EXTRA_KEYS):
            if k in d and k != "pin_id":
                self.data[k] = d[k]
        self.migrate(d)
        self.enforce_flags()

    def migrate(self, d: dict):
        """Owner lowered the sure-bet minimum from 2% to 1% (2026-12-14): saved state older than min_v 1 gets 1%."""
        try:
            v = int(d.get("min_v") or 0)
        except (TypeError, ValueError):
            v = 0
        if v < MIN_V:
            self.data["min"] = MIN_MARGIN_V1
            self.data["min_v"] = MIN_V

    def enforce_flags(self):
        """Saved state may still say crypto/nft = True from before; the config flags win, so they are never scanned."""
        if not config.CRYPTO_ON:
            self.data["crypto"] = False
        if not config.NFT_ON:
            self.data["nft"] = False

    def load_text(self, text: str) -> bool:
        if not text or not text.startswith(MARKER):
            return False
        try:
            d = json.loads(text[len(MARKER):].strip())
        except ValueError:
            return False
        self.load_dict(d)
        return True

    # ---- local file (tests / smoke)
    def load_file(self):
        if self.path and self.path.exists():
            self.load_text(self.path.read_text())

    def save_file(self):
        if self.path:
            self.path.write_text(self.compact())

    # ---- Telegram helpers
    async def _desc(self, lang) -> str:
        try:
            return (await self.bot.get_my_description(language_code=lang)).description or ""
        except Exception as e:  # noqa: BLE001
            log.warning("description read failed: %s", type(e).__name__)
            return ""

    async def _set_desc(self, lang, text):
        try:
            await self.bot.set_my_description(description=text, language_code=lang)
        except Exception as e:  # noqa: BLE001
            log.warning("description write failed: %s", type(e).__name__)

    async def _pointer(self) -> int | None:
        d = await self._desc(MSG_LANG)
        return int(d[len(MSG_PREFIX):]) if d.startswith(MSG_PREFIX) and d[len(MSG_PREFIX):].isdigit() else None

    async def _read_msg(self, mid: int) -> str:
        """The Bot API cannot fetch a message by id; editing its reply markup returns the message (with its text).
        Add a tiny button, read the text, remove the button."""
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        try:
            m = await self.bot.edit_message_reply_markup(
                chat_id=self.owner, message_id=mid,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("·", callback_data="noop")]]))
            await self.bot.edit_message_reply_markup(chat_id=self.owner, message_id=mid, reply_markup=None)
            return getattr(m, "text", "") or ""
        except Exception as e:  # noqa: BLE001
            log.warning("state message read failed: %s", type(e).__name__)
            return ""

    async def _unpin(self, mid):
        try:
            await self.bot.unpin_chat_message(chat_id=self.owner, message_id=mid)
        except Exception as e:  # noqa: BLE001
            log.warning("unpin failed: %s", type(e).__name__)

    async def _delete(self, mid) -> bool:
        try:
            await self.bot.delete_message(chat_id=self.owner, message_id=mid)
            return True
        except Exception as e:  # noqa: BLE001
            log.warning("delete old state message failed: %s", type(e).__name__)
            return False

    # ---- load / migrate
    async def load(self, bot=None):
        self.bot = bot
        if bot is None:
            return self.load_file()
        if self.remote:
            self.backend = "supabase"
        if self.owner is None:
            desc = await self._desc(OWNER_LANG)
            if desc.startswith(OWNER_PREFIX):
                self.owner = int(desc[len(OWNER_PREFIX):])
        if self.owner is None:
            return
        legacy_id, legacy_text, pinned = None, "", False
        try:
            pm = (await bot.get_chat(self.owner)).pinned_message
            if pm and pm.text and pm.text.startswith(MARKER):
                legacy_id, legacy_text, pinned = pm.message_id, pm.text, True
        except Exception as e:  # noqa: BLE001
            log.warning("pinned lookup failed: %s", type(e).__name__)
        if legacy_id is None:
            legacy_id = await self._pointer()
        if self.remote:
            self.backend = "supabase"
            try:
                rec = await self.store.get(STATE_ID)
            except Exception as e:  # noqa: BLE001
                log.warning("supabase state load failed (%s); using Telegram fallback", type(e).__name__)
                rec, self.backend = False, "telegram"
            if rec:
                self.load_dict(rec.get("data") or {})
            if rec is not False and legacy_id:
                if not rec:   # first run on Supabase: migrate the old message's settings
                    if not legacy_text:
                        legacy_text = await self._read_msg(legacy_id)
                    self.load_text(legacy_text)
                    if not await self.store.save(STATE_ID, STATE_ID, self.plain()):
                        log.warning("migration to supabase failed; keeping the old message")
                        if pinned:
                            await self._unpin(legacy_id)
                            await self._set_desc(MSG_LANG, f"{MSG_PREFIX}{legacy_id}")
                        self.data["pin_id"], self.backend = legacy_id, "telegram"
                        return
                    log.info("state migrated to supabase")
                if pinned:
                    await self._unpin(legacy_id)
                await self._delete(legacy_id)
                await self._set_desc(MSG_LANG, "")
            if rec is not False:
                return
        # Telegram fallback: unpinned message, id kept in the 'ie' description
        self.backend = "telegram"
        if legacy_id:
            if not legacy_text:
                legacy_text = await self._read_msg(legacy_id)
            self.load_text(legacy_text)
            self.data["pin_id"] = legacy_id
            if pinned:
                await self._unpin(legacy_id)
                await self._set_desc(MSG_LANG, f"{MSG_PREFIX}{legacy_id}")

    async def claim(self, chat_id: int):
        self.owner = chat_id
        if self.bot is not None and not config.OWNER_CHAT_ID:
            await self._set_desc(OWNER_LANG, f"{OWNER_PREFIX}{chat_id}")
        await self.save()

    async def save(self):
        if self.bot is None:
            return self.save_file()
        if self.owner is None:
            return
        if self.backend == "supabase" and self.remote:
            if await self.store.save(STATE_ID, STATE_ID, self.plain()):
                return
            log.warning("supabase save failed; writing the Telegram fallback message")
        text = self.compact()
        try:
            if self.data.get("pin_id"):
                try:
                    await self.bot.edit_message_text(text, chat_id=self.owner, message_id=self.data["pin_id"])
                    return
                except Exception as e:  # noqa: BLE001
                    if "not modified" in str(e).lower():
                        return
            m = await self.bot.send_message(self.owner, text, disable_notification=True)
            self.data["pin_id"] = m.message_id
            await self._set_desc(MSG_LANG, f"{MSG_PREFIX}{m.message_id}")
        except Exception as e:  # noqa: BLE001
            log.warning("state save failed: %s", type(e).__name__)
