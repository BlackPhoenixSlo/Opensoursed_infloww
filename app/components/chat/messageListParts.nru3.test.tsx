import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import * as ofRichText from "@/lib/ofRichText";
import { dateDividerLabel, messageRuns, TranslatableText } from "@/components/chat/messageListParts";
import type { OFMessage } from "@/lib/relay";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("messageListParts hot-path guards (NRU3)", () => {
  it("dateDividerLabel avoids per-call toLocaleDateString and reuses cached Intl.DateTimeFormat", () => {
    const now = new Date(2026, 9, 15, 12, 0, 0);
    dateDividerLabel(new Date(2026, 8, 29, 10, 0, 0).toISOString(), now);
    dateDividerLabel(new Date(2025, 8, 29, 10, 0, 0).toISOString(), now);

    const todayIso = new Date(2026, 9, 15, 0, 5, 0).toISOString();
    const sameYearIsos = Array.from({ length: 20 }, (_, i) => new Date(2026, 7, i + 1, 12, 0, 0).toISOString());
    const priorYearIsos = Array.from({ length: 20 }, (_, i) => new Date(2025, 7, i + 1, 12, 0, 0).toISOString());

    const toLocale = vi.spyOn(Date.prototype, "toLocaleDateString");
    const dtf = vi.spyOn(Intl, "DateTimeFormat");
    const toIso = vi.spyOn(Date.prototype, "toISOString");

    expect(dateDividerLabel(todayIso, now)).toBe("Today");
    for (let i = 0; i < 20; i++) {
      expect(dateDividerLabel(sameYearIsos[i], now)).toBeTruthy();
      expect(dateDividerLabel(priorYearIsos[i], now)).toBeTruthy();
    }

    expect(toLocale).not.toHaveBeenCalled();
    expect(dtf).not.toHaveBeenCalled();
    expect(toIso).not.toHaveBeenCalled();
  });

  it("TranslatableText does not run a discarded ofPlainText parse when rendering OF HTML directly", () => {
    const spy = vi.spyOn(ofRichText, "ofPlainText");
    const { container } = render(
      <TranslatableText
        raw="<p>Hey <strong>babe</strong> check this out</p>"
        translation={{ kind: "off" }}
      />,
    );
    expect(container.textContent).toContain("Hey babe check this out");
    expect(spy).not.toHaveBeenCalled();
  });

  it("messageRuns preserves grouping by side, minute, sentBy, unattributed, and receipt", () => {
    const mk = (id: number, createdAt: string, fromId: number): OFMessage => ({
      id, text: `m${id}`, createdAt, fromUser: { id: fromId }, isFree: true, price: 0,
    } as OFMessage);
    const msgs = [
      mk(1, "2026-10-15T12:00:05Z", 100),
      mk(2, "2026-10-15T12:00:40Z", 100),
      mk(3, "2026-10-15T12:01:05Z", 100),
      mk(4, "2026-10-15T12:01:20Z", 999),
    ];
    const labels = [
      { sentBy: null, receipt: null },
      { sentBy: null, receipt: null },
      { sentBy: null, receipt: null },
      { sentBy: "Alex", receipt: "seen" as const },
    ];
    expect(messageRuns(msgs, 999, labels).map((r) => r.map((m) => m.id))).toEqual([[1, 2], [3], [4]]);
  });
});
