"use client";


import { useCallback, useId, useRef, useState } from "react";
import { ChevronDown, Languages } from "lucide-react";

import { SwitchTrack } from "@/components/ui/SwitchTrack";
import { useHideOriginal, useTranslateMode, useTranslateTarget } from "@/hooks/useTranslateMode";
import { useTranslateOnSend } from "@/lib/appliedSettings";
import { LANGUAGES, languageName, useSendTranslated } from "@/lib/fanLanguage";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import { MENU_PANEL } from "./MenuParts";
import { useMenuDismiss } from "./useMenuDismiss";

const G = MP.ours.HeaderTranslate;

export function HeaderTranslate({ accountId = null }: { accountId?: string | null } = {}) {
  const [on, setOn] = useTranslateMode();
  const [target, setTarget] = useTranslateTarget();
  const [hideOriginal, setHideOriginal] = useHideOriginal();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  useMenuDismiss(rootRef, open, useCallback(() => setOpen(false), []));
  const id = useId();
  const hideLabel = `${id}-hide`;

  return (
    <div ref={rootRef} className="relative flex items-center">
      <button
        type="button"
        onClick={() => setOn(!on)}
        aria-pressed={on}
        aria-label="Translate messages"
        title={on
          ? `Translating fan messages into ${languageName(target)}: click to turn off`
          : `Translate fan messages into ${languageName(target)}`}
        className={cn(
          G.toggle, "grid place-items-center transition-colors",
          on ? "bg-white text-accent" : "text-fg-dim hover:text-fg hover:bg-bg-elev-1",
        )}
      >
        <Languages aria-hidden className={G.icon} />
      </button>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-label="Translation settings"
        title="Translation settings"
        className={cn(G.chevron, "grid place-items-center text-fg-dim hover:text-fg")}
      >
        <ChevronDown aria-hidden className={G.chevronIcon} />
      </button>
      {open && (
        <section id={id} aria-label="Translation settings" className={cn(MENU_PANEL, G.pop, "absolute text-fg")}>
          <label htmlFor={`${id}-lang`} className={cn(MP.menu.head, "block text-fg-dim")}>
            Translate messages from fans into
          </label>
          <div className={MP.menu.row}>
            <select
              id={`${id}-lang`}
              value={target}
              onChange={(e) => setTarget(e.target.value)}
              className={cn(G.select, "w-full bg-transparent border-border")}
            >
              {LANGUAGES.map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}
            </select>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={hideOriginal}
            aria-labelledby={hideLabel}
            onClick={() => setHideOriginal(!hideOriginal)}
            className={cn(MP.menu.row, "flex w-full items-center text-left hover:bg-bg-elev-1")}
          >
            <span id={hideLabel} className="flex-1 min-w-0">
              <span className="block">Hide original text</span>
              <span className={cn(G.hint, "block text-fg-dim")}>Show translated text only</span>
            </span>
            <SwitchTrack on={hideOriginal} />
          </button>
          {accountId && <SendRepliesSwitch accountId={accountId} />}
        </section>
      )}
    </div>
  );
}

function SendRepliesSwitch({ accountId }: { accountId: string }) {
  const allowed = useTranslateOnSend(accountId);
  const [on, setOn] = useSendTranslated(accountId);
  const labelId = `${useId()}-send`;
  if (!allowed) return null;
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-labelledby={labelId}
      onClick={() => setOn(!on)}
      className={cn(MP.menu.row, "flex w-full items-center text-left hover:bg-bg-elev-1")}
    >
      <span id={labelId} className="flex-1 min-w-0">
        <span className="block">Auto-translate on send</span>
        <span className={cn(G.hint, "block text-fg-dim")}>Send replies in the fan&apos;s language</span>
      </span>
      <SwitchTrack on={on} />
    </button>
  );
}
