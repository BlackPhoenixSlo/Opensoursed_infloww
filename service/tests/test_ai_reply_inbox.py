from datetime import datetime, timedelta
import unittest

import _harness  # noqa: F401 — standard test path and isolated environment
from sqlalchemy import create_engine, insert, select

from ai_reply_inbox import recent_ai_threads
from db.models import Chat, Message


class AiReplyInboxTest(unittest.TestCase):
    def test_only_recorded_bot_replies_rank_threads_inside_the_window_and_scope(self):
        now = datetime(2026, 12, 8, 12)
        engine = create_engine("sqlite://")
        Chat.__table__.create(engine)
        Message.__table__.create(engine)

        def message(account, fan, mid, minutes, *, kind="full_ai_chat", direction="out", unsent=False, mass=None):
            return dict(account_id=account, fan_id=fan, message_id=mid,
                        created_at=now - timedelta(minutes=minutes), automation_kind=kind,
                        direction=direction, is_unsent=unsent, mass_run_id=mass)

        with engine.begin() as c:
            c.execute(insert(Chat), [
                dict(account_id=account, fan_id=fan, last_message_at=now - timedelta(minutes=fan))
                for account, fan in [("a", 1), ("a", 2), ("a", 3), ("a", 4), ("a", 5),
                                     ("a", 6), ("a", 7), ("a", 8), ("b", 1), ("outside", 9)]
            ])
            c.execute(insert(Message), [
                message("a", 1, 1, 300), message("a", 1, 2, 60),
                message("a", 1, 3, 1, kind=None),
                message("a", 2, 4, 1440),
                message("a", 3, 5, 1441),
                message("a", 4, 6, 2, kind=None),
                message("a", 5, 7, 3, kind="welcome"),
                message("a", 6, 8, 4, direction="in"),
                message("a", 7, 9, 5, unsent=True),
                message("a", 8, 10, 6, mass=10),
                message("b", 1, 11, 30),
                message("outside", 9, 12, 1),
            ])
            stmt = select(Chat.account_id, Chat.fan_id, Chat.last_message_at).where(Chat.hidden_locally.is_(False))
            ranked = recent_ai_threads(stmt, ["a", "b"], now)
            rows = c.execute(ranked).all()
            self.assertEqual([(r.account_id, r.fan_id) for r in rows], [("b", 1), ("a", 1), ("a", 2)])
            self.assertEqual(rows[1].ai_reply_at, now - timedelta(minutes=60))
            self.assertEqual(rows[1].last_message_at, now - timedelta(minutes=1))
            self.assertEqual(c.execute(ranked.limit(1).offset(1)).one(), rows[1])
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
