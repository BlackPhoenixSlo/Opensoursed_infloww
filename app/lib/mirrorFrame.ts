export function withCreator(href: string, creator: string | null): string {
  if (!creator) return href;
  const hashAt = href.indexOf("#");
  const base = hashAt < 0 ? href : href.slice(0, hashAt);
  const hash = hashAt < 0 ? "" : href.slice(hashAt);
  const queryAt = base.indexOf("?");
  if (queryAt >= 0 && new URLSearchParams(base.slice(queryAt + 1)).has("creator")) return href;
  return `${base}${queryAt < 0 ? "?" : "&"}creator=${encodeURIComponent(creator)}${hash}`;
}

export function onFrameReady(frame: HTMLIFrameElement, ready: (doc: Document) => void | (() => void)): () => void {
  let clean: void | (() => void);
  let seen: Document | null = null;
  let leaving: Document | null = null;
  let raf: number | null = null;
  const schedule = () => {
    if (raf === null) raf = requestAnimationFrame(watch);
  };
  const onHide = () => {
    leaving = seen;
    schedule();
  };
  const bind = (doc: Document | null) => {
    clean?.();
    seen = doc;
    if (!doc) {
      clean = undefined;
      return;
    }
    const view = doc.defaultView;
    const release = ready(doc);
    const onParsed = () => bind(doc);
    view?.addEventListener("pagehide", onHide);
    if (doc.readyState === "loading") doc.addEventListener("DOMContentLoaded", onParsed, { once: true });
    clean = () => {
      view?.removeEventListener("pagehide", onHide);
      doc.removeEventListener("DOMContentLoaded", onParsed);
      release?.();
    };
  };
  const watch = () => {
    raf = null;
    const doc = frame.contentDocument;
    if (doc !== seen) {
      leaving = null;
      bind(doc);
    }
    if (leaving || (doc && (doc.readyState !== "complete" || doc.URL === "about:blank"))) schedule();
  };
  const onLoad = () => {
    leaving = null;
    bind(frame.contentDocument);
  };
  watch();
  frame.addEventListener("load", onLoad);
  return () => {
    if (raf !== null) cancelAnimationFrame(raf);
    frame.removeEventListener("load", onLoad);
    clean?.();
  };
}

function linksIn(root: Document | ShadowRoot, prefix: string): Element[] {
  const hosts = [...root.querySelectorAll("*")].flatMap((el) => (el.shadowRoot ? linksIn(el.shadowRoot, prefix) : []));
  return [...root.querySelectorAll(`a[href^="${prefix}"]`), ...hosts];
}

const isAnchor = (n: EventTarget): n is Element => (n as Node).nodeType === 1 && (n as Element).localName === "a";

export function routeFrameLinks(doc: Document, prefix: string, creator: string | null, push: (href: string) => void): () => void {
  for (const a of linksIn(doc, prefix)) a.setAttribute("href", withCreator(a.getAttribute("href")!, creator));
  const onClick = (ev: MouseEvent) => {
    const href = ev.composedPath().find(isAnchor)?.getAttribute("href");
    if (!href) return;
    if (href === "#") return ev.preventDefault();
    if (ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    if (!href.startsWith(prefix)) return;
    ev.preventDefault();
    push(withCreator(href, creator));
  };
  doc.addEventListener("click", onClick);
  return () => doc.removeEventListener("click", onClick);
}
