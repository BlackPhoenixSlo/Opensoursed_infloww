# Blob and data downloads in the Android shell go through a Shell save, not the DownloadListener

**Status: accepted** (2026-12-01, `.scratch/android-app/issues/03` §1, reconciled with the codex adversary).

Capacitor's Android web view ignores `<a download>` entirely, and the phone UI builds CSV, XLSX, invoice PDF and QR exports as blob or data URLs. A reader will expect the shell's DownloadListener, which already sends http(s) files to the system DownloadManager, to take these as well. It cannot: DownloadManager only fetches URLs, and the page revokes its blob URLs at 0 ms. We decided the page owns this path. `csv.saveBlob` gets an Android-shell branch that passes `{name, mime, data: base64}` to `Capacitor.Plugins.AndroidShell.saveFile`, which writes to MediaStore Downloads on API 29+ or to the app's own external folder on 24–28, with no storage permission. A native rejection shows an error toast, not an anchor click. The OF-mirror invoice and QR downloads switch to `saveBlob`. Browsers, including mobile Chrome, keep the anchor path unchanged. We chose it because the fix sits in the one helper every export already uses, and a global `anchor.click` patch or having the shell fetch the blob URL were each fragile or impossible. The costs: every new blob or data download in the web app must call `saveBlob`, or it will do nothing in the shell without any error, so the vitest asserting mirrors call `saveBlob` has to grow with them. Base64 over the bridge limits a saved file to a few MB until `saveFile` streams.

## Considered Options

- **Shell fetches the blob URL in `onDownloadStart`.** Rejected: the URL is already revoked.
- **Global `HTMLAnchorElement.click` patch in the page.** Rejected: it catches every anchor, and silent misses are harder to spot than a missing `saveBlob` call.
