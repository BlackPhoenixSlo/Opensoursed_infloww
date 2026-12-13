const CAPTURED = "openinflowwww:account-session-captured";
const byAccount = new Map<string, Set<() => void>>();
let attached = false;

function dispatch(event: Event) {
  const id = (event as CustomEvent<string>).detail;
  const set = byAccount.get(id);
  if (set) for (const fn of [...set]) fn();
}

export function accountSessionCaptured(accountId: string) {
  window.dispatchEvent(new CustomEvent(CAPTURED, { detail: accountId }));
}

export function onAccountSessionCaptured(accountId: string, reset: () => void) {
  let set = byAccount.get(accountId);
  if (!set) byAccount.set(accountId, (set = new Set()));
  set.add(reset);
  if (!attached) {
    attached = true;
    window.addEventListener(CAPTURED, dispatch);
  }
  return () => {
    set.delete(reset);
    if (set.size === 0 && byAccount.get(accountId) === set) byAccount.delete(accountId);
    if (byAccount.size === 0 && attached) {
      attached = false;
      window.removeEventListener(CAPTURED, dispatch);
    }
  };
}
