_ME = "/api/of/v2/users/me"

PAGES: dict[str, tuple[str, tuple[str, ...], str]] = {
    "/fanvue-manager/messages": ("Fanvue messages", (_ME, "/api/of/v2/chats"), "/of-manager/messages"),
    "/fanvue-manager/vault": ("Fanvue vault", (_ME, "/api/of/v2/vault/media", "/api/of/v2/vault/lists"),
                              "/of-manager/vault"),
    "/fanvue-manager/lists": ("Fanvue lists", (_ME, "/api/of/v2/lists", "/api/of/v2/subscribers"),
                              "/of-manager/collections"),
    "/fanvue-manager/insights": ("Fanvue insights", (
        _ME, "/api/of/v2/earnings", "/api/of/v2/payouts/stats", "/api/of/v2/subscriptions/subscribers/chart",
        "/api/of/v2/subscriptions/subscribers/top", "/api/of/v2/insights"), "/of-manager/statistics"),
    "/fanvue-manager/queue": ("Fanvue queue", (
        _ME, "/api/of/v2/schedules", "/api/of/v2/schedules/later", "/api/of/v2/messages/queue"),
        "/of-manager/queue"),
    "/fanvue-manager/notifications": ("Fanvue notifications", (_ME,), "/of-manager/notifications"),
    "/fanvue-manager/tracking-links": ("Fanvue tracking links", ("/admin/of-tracking-links",),
                                       "/growth/tracking-links"),
}
