"""Settings + alert dedupe. Zero-cost persistence on Telegram itself:

* state JSON lives in one bot message in the owner chat, pinned silently, edited in place;
* the owner id (when OWNER_CHAT_ID is not set) is kept in the bot's description for language code 'ia'
  (Interlingua), which only Interlingua clients would ever display.
Render's disk is ephemeral, so nothing important is kept on disk. A local JSON file is used for tests/smoke."""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import config

log = logging.getLogger("state")
MARKER = "#arbscout-state"
OWNER_LANG = "ia"
OWNER_PREFIX = "arbscout-owner:"
DEFAULTS = {"bank": config.BANK_NGN, "min": config.MIN_MARGIN, "cbank": config.CBANK_USD,
            "crypto": config.CRYPTO_ON, "nft": config.NFT_ON, "sent": {}, "pin_id": None}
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
    def __init__(self, path: str | None = None):
        self.owner: int | None = int(config.OWNER_CHAT_ID) if config.OWNER_CHAT_ID.lstrip("-").isdigit() else None
        self.data = dict(DEFAULTS, sent={})
        self.path = Path(path) if path else None
        self.bot = None

    def __getitem__(self, k):
        return self.data[k]

    def __setitem__(self, k, v):
        self.data[k] = v

    def compact(self) -> str:
        d = {k: v for k, v in self.data.items() if k != "pin_id"}
        return MARKER + "\n" + json.dumps(d, separators=(",", ":"))

    def load_text(self, text: str) -> bool:
        if not text or not text.startswith(MARKER):
            return False
        try:
            d = json.loads(text[len(MARKER):].strip())
        except ValueError:
            return False
        for k in DEFAULTS:
            if k in d and k != "pin_id":
                self.data[k] = d[k]
        return True

    # ---- local file (tests / smoke)
    def load_file(self):
        if self.path and self.path.exists():
            self.load_text(self.path.read_text())

    def save_file(self):
        if self.path:
            self.path.write_text(self.compact())

    # ---- Telegram
    async def load(self, bot=None):
        self.bot = bot
        if bot is None:
            return self.load_file()
        if self.owner is None:
            try:
                desc = (await bot.get_my_description(language_code=OWNER_LANG)).description or ""
                if desc.startswith(OWNER_PREFIX):
                    self.owner = int(desc[len(OWNER_PREFIX):])
            except Exception as e:  # noqa: BLE001
                log.warning("owner lookup failed: %s", type(e).__name__)
        if self.owner is None:
            return
        try:
            chat = await bot.get_chat(self.owner)
            pm = chat.pinned_message
            if pm and pm.text and self.load_text(pm.text):
                self.data["pin_id"] = pm.message_id
        except Exception as e:  # noqa: BLE001
            log.warning("state load failed: %s", type(e).__name__)

    async def claim(self, chat_id: int):
        self.owner = chat_id
        if self.bot is not None and not config.OWNER_CHAT_ID:
            try:
                await self.bot.set_my_description(description=f"{OWNER_PREFIX}{chat_id}", language_code=OWNER_LANG)
            except Exception as e:  # noqa: BLE001
                log.warning("owner persist failed: %s", type(e).__name__)
        await self.save()

    async def save(self):
        if self.bot is None:
            return self.save_file()
        if self.owner is None:
            return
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
            await self.bot.pin_chat_message(self.owner, m.message_id, disable_notification=True)
        except Exception as e:  # noqa: BLE001
            log.warning("state save failed: %s", type(e).__name__)
