from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
from functools import lru_cache
from html.parser import HTMLParser

from of_restricted_words import STATIC_REWRITES, double_vowel, word_re

log = logging.getLogger("of-relay.learned-words")

_MAX_WORDS = 500
_MAX_PER_REFUSAL = 3
_RELOAD_S = 600
_BLOCK = {"p", "br", "div"}
_MESSAGE_PATH = re.compile(r"/chats/\d+/messages$|/messages/queue(?:/\d+)?$")

_lock = threading.Lock()
_words: dict[str, str] = {}
_pending: dict[tuple[str, str | None], str] = {}
_generation = 0
_logged: set[str] = set()
_loop: asyncio.AbstractEventLoop | None = None


def enabled() -> bool:
    return os.environ.get("OF_LEARNED_WORDS", "1").strip().lower() not in ("0", "off", "false", "no")


def snapshot() -> frozenset[str]:
    with _lock:
        return frozenset(_words.values()) if enabled() else frozenset()


class _Marks(HTMLParser):

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.text: list[str] = []
        self.stack: list[tuple[str, int]] = []
        self.marks: list[tuple[tuple[str, str], list[str]]] = []

    def handle_starttag(self, tag, attrs):
        if tag in _BLOCK:
            self.text.append(" ")
            return
        self.stack.append((tag, len(self.marks)))
        self.marks.append(((tag, " ".join(sorted((dict(attrs).get("class") or "").split()))), []))

    def handle_endtag(self, tag):
        if tag in _BLOCK:
            self.text.append(" ")
            return
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        self.text.append(data)
        for _, i in self.stack:
            self.marks[i][1].append(data)


def _parse(html: str) -> _Marks:
    p = _Marks()
    p.feed(html or "")
    p.close()
    return p


def _norm(s: str) -> str:
    return " ".join(s.replace("\xa0", " ").split()).casefold()


def _clean(word: str) -> str | None:
    w = " ".join(re.sub(r"^[\W_]+|[\W_]+$", "", word.replace("\xa0", " ")).split()).lower()
    if not (3 <= len(w) <= 32) or len(w.split()) > 3 or sum(c.isalpha() for c in w) < 3:
        return None
    return w


def highlight_of(body_text: str | None) -> str | None:
    try:
        data = json.loads(body_text or "")
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    errors = data.get("errors") if isinstance(data.get("errors"), dict) else {}
    err = data.get("error") if isinstance(data.get("error"), dict) else {}
    said = [str(err.get("message") or ""), *map(str, errors.get("text") or [])]
    if not any("restricted words" in s.lower() for s in said):
        return None
    hl = errors.get("textHighLight")
    return str(hl[0]) if isinstance(hl, list) and hl else ""


# The marker is whatever element OF wrapped round the word: a tag+class that our own text did not carry. Plain text must match or nothing is learned.
def refusal_words(highlight: str, sent_html: str) -> list[str]:
    got, sent = _parse(highlight), _parse(sent_html)
    if not highlight or _norm("".join(got.text)) != _norm("".join(sent.text)):
        return []
    ours = {sig for sig, _ in sent.marks}
    new = {sig for sig, _ in got.marks if sig not in ours}
    if len(new) != 1:
        return []
    marked = {w.casefold(): w for sig, buf in got.marks if sig in new if (w := _clean("".join(buf)))}
    words = list(marked.values())
    return words if len(words) <= _MAX_PER_REFUSAL else []


def note_refusal(account_id: str | None, path: str, json_body: dict | None, status: int,
                 body_text: str | None) -> list[str] | None:
    """None: not OF's restricted-words refusal of a message. Else the word(s) OF marked ([] if none found)."""
    if status != 400 or not enabled() or not _MESSAGE_PATH.search(path or ""):
        return None
    sent = (json_body or {}).get("text")
    if not isinstance(sent, str) or (hl := highlight_of(body_text)) is None:
        return None
    words = refusal_words(hl, sent)
    if not words:
        key = f"unparsed:{_norm(hl)}"
        if key not in _logged and len(_logged) < 5000:
            _logged.add(key)
            log.warning("of_restricted_unparsed account=%s highlight=%s", account_id, hl[:4000])
        return []
    fresh = []
    for w in words:
        if _is_rewrite(w):
            if f"loop:{w}" not in _logged:
                _logged.add(f"loop:{w}")
                log.warning("of_restricted_rewrite_failed word=%r account=%s", w, account_id)
            continue
        if _add(w, account_id):
            fresh.append(w)
    if fresh:
        _persist(fresh, account_id)
    return words


