def wire(app, _loopback, _relay) -> None:
    from fastapi import Request

    async def sse_cut(request: Request, chatter: str) -> dict:
        _loopback(request)
        import events
        mine = [s for s in list(events._subs.values()) if not s.ended and str(s.chatter) == chatter]
        for s in mine:
            s.cut = True
        return {"cut": len(mine), "others": sum(1 for s in list(events._subs.values()) if not s.ended) - len(mine)}

    app.add_api_route("/__slop/sse-cut", sse_cut, methods=["POST"])
