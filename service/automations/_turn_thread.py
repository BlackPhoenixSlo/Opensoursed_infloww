from __future__ import annotations

from collections.abc import Collection, Iterable

ALREADY_SENT = "YOU (already sent)"
MEANWHILE = "FAN (he said meanwhile)"
BUBBLE_JOIN = " / "


def turn_thread(messages: Iterable[tuple[str, str]], already_sent: Collection[int] = (),
                replan_from: int | None = None) -> str:
    first_sent = min(already_sent, default=None) if replan_from is None else replan_from
    lines: list[str] = []
    run: list[str] = []
    run_after = False

    def flush() -> None:
        if run:
            lines.append(f"{MEANWHILE if run_after else 'FAN'}: {BUBBLE_JOIN.join(run)}")
            run.clear()

    for i, (direction, text) in enumerate(messages):
        if direction == "in":
            if not text:
                continue
            if not run:
                run_after = first_sent is not None and i > first_sent
            run.append(text)
            continue
        flush()
        if text:
            lines.append(f"{ALREADY_SENT if i in already_sent else 'YOU'}: {text}")
    flush()
    return "\n".join(lines)
