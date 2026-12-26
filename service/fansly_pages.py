_ME = "/api/of/v2/users/me"

PAGES: dict[str, tuple[str, tuple[str, ...], str]] = {
    "/fansly-manager/home": ("Homepage", (_ME, "/api/of/v2/posts"), "/of-manager/home"),
    "/fansly-manager/profile": ("Profile", (_ME, "/api/of/v2/posts"), "/of-manager/profile"),
    "/fansly-manager/subscriptions": ("Subscriptions", (_ME,), "/of-manager/collections"),
    "/fansly-manager/vault": ("Media Vault", (_ME, "/api/of/v2/vault/media", "/api/of/v2/vault/lists"),
                              "/of-manager/vault"),
    "/fansly-manager/scheduled": ("Scheduled Posts", (_ME, "/api/of/v2/schedules", "/api/of/v2/messages/queue"),
                                  "/of-manager/queue"),
    "/fansly-manager/lists": ("Lists", (_ME, "/api/of/v2/lists"), "/of-manager/collections"),
    "/fansly-manager/bookmarks": ("Bookmarks", (_ME,), "/of-manager/collections/bookmarks/all"),
    "/fansly-manager/messages": ("Messages", (_ME, "/api/of/v2/chats"), "/of-manager/messages"),
    "/fansly-manager/notifications": ("Notifications", (_ME,), "/of-manager/notifications"),
    "/fansly-manager/creator": ("Creator Dashboard", (
        _ME, "/api/of/v2/subscriptions/count", "/admin/stats/revenue"), "/analytics/creator-reports"),
    "/fansly-manager/earning-statistics": ("Earning Statistics", (_ME, "/admin/stats/revenue"),
                                           "/analytics/creator-reports"),
    "/fansly-manager/statistics": ("Profile Statistics", (_ME,), "/of-manager/statistics"),
    "/fansly-manager/tracking-links": ("Tracking Links", (_ME,), "/of-manager/statistics"),
    "/fansly-manager/settings": ("Settings", (_ME,), "/of-manager/settings"),
}
