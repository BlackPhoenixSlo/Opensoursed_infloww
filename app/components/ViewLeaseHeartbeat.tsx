"use client";

import { useEffect } from "react";
import { focusManager } from "@tanstack/react-query";

import { useScope } from "@/contexts/ScopeContext";
import { eventBus } from "@/lib/events";
import {
  holdLease, nextOpen, onLeaseHolds, OPENED_WAIT_MS, postLease, postResumeLease, tabId, VIEW_LEASE_RENEW_MS,
} from "@/lib/viewLease";
import {
  leaseBody, nextSend, SELECTED_SOURCE, shouldPostNow, startLease, viewLeaseReducer, type Action,
} from "@/lib/viewLeaseState";

export function ViewLeaseHeartbeat() {
  const { scope } = useScope();
  const selected = scope.kind === "model" ? scope.accountId : null;
  useEffect(() => (selected ? holdLease(SELECTED_SOURCE, [selected]) : undefined), [selected]);

  useEffect(() => {
    let state = startLease(nextOpen());
    let closed = false;
    let renew: ReturnType<typeof setInterval> | null = null;

    const syncRenew = () => {
      const want = !closed && nextSend(state) !== null;
      if (want && renew === null) renew = setInterval(post, VIEW_LEASE_RENEW_MS);
      else if (!want && renew !== null) {
        clearInterval(renew);
        renew = null;
      }
    };
    const post = () => {
      const send = nextSend(state);
      if (!send) return;
      const { opens } = state;
      const body = leaseBody(state, tabId());
      if (body.opened) dispatch({ type: "Posting", opens });
      void (send === "resume" ? postResumeLease : postLease)(body, opens).then(
        () => dispatch({ type: "Posted", opened: body.opened, opens }),
        () => dispatch({ type: "Failed", opened: body.opened, opens }),
      );
    };
    const dispatch = (action: Action) => {
      if (closed) return;
      const prev = state;
      state = viewLeaseReducer(state, action);
      if (shouldPostNow(prev, state)) post();
      syncRenew();
    };
    const read = () => {
      const hidden = document.visibilityState === "hidden";
      dispatch({ type: "Idle", idle: !hidden && !focusManager.isFocused() });
      dispatch({ type: hidden ? "Hidden" : "Shown", at: Date.now() });
    };
    const cache = (e: PageTransitionEvent) => { if (e.persisted) dispatch({ type: "Cached", at: Date.now() }); };
    const restore = (e: PageTransitionEvent) => { if (e.persisted) dispatch({ type: "Resumed" }); };

    const offHolds = onLeaseHolds((source, accountIds) => dispatch(accountIds.length
      ? { type: "Hold", source, accountIds } : { type: "Release", source }));
    read();
    const offFocus = focusManager.subscribe(read);
    document.addEventListener("visibilitychange", read);
    window.addEventListener("pagehide", cache);
    window.addEventListener("pageshow", restore);
    const ready = setTimeout(() => dispatch({ type: "Opened" }), OPENED_WAIT_MS);
    const offBus = eventBus.onStateChange((connected) => { if (connected) dispatch({ type: "Opened" }); });
    syncRenew();
    return () => {
      closed = true;
      offHolds();
      offFocus();
      offBus();
      document.removeEventListener("visibilitychange", read);
      window.removeEventListener("pagehide", cache);
      window.removeEventListener("pageshow", restore);
      clearTimeout(ready);
      if (renew !== null) clearInterval(renew);
    };
  }, []);

  return null;
}
