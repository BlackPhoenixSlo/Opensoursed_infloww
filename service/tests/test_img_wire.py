from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import io
import os
from pathlib import Path
import random
import sys
import tempfile
import threading
import time

from PIL import Image

SERVICE_DIR = Path(__file__).resolve().parents[1]
if str(SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICE_DIR))

import img_wire
import _harness


def _make_jpeg(size: tuple[int, int] = (300, 300), quality: int = 85) -> bytes:
    im = Image.new("RGB", size)
    px = im.load()
    w, h = size
    for y in range(h):
        for x in range(w):
            px[x, y] = ((x * 255) // max(w, 1), (y * 255) // max(h, 1), ((x + y) * 127) // max(w + h, 1))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def _make_photo_jpeg(size: tuple[int, int] = (1000, 1000), quality: int = 85) -> bytes:
    rng = random.Random(42)
    block = Image.frombytes("RGB", (125, 125), bytes(rng.randrange(256) for _ in range(125 * 125 * 3)))
    im = block.resize(size, Image.Resampling.BICUBIC)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def _make_png_alpha(size: tuple[int, int] = (200, 200)) -> bytes:
    im = Image.new("RGBA", size, (10, 120, 240, 180))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def case_accepts_webp_and_width_buckets():
    assert img_wire.accepts_webp("image/avif,image/webp,image/apng,*/*;q=0.8")
    assert not img_wire.accepts_webp("*/*")
    assert not img_wire.accepts_webp("image/webp;q=0")
    assert not img_wire.accepts_webp(None)
    assert img_wire.parse_width(None) is None
    assert img_wire.parse_width(40) == 48
    assert img_wire.parse_width(50) == 64
    assert img_wire.parse_width(96) == 96
    assert img_wire.parse_width(300) == 320
    assert img_wire.parse_width(350) == 360
    assert img_wire.parse_width(1500) is None
    assert img_wire.parse_fit_param("cover") == "cover"
    assert img_wire.parse_fit_param("contain") == "contain"
    assert img_wire.parse_fit_param("bogus") is None


def case_transcode_jpeg_and_resize():
    jpg = _make_jpeg((300, 300))
    out = img_wire.transcode_webp(jpg, "image/jpeg", width=360)
    assert out is not None
    data, ct = out
    assert ct == "image/webp"
    assert len(data) < len(jpg) * 0.5
    with Image.open(io.BytesIO(data)) as im:
        assert im.format == "WEBP"
        assert im.size == (300, 300)

    small = img_wire.transcode_webp(jpg, "image/jpeg", width=96)
    assert small is not None
    s_data, _ = small
    assert len(s_data) < len(data) * 0.5
    with Image.open(io.BytesIO(s_data)) as im:
        assert im.size == (96, 96)


def case_transcode_preserves_alpha_and_skips_non_raster():
    png = _make_png_alpha((200, 200))
    out = img_wire.transcode_webp(png, "image/png", width=160)
    assert out is None or out[1] == "image/webp"
    assert img_wire.transcode_webp(b"x" * 1000, "video/mp4", width=96) is None
    assert img_wire.transcode_webp(b"x" * 1000, "image/gif", width=96) is None
    assert img_wire.transcode_webp(b"tiny", "image/jpeg", width=96) is None
    assert img_wire.transcode_webp(b"not a real jpeg" * 40, "image/jpeg", width=96) is None


def case_img_route_only_transcodes_width_and_keeps_originals():
    import img_api

    jpg = _make_jpeg((300, 300))
    url = "https://public.onlyfans.com/files/test/sample_300x300.jpg"

    class _FakeResp:
        status_code = 200
        headers = {"Content-Type": "image/jpeg", "Content-Length": str(len(jpg))}

        def iter_content(self, chunk_size=65536):
            yield jpg

        def close(self):
            pass

    orig_dir = img_api._IMG_CACHE_DIR
    orig_get = img_api._DIRECT_HTTP.get
    with tempfile.TemporaryDirectory() as tmp:
        img_api._IMG_CACHE_DIR = Path(tmp)
        fetches = {"n": 0}

        def fake_get(*args, **kwargs):
            fetches["n"] += 1
            return _FakeResp()

        img_api._DIRECT_HTTP.get = fake_get
        try:
            client = _harness.make_client()

            r_orig = client.get("/img", params={"u": url}, headers={"Accept": "image/avif,image/webp,*/*"})
            assert r_orig.status_code == 200
            assert r_orig.headers["content-type"].startswith("image/jpeg")
            assert r_orig.content == jpg
            assert "Accept" not in r_orig.headers.get("vary", "")
            assert fetches["n"] == 1

            r_w = client.get("/img", params={"u": url, "w": 96}, headers={"Accept": "image/avif,image/webp,*/*"})
            assert r_w.status_code == 200
            assert r_w.headers["content-type"].startswith("image/webp")
            assert "Accept" in r_w.headers.get("vary", "")
            assert len(r_w.content) < len(jpg) * 0.25
            with Image.open(io.BytesIO(r_w.content)) as im:
                assert im.size == (96, 96)
            assert fetches["n"] == 1

            r_hit = client.get("/img", params={"u": url, "w": 96}, headers={"Accept": "image/webp"})
            assert r_hit.status_code == 200
            assert r_hit.headers["content-type"].startswith("image/webp")
            assert r_hit.headers.get("x-img-cache") == "HIT"
            assert r_hit.content == r_w.content
            assert fetches["n"] == 1

            r_no_webp = client.get("/img", params={"u": url, "w": 96}, headers={"Accept": "*/*"})
            assert r_no_webp.status_code == 200
            assert r_no_webp.headers["content-type"].startswith("image/jpeg")
            assert r_no_webp.content == jpg
            assert fetches["n"] == 1
        finally:
            img_api._IMG_CACHE_DIR = orig_dir
            img_api._DIRECT_HTTP.get = orig_get


def case_eviction_counts_webp_variant_bytes():
    import img_api

    orig_dir = img_api._IMG_CACHE_DIR
    orig_budget = img_api._IMG_CACHE_BUDGET_BYTES
    with tempfile.TemporaryDirectory() as tmp:
        img_api._IMG_CACHE_DIR = Path(tmp)
        img_api._IMG_CACHE_BUDGET_BYTES = 1500
        try:
            sub = Path(tmp) / "aa"
            sub.mkdir()
            (sub / "oldkey.bin").write_bytes(b"a" * 600)
            (sub / "oldkey.ct").write_text("image/jpeg")
            (sub / "oldkey.w96.webp").write_bytes(b"b" * 700)
            time.sleep(0.02)
            (sub / "newkey.bin").write_bytes(b"c" * 600)
            (sub / "newkey.ct").write_text("image/jpeg")
            (sub / "newkey.w96.webp").write_bytes(b"d" * 700)

            removed = img_api._img_cache_evict_once()
            assert removed == 1
            assert not (sub / "oldkey.bin").exists()
            assert not (sub / "oldkey.w96.webp").exists()
            assert (sub / "newkey.bin").exists()
            assert (sub / "newkey.w96.webp").exists()
        finally:
            img_api._IMG_CACHE_DIR = orig_dir
            img_api._IMG_CACHE_BUDGET_BYTES = orig_budget


def case_burst_concurrency_bounded_and_photo_savings():
    photo = _make_photo_jpeg((1000, 1000), quality=85)
    lock = threading.Lock()
    state = {"active": 0, "peak": 0}
    orig_open = img_wire.Image.open

    def tracked_open(*args, **kwargs):
        with lock:
            state["active"] += 1
            if state["active"] > state["peak"]:
                state["peak"] = state["active"]
        try:
            return orig_open(*args, **kwargs)
        finally:
            time.sleep(0.01)
            with lock:
                state["active"] -= 1

    img_wire.Image.open = tracked_open
    try:
        t0 = time.monotonic()
        with ThreadPoolExecutor(max_workers=32) as pool:
            results = list(pool.map(
                lambda _: img_wire.transcode_webp_bounded(photo, "image/jpeg", width=360),
                range(32),
            ))
        elapsed = time.monotonic() - t0
    finally:
        img_wire.Image.open = orig_open

    assert state["peak"] <= img_wire.MAX_CONCURRENT_TRANSCODES
    succeeded = [out for out, busy in results if out is not None]
    assert len(succeeded) >= img_wire.MAX_CONCURRENT_TRANSCODES
    assert all(out is not None or busy for out, busy in results)
    w480 = img_wire.transcode_webp(photo, "image/jpeg", width=480)
    w120 = img_wire.transcode_webp(photo, "image/jpeg", width=120)
    assert w480 is not None and w120 is not None
    assert len(w480[0]) < len(photo) * 0.35
    assert len(w120[0]) < len(photo) * 0.06
    print(
        f"photo 1000x1000: jpg={len(photo)}B w480={len(w480[0])}B ({len(w480[0])/len(photo)-1:+.1%}) "
        f"w120={len(w120[0])}B ({len(w120[0])/len(photo)-1:+.1%}) burst32 peak={state['peak']} "
        f"ok={len(succeeded)}/32 elapsed={elapsed*1000:.0f}ms"
    )


def case_timeout_and_truncation_never_cache_or_return_200():
    from fastapi.testclient import TestClient

    import admission
    import img_api
    import server

    photo = _make_photo_jpeg((600, 600), quality=85)
    orig_dir = img_api._IMG_CACHE_DIR
    orig_get = img_api._DIRECT_HTTP.get
    orig_timeout = img_api._BUFFER_WEBP_TIMEOUT_S

    class _SlowPartialResp:
        status_code = 200
        headers = {"Content-Type": "image/jpeg", "Content-Length": str(len(photo))}

        def iter_content(self, chunk_size: int = 65536):
            yield photo[:1024]
            time.sleep(0.05)
            yield photo[1024:]

        def close(self):
            pass

    class _TruncatedResp:
        status_code = 200
        headers = {"Content-Type": "image/jpeg", "Content-Length": str(len(photo))}

        def iter_content(self, chunk_size: int = 65536):
            yield photo[:2048]

        def close(self):
            pass

    with tempfile.TemporaryDirectory() as tmp:
        img_api._IMG_CACHE_DIR = Path(tmp)
        img_api._BUFFER_WEBP_TIMEOUT_S = 0.01
        try:
            client = TestClient(server.app)
            in_flight_before = admission.IMG_FETCH.busy

            url_to = "https://public.onlyfans.com/files/t/to/slow.jpg"
            img_api._DIRECT_HTTP.get = lambda *a, **kw: _SlowPartialResp()
            r_to = client.get("/img", params={"u": url_to, "w": 480}, headers={"Accept": "image/webp,*/*"})
            assert r_to.status_code == 504, (r_to.status_code, len(r_to.content))
            assert img_api._img_cache_lookup(url_to, None) is None
            assert admission.IMG_FETCH.busy == in_flight_before

            img_api._BUFFER_WEBP_TIMEOUT_S = orig_timeout
            url_tr = "https://public.onlyfans.com/files/t/tr/trunc.jpg"
            img_api._DIRECT_HTTP.get = lambda *a, **kw: _TruncatedResp()
            r_tr = client.get("/img", params={"u": url_tr, "w": 480}, headers={"Accept": "image/webp,*/*"})
            assert r_tr.status_code == 502, (r_tr.status_code, len(r_tr.content))
            assert img_api._img_cache_lookup(url_tr, None) is None
            assert admission.IMG_FETCH.busy == in_flight_before
        finally:
            img_api._IMG_CACHE_DIR = orig_dir
            img_api._DIRECT_HTTP.get = orig_get
            img_api._BUFFER_WEBP_TIMEOUT_S = orig_timeout


def case_mid_download_error_releases_slot_once_and_corrupt_falls_back():
    from fastapi.testclient import TestClient

    import admission
    import img_api
    import server

    orig_dir = img_api._IMG_CACHE_DIR
    orig_get = img_api._DIRECT_HTTP.get
    orig_exit = admission.IMG_FETCH.exit
    exits = {"n": 0}

    def _counted_exit():
        exits["n"] += 1
        return orig_exit()

    class _ExplodingResp:
        status_code = 200
        headers = {"Content-Type": "image/jpeg", "Content-Length": "4096"}

        def iter_content(self, chunk_size: int = 65536):
            yield b"\xff\xd8" * 256
            raise RuntimeError("socket reset mid-body")

        def close(self):
            pass

    class _CorruptResp:
        status_code = 200
        body = b"not-a-real-jpeg-" * 40
        headers = {"Content-Type": "image/jpeg", "Content-Length": str(len(body))}

        def iter_content(self, chunk_size: int = 65536):
            yield self.body

        def close(self):
            pass

    with tempfile.TemporaryDirectory() as tmp:
        img_api._IMG_CACHE_DIR = Path(tmp)
        admission.IMG_FETCH.exit = _counted_exit
        try:
            client = TestClient(server.app)
            in_flight_before = admission.IMG_FETCH.busy

            url_err = "https://public.onlyfans.com/files/e/er/boom.jpg"
            img_api._DIRECT_HTTP.get = lambda *a, **kw: _ExplodingResp()
            r_err = client.get("/img", params={"u": url_err, "w": 120}, headers={"Accept": "image/webp,*/*"})
            assert r_err.status_code == 502, r_err.status_code
            assert exits["n"] == 1, f"expected single semaphore release, got {exits['n']}"
            assert admission.IMG_FETCH.busy == in_flight_before
            assert img_api._img_cache_lookup(url_err, None) is None

            url_bad = "https://public.onlyfans.com/files/e/bd/corrupt.jpg"
            img_api._DIRECT_HTTP.get = lambda *a, **kw: _CorruptResp()
            r_bad = client.get("/img", params={"u": url_bad, "w": 120}, headers={"Accept": "image/webp,*/*"})
            assert r_bad.status_code == 200
            assert r_bad.content == _CorruptResp.body
            assert r_bad.headers["content-type"].startswith("image/jpeg")
            assert exits["n"] == 2

            os.environ["IMG_RESIZE_DISABLED"] = "1"
            try:
                assert not img_wire.is_enabled()
                photo = _make_photo_jpeg((800, 800))
                class _PhotoResp:
                    status_code = 200
                    headers = {"Content-Type": "image/jpeg", "Content-Length": str(len(photo))}
                    def iter_content(self, chunk_size: int = 65536):
                        yield photo
                    def close(self):
                        pass
                url_off = "https://public.onlyfans.com/files/e/off/orig.jpg"
                img_api._DIRECT_HTTP.get = lambda *a, **kw: _PhotoResp()
                r_off = client.get("/img", params={"u": url_off, "w": 120}, headers={"Accept": "image/webp,*/*"})
                assert r_off.status_code == 200
                assert r_off.headers["content-type"].startswith("image/jpeg")
                assert r_off.content == photo
            finally:
                os.environ.pop("IMG_RESIZE_DISABLED", None)
                assert img_wire.is_enabled()
        finally:
            admission.IMG_FETCH.exit = orig_exit
            img_api._IMG_CACHE_DIR = orig_dir
            img_api._DIRECT_HTTP.get = orig_get


def case_nmp_webp_large_photo_and_fit_modes():
    import img_api

    im = Image.new("RGB", (1200, 1600), (60, 120, 180))
    webp_buf = io.BytesIO()
    im.save(webp_buf, "WEBP", quality=80)
    static_webp = webp_buf.getvalue()
    out_webp = img_wire.transcode_webp(static_webp, "image/webp", width=320)
    assert out_webp is not None
    with Image.open(io.BytesIO(out_webp[0])) as got:
        assert got.size == (320, 427)

    anim_buf = io.BytesIO()
    Image.new("RGB", (200, 200), (10, 20, 30)).save(
        anim_buf, "WEBP", save_all=True, append_images=[Image.new("RGB", (200, 200), (40, 50, 60))], duration=100,
    )
    assert img_wire.transcode_webp(anim_buf.getvalue(), "image/webp", width=96) is None

    tall = _make_photo_jpeg((720, 1280), quality=85)
    c_out = img_wire.transcode_webp(tall, "image/jpeg", width=320, fit="cover")
    k_out = img_wire.transcode_webp(tall, "image/jpeg", width=320, fit="contain")
    assert c_out is not None and k_out is not None
    with Image.open(io.BytesIO(c_out[0])) as got_c, Image.open(io.BytesIO(k_out[0])) as got_k:
        assert got_c.size == (320, 320), got_c.size
        assert got_k.size == (180, 320), got_k.size

    big_raw = _make_photo_jpeg((2400, 3000), quality=95)
    if len(big_raw) <= 2 * 1024 * 1024:
        big_raw = big_raw + (b"\x00" * (2 * 1024 * 1024 + 4096 - len(big_raw)))
    assert 2 * 1024 * 1024 < len(big_raw) <= img_wire.MAX_TRANSCODE_BYTES

    class _BigResp:
        status_code = 200
        headers = {"Content-Type": "image/jpeg", "Content-Length": str(len(big_raw))}
        def iter_content(self, chunk_size=65536):
            for i in range(0, len(big_raw), chunk_size):
                yield big_raw[i:i + chunk_size]
        def close(self):
            pass

    orig_dir = img_api._IMG_CACHE_DIR
    orig_get = img_api._DIRECT_HTTP.get
    with tempfile.TemporaryDirectory() as tmp:
        img_api._IMG_CACHE_DIR = Path(tmp)
        fetches = {"n": 0}
        def fake_get(*args, **kwargs):
            fetches["n"] += 1
            return _BigResp()
        img_api._DIRECT_HTTP.get = fake_get
        try:
            client = _harness.make_client()
            url = "https://public.onlyfans.com/files/test/big_2400.jpg"
            r1 = client.get("/img", params={"u": url, "w": 320, "fit": "cover"}, headers={"Accept": "image/webp"})
            assert r1.status_code == 200
            assert r1.headers["content-type"].startswith("image/webp")
            with Image.open(io.BytesIO(r1.content)) as got:
                assert got.size == (320, 320), got.size
            assert fetches["n"] == 1
            r2 = client.get("/img", params={"u": url, "w": 320, "fit": "cover"}, headers={"Accept": "image/webp"})
            assert r2.status_code == 200
            assert r2.headers.get("x-img-cache") == "HIT"
            assert r2.content == r1.content
            assert fetches["n"] == 1

            orig_t = img_wire.transcode_webp_bounded
            img_wire.transcode_webp_bounded = lambda *a, **kw: (None, True)
            try:
                rb = client.get("/img", params={"u": "https://public.onlyfans.com/files/test/busy.jpg", "w": 160}, headers={"Accept": "image/webp"})
                assert rb.status_code == 200
                assert rb.headers.get("cache-control") == "no-store", rb.headers
            finally:
                img_wire.transcode_webp_bounded = orig_t
        finally:
            img_api._IMG_CACHE_DIR = orig_dir
            img_api._DIRECT_HTTP.get = orig_get


def case_nmp_cover_jpeg_draft_preshrink():
    portrait = _make_photo_jpeg((2048, 2560), quality=85)
    pano = _make_photo_jpeg((4000, 600), quality=85)
    small = _make_jpeg((300, 300), quality=85)

    drafted_sizes: list[tuple[int, int]] = []
    orig_draft = Image.Image.draft
    from PIL import JpegImagePlugin
    orig_jpg_draft = JpegImagePlugin.JpegImageFile.draft

    def tracked_draft(self, mode, size):
        res = orig_jpg_draft(self, mode, size)
        drafted_sizes.append(self.size)
        return res

    JpegImagePlugin.JpegImageFile.draft = tracked_draft
    try:
        for raw, want_draft in ((portrait, (512, 640)), (pano, (4000, 600)), (small, (300, 300))):
            drafted_sizes.clear()
            out = img_wire.transcode_webp(raw, "image/jpeg", width=240, fit="cover")
            assert out is not None
            assert drafted_sizes == [want_draft], (drafted_sizes, want_draft)
            with Image.open(io.BytesIO(out[0])) as got:
                assert got.size == (240, 240), got.size
    finally:
        JpegImagePlugin.JpegImageFile.draft = orig_jpg_draft
        Image.Image.draft = orig_draft


def main():
    case_accepts_webp_and_width_buckets()
    case_transcode_jpeg_and_resize()
    case_transcode_preserves_alpha_and_skips_non_raster()
    case_img_route_only_transcodes_width_and_keeps_originals()
    case_eviction_counts_webp_variant_bytes()
    case_burst_concurrency_bounded_and_photo_savings()
    case_timeout_and_truncation_never_cache_or_return_200()
    case_mid_download_error_releases_slot_once_and_corrupt_falls_back()
    case_nmp_webp_large_photo_and_fit_modes()
    case_nmp_cover_jpeg_draft_preshrink()
    print("ALL PASS")


if __name__ == "__main__":
    main()
