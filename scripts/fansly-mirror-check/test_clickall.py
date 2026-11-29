import pytest
from playwright.sync_api import sync_playwright

from clickall import COLLECT, MODAL, PROBE, strict_state_failures


def test_strict_states_requires_clicks_and_rejects_failed_state_probes():
    base = {"viewport": "desktop", "page": "tracking-links/state-edit",
            "signature": "button", "label": "Save"}
    clicked = {**base, "modal": True, "result": "alive"}
    assert not strict_state_failures([clicked], ["desktop"])
    assert strict_state_failures([], ["desktop"])
    assert strict_state_failures([clicked], ["desktop", "phone"])
    for result in ("no-frame", "error"):
        assert strict_state_failures([clicked, {**base, "result": result}], ["desktop"])
    for result in ("dead", "gone", "unreachable"):
        assert strict_state_failures([clicked, {**base, "modal": True, "result": result}], ["desktop"])


def test_promotion_save_counts_as_modal(tmp_path):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 640, "height": 320})
        page.set_content('<app-promo-modal class="active-modal"><div class="modal-body">'
                         '<button onclick="this.textContent = \'Saved\'">Save</button>'
                         '</div></app-promo-modal>')
        candidate, = page.evaluate(COLLECT, [MODAL, None])
        assert candidate["label"] == "Save" and candidate["modal"], candidate
        point = page.evaluate(PROBE, 0)
        page.mouse.click(point["x"], point["y"])
        assert page.get_by_role("button", name="Saved", exact=True).count() == 1
        page.screenshot(path=str(tmp_path / "promotion-save.png"))
        browser.close()


def test_snapshot_error_preserves_other_click_rows(monkeypatch):
    from queue import Queue
    from threading import Lock

    import clickall

    html = """<div role="dialog">
      <button onclick="this.classList.add('clicked')">First</button>
      <button onclick="document.body.dataset.snapFail = 'yes'">Broken</button>
      <button onclick="this.classList.add('clicked')">Last</button>
    </div>"""
    monkeypatch.setattr(clickall, "SNAP", clickall.SNAP.replace(
        "let n = 0", "if (document.body.dataset.snapFail) throw new Error('snapshot failed'); let n = 0",
    ))
    monkeypatch.setattr(clickall, "sign_in", lambda *_: None)
    monkeypatch.setattr(clickall, "mirror_frame", lambda page, _key: page.main_frame)

    def context(browser, _relay, **viewport):
        ctx = browser.new_context(**viewport)
        ctx.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
        return ctx

    monkeypatch.setattr(clickall, "new_context", context)
    jobs, results = Queue(), Queue()
    jobs.put(("desktop", "tracking-links/state-edit", False))
    jobs.put(None)
    clickall.worker(jobs, results, {}, Lock())

    rows = results.get_nowait()["rows"]
    assert [(row["label"], row["result"]) for row in rows] == [
        ("First", "alive"), ("Broken", "error"), ("Last", "alive"),
    ], rows
    assert "snapshot failed" in rows[1]["why"]
    assert len(strict_state_failures(rows, ["desktop"])) == 1


@pytest.mark.parametrize(("status", "expected"), [(200, "alive"), (404, "dead")])
def test_modal_save_requires_successful_destination(monkeypatch, status, expected):
    from queue import Queue
    from threading import Lock

    import clickall

    monkeypatch.setattr(clickall, "sign_in", lambda *_: None)
    monkeypatch.setattr(clickall, "mirror_frame", lambda page, _key: page.main_frame)

    def context(browser, _relay, **viewport):
        ctx = browser.new_context(**viewport)
        ctx.route("**/*", lambda route: route.fulfill(
            content_type="text/html",
            body='<div role="dialog"><button onclick="location.href=\'/destination\'">Save</button></div>',
        ))
        ctx.route("**/destination", lambda route: route.fulfill(status=status, body="Destination"))
        return ctx

    monkeypatch.setattr(clickall, "new_context", context)
    jobs, results = Queue(), Queue()
    jobs.put(("desktop", "tracking-links/state-edit", False))
    jobs.put(None)
    clickall.worker(jobs, results, {}, Lock())

    row, = results.get_nowait()["rows"]
    assert row["label"] == "Save" and row["result"] == expected, row
    assert bool(strict_state_failures([row], ["desktop"])) == (status == 404)
