(function () {
  "use strict";

  window.addEventListener("message", (event) => {
    if (event.source !== window) return;
    const data = event.data;
    if (!data || data.__privacy_capture !== true || !data.payload) return;

    const p = data.payload;
    if (p.platform !== "privacy" || typeof p.token !== "string" || !p.token) return;
    if (typeof p.accountId !== "string" || !/^\d+$/.test(p.accountId)) return;

    chrome.storage.local.set({
      lastPrivacyCapture: {
        platform: "privacy",
        accountId: p.accountId,
        user_agent: typeof p.user_agent === "string" ? p.user_agent : null,
        token: p.token,
        capturedAt: new Date().toISOString(),
      },
    }).catch(() => {});
  });
})();
