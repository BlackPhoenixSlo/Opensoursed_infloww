(function () {
  "use strict";

  const API_ORIGIN = "https://service.privacy.com.br";
  let lastToken = null;

  function isApi(url) {
    try { return new URL(String(url || ""), location.href).origin === API_ORIGIN; } catch (_) { return false; }
  }

  function jwtUid(token) {
    try {
      const seg = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
      const uid = JSON.parse(atob(seg + "=".repeat((4 - (seg.length % 4)) % 4))).uid;
      if (typeof uid !== "number" && typeof uid !== "string") return null;
      return /^\d+$/.test(String(uid)) ? String(uid) : null;
    } catch (_) {
      return null;
    }
  }

  function noteAuth(name, value) {
    if (String(name || "").toLowerCase() !== "authorization") return;
    const m = /^Bearer\s+(\S+)$/i.exec(String(value || "").trim());
    if (!m || m[1] === lastToken) return;
    const accountId = jwtUid(m[1]);
    if (!accountId) return;
    lastToken = m[1];
    try {
      window.postMessage({
        __privacy_capture: true,
        payload: {
          platform: "privacy",
          accountId,
          user_agent: navigator.userAgent,
          token: m[1],
        },
      }, location.origin);
    } catch (_) {}
  }

  function noteHeaders(hdrs) {
    if (!hdrs) return;
    if (Array.isArray(hdrs)) for (const [k, v] of hdrs) noteAuth(k, v);
    else if (typeof hdrs.forEach === "function") hdrs.forEach((v, k) => noteAuth(k, v));
    else for (const k of Object.keys(hdrs)) noteAuth(k, hdrs[k]);
  }

  const _fetch = window.fetch;
  window.fetch = function (input, init) {
    try {
      const url = typeof input === "string" || input instanceof URL ? String(input) : (input && input.url) || "";
      if (isApi(url)) {
        noteHeaders(init && init.headers ? init.headers : input && typeof input === "object" ? input.headers : null);
      }
    } catch (_) {}
    return _fetch.apply(this, arguments);
  };

  const _open = XMLHttpRequest.prototype.open;
  const _setHeader = XMLHttpRequest.prototype.setRequestHeader;
  const _send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (m, url, ...rest) {
    this.__p_api = isApi(url);
    this.__p_auth = null;
    return _open.call(this, m, url, ...rest);
  };
  XMLHttpRequest.prototype.setRequestHeader = function (name, value) {
    const out = _setHeader.call(this, name, value);
    if (this.__p_api && String(name || "").toLowerCase() === "authorization") this.__p_auth = this.__p_auth === null ? value : false;
    return out;
  };
  XMLHttpRequest.prototype.send = function (...args) {
    const out = _send.apply(this, args);
    try { if (this.__p_api && this.__p_auth) noteAuth("Authorization", this.__p_auth); } catch (_) {}
    return out;
  };
})();
