"use client";


import { useReducer, useState } from "react";

import { useCreateOwnerToken, useOwnerTokens, useRevokeOwnerToken, type OwnerToken } from "@/hooks/useOwnerTokens";
import {
  accessTokensFormReducer, buildPayload, canSubmit, INITIAL_FORM, NAME_MAX, TOKEN_DAYS, toTokenAccess, toTokenDays,
} from "@/components/settings/accessTokensForm";
import {
  Card, Field, FieldInput, FieldSelect, IF_BTN, IF_BTN_PRIMARY, LoadError, SettingsTable, TABLE_CELL, TABLE_ROW,
} from "@/components/settings/SettingsPanel";
import { CopyButton } from "@/components/ui/CopyButton";
import { IfModal } from "@/components/ui/infloww";
import { ifConfirm } from "@/components/ui/ifConfirm";
import { cn } from "@/lib/utils";

const TIP = "text-[length:var(--if-fs-sm)] leading-5 text-[var(--if-fg-2)]";
const DAY_OPTIONS = TOKEN_DAYS.map((d) => ({ value: String(d), label: d === 365 ? "1 year" : `${d} days` }));
const FORM_ID = "access-token-form";
const ACCESS_OPTIONS = [
  { value: "full", label: "Full: every MCP tool, including ones that change things" },
  { value: "read", label: "Read only: totals, bot decisions and fan chats; changes nothing" },
];
const ACCESS_LABEL = { full: "Full", read: "Read only" } as const;

const day = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString() : "—");

function state(t: OwnerToken, now: number): "revoked" | "expired" | "active" {
  if (t.revoked_at) return "revoked";
  return Date.parse(t.expires_at) <= now ? "expired" : "active";
}

