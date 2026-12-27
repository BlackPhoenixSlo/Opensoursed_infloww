from __future__ import annotations

import asyncio
import importlib
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.routing import APIRoute
from starlette.routing import BaseRoute, compile_path, get_name
from starlette.types import Receive, Scope, Send

log = logging.getLogger("of-relay.lazy_routers")

_OFF = ("0", "false", "no", "off")
ENABLED = os.environ.get("LAZY_ROUTERS", "1").strip().lower() not in _OFF
BUILD_BATCH = 10
PRELOAD_GAP_S = max(0.0, float(os.environ.get("LAZY_ROUTERS_PRELOAD_GAP_S", "0.02")))
_SERVICE_DIR = str(Path(__file__).resolve().parent)


def _match_prefix(path: str, pref: str) -> bool:
    if pref.endswith(("/", "-")):
        return path.startswith(pref)
    return path == pref or path.startswith(pref + "/")


@dataclass
class _LazySlot:
    slot_id: int
    anchor: BaseRoute | None
    prefixes: tuple[str, ...]
    module: str
    attr: str
    dependencies: Any = None
    loaded: bool = False


class LazyRoute(APIRoute):
    def __init__(self, path: str, endpoint: Any, **kwargs: Any) -> None:
        self.path = path
        self.endpoint = endpoint
        self.name = kwargs.get("name") or get_name(endpoint)
        self.methods = {m.upper() for m in kwargs.get("methods") or ("GET",)}
        self.include_in_schema = kwargs.get("include_in_schema", True)
        self.path_regex, self.path_format, self.param_convertors = compile_path(path)
        self._unbuilt: dict[str, Any] | None = kwargs

    def __getattr__(self, name: str) -> Any:
        if self.__dict__.get("_unbuilt") is None:
            raise AttributeError(name)
        self.build()
        return getattr(self, name)

    def build(self) -> bool:
        kwargs = self._unbuilt
        if kwargs is None:
            return False
        self._unbuilt = None
        try:
            super().__init__(self.path, self.endpoint, **kwargs)
        except BaseException:
            self._unbuilt = kwargs
            raise
        return True


class LazyFastAPI(FastAPI):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._lazy_slots: list[_LazySlot] = []
        self._lazy_pending: list[_LazySlot] = []
        self._lazy_route_slot: dict[int, int] = {}
        self._not_found = self.router.default
        self.router.default = self._lazy_default
        if ENABLED:
            self.router.route_class = LazyRoute
            self.router.add_api_route = self._add_api_route

    def _add_api_route(self, path: str, endpoint: Any, *, route_class_override: Any = None, **kwargs: Any) -> None:
        if route_class_override is APIRoute:
            route_class_override = LazyRoute
        APIRouter.add_api_route(self.router, path, endpoint, route_class_override=route_class_override, **kwargs)

    def add_lazy_router(
        self,
        prefixes: Sequence[str],
        module: str,
        attr: str = "router",
        *,
        dependencies: Any = None,
    ) -> None:
        anchor = self.router.routes[-1] if self.router.routes else None
        slot = _LazySlot(
            slot_id=len(self._lazy_slots),
            anchor=anchor,
            prefixes=tuple(prefixes),
            module=module,
            attr=attr,
            dependencies=dependencies,
        )
        self._lazy_slots.append(slot)
        if not ENABLED:
            self._load_slot(slot)
        else:
            self._lazy_pending.append(slot)

    def _load_slot(self, slot: _LazySlot) -> bool:
        if slot.loaded:
            return False
        prepend = not sys.path or sys.path[0] != _SERVICE_DIR
        if prepend:
            sys.path.insert(0, _SERVICE_DIR)
        try:
            mod = importlib.import_module(slot.module)
            router = getattr(mod, slot.attr)
            if not isinstance(router, APIRouter) and callable(router):
                router = router()
            deps = slot.dependencies() if callable(slot.dependencies) else slot.dependencies
        finally:
            if prepend and sys.path and sys.path[0] == _SERVICE_DIR:
                sys.path.pop(0)
        before = len(self.router.routes)
        try:
            FastAPI.include_router(self, router, dependencies=deps)
        finally:
            added = self.router.routes[before:]
            del self.router.routes[before:]
        if slot.anchor is None:
            idx = 0
        else:
            try:
                idx = self.router.routes.index(slot.anchor) + 1
            except ValueError:
                idx = len(self.router.routes)
        while idx < len(self.router.routes):
            owner_sid = self._lazy_route_slot.get(id(self.router.routes[idx]))
            if (
                owner_sid is None
                or self._lazy_slots[owner_sid].anchor is not slot.anchor
                or owner_sid > slot.slot_id
            ):
                break
            idx += 1
        for r in added:
            self._lazy_route_slot[id(r)] = slot.slot_id
        self.router.routes[idx:idx] = added
        self.openapi_schema = None
        slot.loaded = True
        try:
            self._lazy_pending.remove(slot)
        except ValueError:
            pass
        return True

    def _try_load(self, slot: _LazySlot) -> bool:
        try:
            return self._load_slot(slot)
        except Exception:
            log.critical("lazy router load failed module=%s attr=%s",
                         slot.module, slot.attr, exc_info=True)
            return False

    def _pending_for(self, path: str) -> list[_LazySlot]:
        return [s for s in self._lazy_pending if any(_match_prefix(path, p) for p in s.prefixes)]

    def ensure_for_path(self, path: str) -> int:
        return sum(self._try_load(slot) for slot in self._pending_for(path))

    def ensure_all_loaded(self) -> int:
        if not self._lazy_pending:
            return 0
        loaded = 0
        for slot in list(self._lazy_pending):
            if self._load_slot(slot):
                loaded += 1
        return loaded

    async def preload_remaining(self, *, gap_s: float = PRELOAD_GAP_S) -> int:
        loaded = 0
        for slot in list(self._lazy_pending):
            if slot.loaded:
                continue
            loaded += self._try_load(slot)
            await asyncio.sleep(gap_s)
        await self._build_routes(gap_s)
        return loaded

    async def _build_routes(self, gap_s: float) -> None:
        built = 0
        for route in list(self.router.routes):
            try:
                built += isinstance(route, LazyRoute) and route.build()
            except Exception:
                log.critical("route build failed: %s %s answers 500", sorted(route.methods), route.path, exc_info=True)
            if built >= BUILD_BATCH:
                built = 0
                await asyncio.sleep(gap_s)

    def pending_lazy_modules(self) -> list[str]:
        return [s.module for s in self._lazy_pending]

    @property
    def routes(self) -> list[BaseRoute]:
        if self._lazy_pending:
            self.ensure_all_loaded()
        return self.router.routes

    def openapi(self) -> dict[str, Any]:
        if self._lazy_pending:
            self.ensure_all_loaded()
        return super().openapi()

    async def _lazy_default(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") == "http" and self._pending_for(scope.get("path") or ""):
            raise HTTPException(status_code=503, detail="route module failed to load; retry")
        await self._not_found(scope, receive, send)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self._lazy_pending and scope.get("type") in ("http", "websocket"):
            self.ensure_for_path(scope.get("path") or "")
        await super().__call__(scope, receive, send)
