from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

NOTES_MAX = 5000
NICKNAME_MAX = 30


class NotesFakeMixin:

    def _notes(self, c: Any, fan: str, method: str, body: Any) -> Any:
        from fake_fanvue_base import _Response

        if fan not in c.fans:
            return _Response(404, {"error": "not_found"})
        f = c.fans[fan]
        if method == "PUT":
            text = body.get("notes") if isinstance(body, dict) else None
            if not isinstance(body, dict) or set(body) != {"notes"} or \
                    not (text is None or isinstance(text, str) and len(text) <= NOTES_MAX):
                return _Response(400, {"error": "validation_failed"})
            f["notes"], f["notesUpdatedAt"] = text or None, datetime.now(timezone.utc).isoformat()
        return _Response(200, {"notes": f.get("notes"), "updatedAt": f.get("notesUpdatedAt")})
