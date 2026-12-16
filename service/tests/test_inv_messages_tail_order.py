import _harness

import relay_cache
import server


async def case_get_messages_tail_cache_separates_asc_and_desc():
    calls: list[str] = []

    class _FakeClient:
        user_id = None

        def get_messages(self, chat_id, limit=10, before_id=None, order="desc", peek=False):
            calls.append(order)
            return {"list": [{"id": 1 if order == "asc" else 2, "text": order}]}

    orig_aid = server._current_aid
    orig_client = server._get_client
    orig_stamp = server.stamp_rest_media_dims
    orig_persist = server.persist_rest_media_dims
    relay_cache.invalidate("get_messages_tail", "acc_tail_ord")
    try:
        server._current_aid = lambda: "acc_tail_ord"
        server._get_client = lambda: _FakeClient()
        async def _noop(*_a, **_kw):
            return None
        server.stamp_rest_media_dims = _noop
        server.persist_rest_media_dims = _noop

        r_desc = await server.get_messages(123, limit=10, before_id="999", order="desc", refresh=False, peek=False)
        r_asc = await server.get_messages(123, limit=10, before_id="999", order="asc", refresh=False, peek=False)
        assert calls == ["desc", "asc"], calls
        assert r_desc["list"][0]["text"] == "desc", r_desc
        assert r_asc["list"][0]["text"] == "asc", r_asc
    finally:
        server._current_aid = orig_aid
        server._get_client = orig_client
        server.stamp_rest_media_dims = orig_stamp
        server.persist_rest_media_dims = orig_persist
        relay_cache.invalidate("get_messages_tail", "acc_tail_ord")


_harness.run()
