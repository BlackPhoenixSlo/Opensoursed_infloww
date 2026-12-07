// The desktop shell denies clipboard permissions, so writeText rejects there; execCommand("copy") still works.
export async function copyText(text: string, doc: Document = document): Promise<boolean> {
  try {
    const clipboard = doc.defaultView?.navigator.clipboard;
    if (clipboard?.writeText) {
      await clipboard.writeText(text);
      return true;
    }
  } catch { }
  return execCopy(doc, text);
}

export async function copyTextOrThrow(text: string, doc?: Document | null): Promise<void> {
  if (!(await copyText(text, doc ?? document))) throw new Error("no clipboard");
}

function execCopy(doc: Document, text: string): boolean {
  const prev = doc.activeElement as HTMLElement | null;
  const ta = doc.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.cssText = "position:fixed;top:0;left:0;opacity:0;pointer-events:none";
  (prev?.closest("[role=dialog]") ?? doc.body).appendChild(ta);
  ta.focus();
  ta.select();
  let ok = false;
  try {
    ok = doc.execCommand("copy");
  } catch { }
  ta.remove();
  prev?.focus?.();
  return ok;
}
