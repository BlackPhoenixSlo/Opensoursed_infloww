import queue
import weakref
import threading
from curl_cffi import CurlError
from curl_cffi.requests.session import NOT_SET, set_curl_options, STREAM_END
from curl_cffi.requests.exceptions import RequestException
from of_managed_session import StreamState, HeaderView

STREAM_BUFFER_BYTES = 2 * 1024 * 1024


class _Backpressure(queue.Queue):
    def __init__(self):
        super().__init__()
        self.held, self.quit = 0, None

    def _put(self, item):
        if isinstance(item, bytes):
            self.held += len(item)
        super()._put(item)

    def _get(self):
        item = super()._get()
        if isinstance(item, bytes):
            self.held -= len(item)
        return item

    def put_nowait(self, item):
        # curl_cffi's write callback calls put_nowait; blocking here is what throttles curl to the reader.
        if isinstance(item, bytes):
            with self.not_full:
                while self.held >= STREAM_BUFFER_BYTES and not (self.quit and self.quit.is_set()):
                    self.not_full.wait(0.1)
        super().put_nowait(item)


def stream_once(
    self,
    idle_s,
    method,
    url,
    params=None,
    data=None,
    json=None,
    headers=None,
    cookies=None,
    files=None,
    auth=None,
    timeout=NOT_SET,
    allow_redirects=None,
    max_redirects=None,
    proxies=None,
    proxy=None,
    proxy_auth=None,
    verify=None,
    referer=None,
    accept_encoding="gzip, deflate, br",
    content_callback=None,
    impersonate=None,
    ja3=None,
    akamai=None,
    perk=None,
    extra_fp=None,
    default_headers=None,
    default_encoding="utf-8",
    quote="",
    http_version=None,
    interface=None,
    cert=None,
    stream=None,
    max_recv_speed=0,
    multipart=None,
    discard_cookies=False,
):
    slot = self._managed_local.lease_slot
    c = self.curl
    state = StreamState(self, slot, c)
    try:
        req, buffer, header_buffer, q, header_recved, quit_now = set_curl_options(
            c,
            method=method,
            url=url,
            params_list=[self.params, params],
            base_url=self.base_url,
            data=data,
            json=json,
            headers_list=[self.headers, headers],
            cookies_list=[self._cookies, cookies],
            files=files,
            auth=auth or self.auth,
            timeout=self.timeout if timeout is NOT_SET else timeout,
            allow_redirects=(
                self.allow_redirects if allow_redirects is None else allow_redirects
            ),
            max_redirects=(
                self.max_redirects if max_redirects is None else max_redirects
            ),
            proxies_list=[self.proxies, proxies],
            proxy=proxy,
            proxy_auth=proxy_auth or self.proxy_auth,
            verify_list=[self.verify, verify],
            referer=referer,
            accept_encoding=accept_encoding,
            content_callback=content_callback,
            impersonate=impersonate or self.impersonate,
            ja3=ja3 or self.ja3,
            akamai=akamai or self.akamai,
            perk=perk or self.perk,
            extra_fp=extra_fp or self.extra_fp,
            default_headers=(
                self.default_headers if default_headers is None else default_headers
            ),
            quote=quote,
            http_version=http_version or self.http_version,
            interface=interface or self.interface,
            stream=stream,
            max_recv_speed=max_recv_speed,
            multipart=multipart,
            cert=cert or self.cert,
            curl_options=self.curl_options,
            queue_class=_Backpressure,
            event_class=threading.Event,
        )

        state.quit, state.q = quit_now, q
        q.quit = quit_now

        def perform():
            error = None
            try:
                c.perform()
            except CurlError as e:
                error = e
            finally:
                try:
                    self._transfer_ended(slot, c, method, req.url, idle_s)
                finally:
                    try:
                        final = self._parse_response(
                            c,
                            buffer,
                            header_buffer,
                            default_encoding,
                            discard_cookies,
                            request_url=req.url,
                        )
                        final.request = req
                        state.publish(final)
                        if error is not None:
                            q.put_nowait(RequestException(str(error), error.code, final))
                    except BaseException as e:
                        wrapped = RequestException(str(e))
                        wrapped.__cause__ = e
                        q.put_nowait(wrapped)
                    finally:
                        state.done.set()
                        header_recved.set()
                        q.put(STREAM_END)

        state.future = self.executor.submit(perform)
        header_recved.wait()
        with state.meta_lock:
            if state.final is not None:
                rsp = self.response_class()
                state.update(rsp, state.final)
            else:
                rsp = self._parse_response(
                    HeaderView(
                        req.url,
                        header_buffer,
                        self.allow_redirects
                        if allow_redirects is None
                        else allow_redirects,
                    ),
                    buffer,
                    header_buffer,
                    default_encoding,
                    True,
                )
                rsp.metadata_pending = True
                for field in HeaderView.pending:
                    setattr(rsp, field, None)
            rsp.request, rsp.queue, rsp.quit_now, rsp.stream_task = (
                req,
                q,
                quit_now,
                state.future,
            )
            rsp._managed_stream = state
            state.response = weakref.ref(rsp)
            rsp._abandon_finalizer = weakref.finalize(rsp, state.abandon)
        with q.mutex:
            first = q.queue[0] if q.queue else None
        if isinstance(first, BaseException):
            state.finish()
            raise first
        if self.raise_for_status:
            try:
                rsp.raise_for_status()
            except BaseException:
                state.finish()
                raise
        return rsp
    except BaseException:
        state.finish()
        raise