export default function AccessTokensCard() {
  const q = useOwnerTokens();
  const createM = useCreateOwnerToken();
  const revokeM = useRevokeOwnerToken();
  const [form, dispatch] = useReducer(accessTokensFormReducer, INITIAL_FORM);
  const close = () => { dispatch({ type: "close" }); createM.reset(); };
  const revokeMismatch = (id: number, name: string) => {
    dispatch({ type: "revoking" });
    revokeM.mutate(id, {
      onSuccess: () => dispatch({
        type: "error",
        value: "The server did not apply the requested access level; the token was revoked. Reload and try again.",
      }),
      onError: () => dispatch({
        type: "error",
        value: `The server did not apply the requested access level and automatic revoke failed for "${name}". Revoke it below or retry.`,
        unrevoked: { id, name },
      }),
    });
  };
  const submit = () => {
    if (!canSubmit(form)) return;
    const payload = buildPayload(form);
    createM.mutate(payload, {
      onSuccess: (r) => {
        if ((r.access ?? "full") !== payload.access) {
          if (typeof r.id === "number") {
            revokeMismatch(r.id, r.name);
          } else {
            dispatch({ type: "error", value: "The server did not apply the requested access level. Reload and try again." });
          }
          return;
        }
        dispatch({ type: "created", name: r.name, token: r.token });
      },
    });
  };
  const revoke = async (t: OwnerToken) => {
    if (await ifConfirm(`Revoke "${t.name}"? Apps using it stop working at once.`, { confirmLabel: "Revoke", danger: true })) {
      revokeM.mutate(t.id);
    }
  };
  const tokens = q.data?.tokens ?? [];
  const [now] = useState(() => Date.now());

  return (
    <Card
      title="Access tokens"
      control={<button type="button" className={IF_BTN} onClick={() => dispatch({ type: "open" })}>New token</button>}
    >
      <p className={TIP}>
        Lets an AI app (an MCP client such as Claude Desktop) use the MCP tools as you, on your own models
        only, and download the report files they make. Nothing else in the app accepts it. Keep a token secret, like a password.
      </p>
      <LoadError error={q.error} />
      {!form.open && revokeM.error && <p role="alert" className="mt-2 text-sm text-[var(--if-danger)]">{revokeM.error.message}</p>}
      {tokens.length > 0 && (
        <div className="mt-4">
          <SettingsTable aria-label="Access tokens" columns={["Name", "Access", "Token", "Expires", "Last used", ""]}>
            {tokens.map((t) => {
              const st = state(t, now);
              return (
                <tr key={t.id} className={TABLE_ROW}>
                  <td className={TABLE_CELL}>{t.name}</td>
                  <td className={TABLE_CELL}>{ACCESS_LABEL[t.access]}</td>
                  <td className={cn(TABLE_CELL, "font-mono text-[var(--if-fg-2)]")}>{t.hint}</td>
                  <td className={TABLE_CELL}>{day(t.expires_at)}</td>
                  <td className={TABLE_CELL}>{t.last_used_at ? day(t.last_used_at) : "Never"}</td>
                  <td className={cn(TABLE_CELL, "text-right")}>
                    {st === "active" ? (
                      <button type="button" className={IF_BTN} disabled={revokeM.isPending} onClick={() => void revoke(t)}>
                        Revoke
                      </button>
                    ) : (
                      <span className="text-[var(--if-fg-3)]">{st === "revoked" ? "Revoked" : "Expired"}</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </SettingsTable>
        </div>
      )}
      {form.open && (
        <IfModal
          title={form.created ? "Copy your access token" : "New access token"}
          onClose={close}
          footer={form.created ? (
            <button type="button" className={IF_BTN_PRIMARY} onClick={close}>Done</button>
          ) : (
            <>
              <button type="button" className={IF_BTN} onClick={close}>Cancel</button>
              <button type="submit" form={FORM_ID} className={IF_BTN_PRIMARY} disabled={!canSubmit(form) || createM.isPending}>
                {createM.isPending ? "Creating…" : "Create"}
              </button>
            </>
          )}
        >
          {form.created ? (
            <>
              <p className={`mb-3 ${TIP}`}>
                Copy &quot;{form.created.name}&quot; now and paste it into your AI app. It is not shown again.
              </p>
              <div className="flex items-center gap-2">
                <FieldInput readOnly aria-label="Access token" value={form.created.token} className="font-mono" onFocus={(e) => e.currentTarget.select()} />
                <CopyButton bare text={form.created.token} label="Copy" doneLabel="Copied" holdMs={2000} className={IF_BTN} />
              </div>
            </>
          ) : (
            <form id={FORM_ID} onSubmit={(e) => { e.preventDefault(); submit(); }}>
              <Field label="Name" htmlFor="access-token-name">
                <FieldInput
                  id="access-token-name"
                  value={form.name}
                  maxLength={NAME_MAX}
                  placeholder="e.g. Claude Desktop"
                  autoFocus
                  onChange={(e) => dispatch({ type: "name", value: e.target.value })}
                />
              </Field>
              <Field label="Expires in" htmlFor="access-token-days">
                <FieldSelect
                  id="access-token-days"
                  value={String(form.days)}
                  options={DAY_OPTIONS}
                  onChange={(v) => dispatch({ type: "days", value: toTokenDays(v) })}
                />
              </Field>
              <Field label="Access" htmlFor="access-token-access">
                <FieldSelect
                  id="access-token-access"
                  value={form.access}
                  options={ACCESS_OPTIONS}
                  onChange={(v) => dispatch({ type: "access", value: toTokenAccess(v) })}
                />
              </Field>
              {form.revoking && (
                <p role="status" className={TIP}>
                  The server did not apply the requested access level — revoking that token…
                </p>
              )}
              {(form.error || createM.error) && (
                <div role="alert" className="flex flex-wrap items-center gap-2 text-sm text-[var(--if-danger)]">
                  <span>{form.error ?? createM.error?.message}</span>
                  {form.unrevoked && (
                    <button
                      type="button"
                      className={IF_BTN}
                      disabled={revokeM.isPending}
                      onClick={() => form.unrevoked && revokeMismatch(form.unrevoked.id, form.unrevoked.name)}
                    >
                      Retry revoke
                    </button>
                  )}
                </div>
              )}
            </form>
          )}
        </IfModal>
      )}
    </Card>
  );
}
