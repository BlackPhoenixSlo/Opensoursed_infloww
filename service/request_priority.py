ONLINE_IDS_PATH = "/api/of/v2/subscribers/online-ids"
BACKGROUND_ONLY_READ_PATHS = frozenset({ONLINE_IDS_PATH})


def request_priority(path: str | None, header: str | None) -> str:
    if path in BACKGROUND_ONLY_READ_PATHS:
        return "background"
    return (header or "user").lower()
