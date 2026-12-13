#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

SERVICE = Path(__file__).resolve().parents[1]

DEFERRED_MODULES = (
    "mcp_api",
    "ultra_schema",
    "stats",
    "stats_ops",
    "vault_ai_api",
    "assistant_draft",
    "of_stats_api",
    "bio_pages.admin",
    "s4s_api",
    "full_ai_api",
    "remote_login_api",
    "trial_links_api",
    "shifts_api",
    "clock_api",
    "push_api",
    "support_hub",
    "db_overview",
    "leak_tracker_api",
    "autoreply_config_api",
    "unconfirmed_sends_api",
    "scripts_import_api",
    "mass_queue_api",
    "vault_import_api",
    "proxies_admin_api",
    "tx_ingest_admin_api",
)


def _fresh_import_probe(code: str) -> dict:
    env = {
        **os.environ,
        "CHATTERLY_TEST_MODE": "1",
        "PYTHONPATH": str(SERVICE),
    }
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert proc.returncode == 0, f"probe failed ({proc.returncode}):\n{proc.stderr}\n{proc.stdout}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


def case_boot_imports_exclude_secondary_routers():
    probe = f"""
import json, sys
import server
loaded = [m for m in {DEFERRED_MODULES!r} if m in sys.modules]
eager_routes = len(server.app.router.routes)
print(json.dumps({{"loaded": loaded, "eager_routes": eager_routes}}))
"""
    res = _fresh_import_probe(probe)
    assert res["loaded"] == [], f"secondary routers imported at boot: {res['loaded']}"
    assert res["eager_routes"] < 350, f"too many routes mounted at boot: {res['eager_routes']}"


def case_lazy_route_dispatches_on_demand_without_loading_others():
    probe = """
import json, sys
import server
from starlette.testclient import TestClient

client = TestClient(server.app)
r = client.get("/.well-known/oauth-authorization-server")
after = {
    "status": r.status_code,
    "oauth_loaded": "mcp_oauth" in sys.modules,
    "stats_loaded": "stats" in sys.modules,
    "bio_loaded": "bio_pages.admin" in sys.modules,
}
r2 = client.get("/livez")
after["livez"] = r2.status_code
print(json.dumps(after))
"""
    res = _fresh_import_probe(probe)
    assert res["status"] != 404, res
    assert res["livez"] == 200, res
    assert res["oauth_loaded"] is True, res
    assert res["stats_loaded"] is False, res
    assert res["bio_loaded"] is False, res


def case_every_lazy_slot_prefix_covers_all_its_routes():
    import lazy_routers
    import server

    assert lazy_routers.ENABLED is True
    slots = list(server.app._lazy_slots)
    assert len(slots) >= 60, len(slots)
    server.app.ensure_all_loaded()
    slot_routes: dict[int, list[str]] = {}
    for r in server.app.router.routes:
        sid = server.app._lazy_route_slot.get(id(r))
        if sid is not None:
            slot_routes.setdefault(sid, []).append(r.path)
    missing = []
    for slot in slots:
        paths = slot_routes.get(slot.slot_id, [])
        assert paths, f"lazy slot {slot.module}.{slot.attr} registered zero routes"
        for p in paths:
            sample = re.sub(r"\{[^}]+\}", "123", p)
            if not any(lazy_routers._match_prefix(sample, pref) for pref in slot.prefixes):
                missing.append((slot.module, slot.attr, p, slot.prefixes))
    assert not missing, f"lazy route(s) uncovered by prefixes: {missing}"


def case_boot_registers_llm_sweep_and_recipe_error_handlers():
    probe = """
import json, sys
import server
import llm_client, report_recipe, vault_sweep
handlers = server.app.exception_handlers
print(json.dumps({
    "llm": llm_client.LLMKeyError in handlers,
    "sweep": vault_sweep.SweepStop in handlers,
    "recipe": report_recipe.RecipeError in handlers,
    "customs_loaded": "customs_api" in sys.modules,
    "full_ai_loaded": "full_ai_api" in sys.modules,
}))
"""
    res = _fresh_import_probe(probe)
    assert res["llm"] and res["sweep"] and res["recipe"], res
    assert res["customs_loaded"] is False and res["full_ai_loaded"] is False, res


def _ping_module(name: str, path: str):
    import types
    from fastapi import APIRouter

    mod = types.ModuleType(name)
    router = APIRouter()

    @router.get(path)
    async def _ping():
        return {"ok": True}

    mod.router = router
    return mod


def case_failed_lazy_import_answers_503_in_stack_spares_siblings_and_retries():
    from starlette.testclient import TestClient
    import lazy_routers

    app = lazy_routers.LazyFastAPI()
    app.add_lazy_router(("/_ncs_retry",), "_ncs_flaky_mod")
    app.add_lazy_router(("/_ncs_retry",), "_ncs_sibling_mod")

    @app.middleware("http")
    async def _mark(request, call_next):
        resp = await call_next(request)
        resp.headers["x-ncs-mw"] = "1"
        return resp

    client = TestClient(app, raise_server_exceptions=False)
    sys.modules["_ncs_sibling_mod"] = _ping_module("_ncs_sibling_mod", "/_ncs_retry/sib")
    try:
        r0 = client.get("/_ncs_retry/sib")
        assert r0.status_code == 200 and r0.headers.get("x-ncs-mw") == "1", (r0.status_code, r0.text)

        r1 = client.get("/_ncs_retry/ping")
        assert r1.status_code == 503 and r1.headers.get("x-ncs-mw") == "1", (r1.status_code, dict(r1.headers))
        assert app.pending_lazy_modules() == ["_ncs_flaky_mod"]
        assert client.get("/_ncs_other").status_code == 404

        sys.modules["_ncs_flaky_mod"] = _ping_module("_ncs_flaky_mod", "/_ncs_retry/ping")
        r2 = client.get("/_ncs_retry/ping")
        assert r2.status_code == 200 and r2.json() == {"ok": True}, (r2.status_code, r2.text)
        assert app.pending_lazy_modules() == []
    finally:
        sys.modules.pop("_ncs_flaky_mod", None)
        sys.modules.pop("_ncs_sibling_mod", None)


def case_background_preload_loads_remaining_routers_one_per_tick():
    import asyncio
    import types
    from fastapi import APIRouter
    import lazy_routers

    app = lazy_routers.LazyFastAPI()
    mods = ("_ncs_pre_a", "_ncs_pre_b")
    for name in mods:
        mod = types.ModuleType(name)
        r = APIRouter()

        @r.get(f"/{name}")
        async def _ep():
            return {"ok": True}

        mod.router = r
        sys.modules[name] = mod
        app.add_lazy_router((f"/{name}",), name)
    try:
        assert app.pending_lazy_modules() == list(mods)
        n = asyncio.run(app.preload_remaining(gap_s=0.0))
        assert n == 2, n
        assert app.pending_lazy_modules() == []
    finally:
        for name in mods:
            sys.modules.pop(name, None)


_harness.run()