def _is_rewrite(word: str) -> bool:
    key = word.casefold()
    return key in STATIC_REWRITES or key in _learned_rewrites(snapshot())


@lru_cache(maxsize=1)
def _learned_rewrites(words: frozenset[str]) -> frozenset[str]:
    return frozenset(double_vowel(w).casefold() for w in words)


_learned_re = lru_cache(maxsize=1)(word_re)


def learned_re() -> re.Pattern | None:
    return _learned_re(snapshot())


def _add(word: str, account_id: str | None) -> bool:
    global _generation
    key = word.casefold()
    with _lock:
        pending_key = (key, account_id)
        if pending_key in _pending or len(_pending) >= _MAX_WORDS:
            return False
        new = key not in _words
        if new and len(_words) >= _MAX_WORDS:
            return False
        _words.setdefault(key, word)
        _pending[pending_key] = word
        _generation += 1
    if new:
        log.warning("of_learned_word word=%r account=%s", word, account_id)
    return True


def _replace(words, *, since: int | None = None) -> None:
    global _generation
    with _lock:
        if since is not None and since != _generation:
            return
        new = {word.casefold(): word for word in _pending.values()}
        for word in words:
            if len(new) >= _MAX_WORDS:
                break
            if word:
                new.setdefault(word.casefold(), word)
        if new != _words:
            _words.clear()
            _words.update(new)
            _generation += 1


def _settled(words: list[str], account_id: str | None) -> None:
    global _generation
    with _lock:
        for word in words:
            _pending.pop((word.casefold(), account_id), None)
        _generation += 1


def _persist(words: list[str], account_id: str | None) -> None:
    loop = _loop
    if loop is not None and not loop.is_closed():
        write = _save(words, account_id)
        try:
            asyncio.run_coroutine_threadsafe(write, loop)
            return
        except RuntimeError:
            write.close()
    _settled(words, account_id)
    log.warning("of_learned_word persist skipped account=%s count=%d", account_id, len(words))


async def _save(words: list[str], account_id: str | None) -> None:
    from sqlalchemy import select

    from db.models import OFLearnedWord, OFLearnedWordAgency, UserAccount
    from db.of_writer import immediate_session

    try:
        async with immediate_session() as s:
            owners = (await s.scalars(select(UserAccount.user_id).where(
                UserAccount.account_id == account_id
            ).limit(2))).all()
            agency = owners[0] if len(owners) == 1 else None
            existing = (await s.scalars(select(OFLearnedWord.word))).all()
            by_key = {word.casefold(): word for word in existing}
            remaining = max(0, _MAX_WORDS - len(existing))
            fresh = [w for w in words if w.casefold() not in by_key][:remaining]
            s.add_all(OFLearnedWord(word=w, account_id=str(account_id or "")) for w in fresh)
            if agency is not None:
                if fresh:
                    await s.flush()
                by_key.update((w.casefold(), w) for w in fresh)
                linked_words = [by_key[w.casefold()] for w in words if w.casefold() in by_key]
                linked = set((await s.scalars(select(OFLearnedWordAgency.word).where(
                    OFLearnedWordAgency.agency_user_id == agency,
                    OFLearnedWordAgency.word.in_(linked_words),
                ))).all())
                s.add_all(OFLearnedWordAgency(word=w, agency_user_id=agency)
                          for w in linked_words if w not in linked)
    except Exception:
        log.warning("of_learned_word save failed account=%s count=%d", account_id, len(words), exc_info=True)
    finally:
        _settled(words, account_id)


async def load() -> None:
    global _loop
    _loop = asyncio.get_running_loop()
    from sqlalchemy import select

    from db.engine import get_session
    from db.models import OFLearnedWord
    with _lock:
        generation = _generation
    try:
        async with get_session() as s:
            words = (await s.scalars(select(OFLearnedWord.word)
                                     .order_by(OFLearnedWord.created_at, OFLearnedWord.word))).all()
        _replace(words, since=generation)
    except Exception:
        log.warning("of_learned_words load failed", exc_info=True)


async def reload_loop() -> None:
    while True:
        await load()
        await asyncio.sleep(_RELOAD_S)
