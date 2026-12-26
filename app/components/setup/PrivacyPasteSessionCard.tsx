"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { relay, RelayError } from "@/lib/relay";
import { Card, Textarea } from "@/components/ui/primitives";
import { buildPayload, failureText, parsePrivacyBlob, PRIVACY_T, type PrivacySessionBlob } from "@/components/setup/privacyLogin";
import { useReportBusy } from "@/components/setup/useReportBusy";

interface PrivacySessionResponse {
  ok: boolean;
  account_id: string;
  platform: string;
  name: string | null;
}

export default function PrivacyPasteSessionCard({ onLinked, initialNickname = "", formId, expectedAccountId, onBusy }: {
  onLinked?: (accountId: string) => void;
  initialNickname?: string;
  formId: string;
  expectedAccountId?: string;
  onBusy?: (busy: boolean) => void;
}) {
  const qc = useQueryClient();
  const blobRef = useRef<HTMLTextAreaElement>(null);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);

  const connectM = useMutation<PrivacySessionResponse, RelayError, PrivacySessionBlob>({
    mutationFn: (body) => relay.post<PrivacySessionResponse>("/admin/session/privacy", body, { cellAccountId: body.accountId }),
    networkMode: "always",
  });
  useReportBusy(connectM.isPending, onBusy);

  async function submit() {
    if (connectM.isPending) return;
    setResult(null);
    const parsed = parsePrivacyBlob(blobRef.current?.value ?? "", expectedAccountId);
    if (!parsed.ok) {
      setResult({ ok: false, text: parsed.text });
      return;
    }

    try {
      const data = await connectM.mutateAsync(buildPayload(parsed.blob, initialNickname));
      setResult({
        ok: true,
        text: `✓ Connected privacy.com.br account ${data.account_id}` + (data.name ? ` (${data.name})` : ""),
      });
      if (blobRef.current) blobRef.current.value = "";
      qc.invalidateQueries({ queryKey: ["accounts"] });
      qc.invalidateQueries({ queryKey: ["health-all"] });
      if (data.account_id) onLinked?.(data.account_id);
    } catch (err) {
      setResult({
        ok: false,
        text: err instanceof RelayError ? failureText(err.status, err.body, parsed.blob.token) : PRIVACY_T.unreachable,
      });
    }
  }

  return (
    <Card>
      <form
        id={formId}
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <div>
          <h2 className="text-base font-semibold mb-1">Connect privacy.com.br</h2>
          <p className="text-sm text-fg-dim leading-relaxed mb-3">
            Install the <strong>Chatterly Login Capture</strong> extension, click{" "}
            <strong>Log in to privacy.com.br</strong> in it, sign in, then click{" "}
            <strong>Copy privacy.com.br session</strong>, and paste the copied JSON here.
          </p>
        </div>

        {/* Uncontrolled: a controlled value put the token into innerHTML. */}
        <Textarea
          rows={6}
          placeholder={'{ "platform": "privacy", "accountId": "…", "user_agent": "…", "token": "…" }'}
          ref={blobRef}
          className="font-mono"
        />

        {connectM.isPending && <p className="text-xs text-fg-dim">Connecting…</p>}

        {result && (
          <pre
            className={
              "bg-bg-elev-1 border border-border rounded-lg p-3 text-[11px] font-mono whitespace-pre-wrap overflow-auto max-h-60 " +
              (result.ok ? "text-ok" : "text-err")
            }
          >
            {result.text}
          </pre>
        )}
      </form>
    </Card>
  );
}
