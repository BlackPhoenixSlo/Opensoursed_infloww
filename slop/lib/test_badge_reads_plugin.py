from __future__ import annotations

import asyncio
import importlib
import sys
import types

import pytest

class _App:
    def __init__(self):
        self.startup = []

    def on_event(self, name):
        assert name == "startup"
        return self.startup.append


def test_startup_starts_badge_reads(monkeypatch: pytest.MonkeyPatch):
    plugin = importlib.import_module("slop.lib.badge_reads_relay")
    calls = []
    monkeypatch.setitem(sys.modules, "badge_reads", types.SimpleNamespace(start=lambda: calls.append(1)))
    app = _App()
    plugin.wire(app, None, None)
    for hook in app.startup:
        asyncio.run(hook())
    assert calls == [1]
