_ME = "/api/of/v2/users/me"

PAGES: dict[str, tuple[str, tuple[str, ...], str]] = {
    "/privacy-manager/home": ("Homepage", (_ME,), "/of-manager/home"),
    "/privacy-manager/profile": ("Profile", (_ME,), "/of-manager/profile"),
    "/privacy-manager/chat": ("Messages", (_ME,), "/of-manager/messages"),
    "/privacy-manager/myprivacy": ("Statements", (_ME,), "/of-manager/statements"),
    "/privacy-manager/banco": ("Bank", (_ME,), "/of-manager/bank"),
    "/privacy-manager/vault": ("Media Vault", (_ME,), "/of-manager/vault"),
    "/privacy-manager/colecoes": ("Collections", (_ME,), "/of-manager/collections"),
    "/privacy-manager/agendado": ("Scheduled Posts", (_ME,), "/of-manager/queue"),
    "/privacy-manager/creator-hub": ("Notifications", (_ME,), "/of-manager/notifications"),
    "/privacy-manager/follow": ("Followers", (_ME,), "/of-manager/collections"),
    "/privacy-manager/settings": ("Settings", (_ME,), "/of-manager/settings"),
}
