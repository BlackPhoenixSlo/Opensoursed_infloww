from __future__ import annotations

from collections.abc import Callable
from typing import Any

Cut = Callable[[Any], Any]


def obj(*keys: str, nulls: bool = True, keep_empty: bool = True, **nested: Cut) -> Cut:
    subs = tuple(nested.items())

    def cut(v: Any) -> Any:
        if not isinstance(v, dict):
            return None
        if nulls:
            out = {k: v[k] for k in keys if k in v}
        else:
            out = {k: x for k in keys if (x := v.get(k)) is not None}
        for k, sub in subs:
            if k in v and (x := sub(v[k])) is not None:
                out[k] = x
        return out if out or keep_empty else None
    return cut


def filled(*keys: str) -> Cut:
    def cut(v: Any) -> Any:
        if not isinstance(v, dict):
            return None
        return {k: x for k in keys if (x := v.get(k))} or None
    return cut


def rows(row: Cut, keep_others: bool = False) -> Cut:
    def cut(v: Any) -> Any:
        if not isinstance(v, list):
            return None
        if keep_others:
            return [row(r) if isinstance(r, dict) else r for r in v]
        return [got for r in v if (got := row(r)) is not None]
    return cut


def page(row: Cut, *keys: str) -> Cut:
    listing = rows(row, keep_others=True)

    def cut(resp: Any) -> Any:
        key = next((k for k in keys if k in resp), None) if isinstance(resp, dict) else None
        out = None if key is None else listing(resp[key])
        return resp if out is None else {**resp, key: out}
    return cut


def avatar_thumbs(v: Any) -> Any:
    if not isinstance(v, dict):
        return None
    return {k: x for k in ("c50", "c144") if isinstance(x := v.get(k), str) and x} or None


VIDEO_SOURCES = filled("720", "240")
_links = rows(filled("url"))


def media_files(*dims: str, thumbs: bool = True) -> Cut:
    def variant(*keys: str, options: bool = False) -> Cut:
        def cut(v: Any) -> Any:
            if not isinstance(v, dict):
                return None
            get = v.get
            out = {"url": url} if (url := get("url")) else {}
            for k in keys:
                if (x := get(k)) is not None:
                    out[k] = x
            if options and (links := _links(get("options"))):
                out["options"] = links
            return out or None
        return cut
    plain = variant(*dims)
    cuts = {
        "thumb": plain,
        "preview": variant(*dims, options=True),
        "squarePreview": plain,
        "full": variant(*dims, "duration"),
        "source": plain,
        "drm": obj(keep_empty=False, manifest=filled("hls", "dash")),
    }
    if not thumbs:
        del cuts["thumb"], cuts["squarePreview"]
    return obj(keep_empty=False, **cuts)
