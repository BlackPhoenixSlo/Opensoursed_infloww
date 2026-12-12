import pytest

from slop.lib import long_shift

CHATS_PAGE = 25
PAGES_LOADED = 4


@pytest.mark.parametrize("chats, unread", [(100, 10), (20, 3), (5, 0)])
def test_unread_rows_sit_inside_the_loaded_pages(chats, unread):
    r = long_shift.ranks(chats, unread)
    assert sorted(r) == list(range(chats + unread))
    assert all(r[i] < CHATS_PAGE * PAGES_LOADED for i in range(chats, chats + unread))
    assert [r[i] for i in range(chats)] == sorted(r[i] for i in range(chats))


def test_spend_text_is_what_the_drawer_prints():
    assert long_shift.spend_text(10) == "$910"
    assert long_shift.spend_text(109) == "$1,009"
