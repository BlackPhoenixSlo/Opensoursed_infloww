"use client";

import { useId, useRef, type ReactNode, type RefObject } from "react";

import { EmojiQuickRow } from "@/components/chat/EmojiBar";
import { TagCreatorsPicker, TaggedCreatorChips, type TaggedCreatorChoice } from "@/components/chat/TagCreatorsPicker";
import { IfCard, IfInput } from "@/components/ui/infloww";
import { previewIdsFor } from "@/lib/composeDraft";
import { sanitizePriceInput } from "@/lib/priceInput";
import type { VaultMedia } from "@/lib/relay";

import { AaButton, ComposeTextBox, type ComposeTextBoxHandle } from "./ComposeTextBox";
import { MediaTray } from "./MediaTray";
import { ExtraRow } from "./NumField";

export function ppvLabel(attached: readonly VaultMedia[], price: number, previewCount: number): string {
  const locked = price > 0 ? attached.length - previewIdsFor(attached, previewCount, price).length : 0;
  return `${locked} of ${attached.length} selected as PPV`;
}

export interface MessageCardPaid {
  attached: VaultMedia[];
  onAttached: (next: VaultMedia[]) => void;
  onOpenVaultPicker: () => void;
  price: string;
  onPrice: (v: string) => void;
  numericPrice: number;
  previewCount: number;
  onPreviewCount: (n: number) => void;
  lockedText: boolean;
  onLockedText: (on: boolean) => void;
}

export interface MessageCardProps {
  accountId: string | null;
  text: string;
  onText: (v: string) => void;
  textRef?: RefObject<ComposeTextBoxHandle | null>;
  rich?: boolean;
  toolbar?: boolean;
  onAa?: () => void;
  onEmoji?: (em: string) => void;
  maxLength?: number;
  disabled?: boolean;
  tools?: ReactNode;
  below?: ReactNode;
  paid?: MessageCardPaid;
  tags?: { selected: TaggedCreatorChoice[]; onChange: (next: TaggedCreatorChoice[]) => void };
  extras?: ReactNode;
  labelExtras?: boolean;
}

export function MessageCard({
  accountId, text, onText, textRef, rich = false, toolbar = false, onAa, onEmoji, maxLength, disabled,
  tools, below, paid, tags, extras, labelExtras = false,
}: MessageCardProps) {
  const ownRef = useRef<ComposeTextBoxHandle | null>(null);
  const ref = textRef ?? ownRef;
  const priceId = useId();
  const insert = onEmoji ?? ((em: string) => (ref.current ? ref.current.insert(em) : onText(text + em)));

  return (
    <IfCard title="Message" collapsible disabled={disabled}>
      <div className="mt-4 flex rounded-md border border-border max-md:flex-col">
        <div className="w-40 shrink-0 border-border p-3 md:border-r max-md:border-b">
          <div className="px-2 pb-1 text-[12px] text-fg-dim">Collection</div>
          <ul aria-label="Collection">
            <li aria-current="true"
              className="rounded-md bg-accent/10 px-2 py-1.5 text-[14px] text-[var(--inf-accent-text,var(--color-accent))]">
              Collection1
            </li>
          </ul>
        </div>
        <div className="min-w-0 flex-1 space-y-3 p-4">
          <h4 className="text-[14px] font-medium text-fg">Collection1</h4>
          <div className="space-y-2 rounded-md border border-border p-3">
            <div className="text-[14px] font-medium text-fg">First message</div>
            <ComposeTextBox
              ref={ref}
              value={text}
              onChange={onText}
              placeholder="Enter your message..."
              ariaLabel="Message"
              rows={4}
              rich={rich}
              toolbar={toolbar}
              maxLength={maxLength}
              disabled={disabled}
            />
            <div className="flex flex-wrap items-center gap-1.5">
              {onAa && <AaButton on={toolbar} onToggle={onAa} />}
              <EmojiQuickRow onInsert={insert} disabled={disabled} />
              {tools && <ExtraRow extra={labelExtras}>{tools}</ExtraRow>}
            </div>
            {below}
            {paid && (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2 text-[14px] text-fg">
                  <div className="flex items-center gap-1.5">
                    <label htmlFor={priceId}>Message price:</label>
                    <span aria-hidden>$</span>
                    <IfInput
                      id={priceId}
                      type="text"
                      inputMode="decimal"
                      value={paid.price}
                      onChange={(e) => paid.onPrice(sanitizePriceInput(e.target.value))}
                      placeholder="0.00"
                      className="w-28 max-md:text-base"
                    />
                  </div>
                  <span className="text-fg-dim">{ppvLabel(paid.attached, paid.numericPrice, paid.previewCount)}</span>
                </div>
                {paid.numericPrice > 0 && (
                  <ExtraRow extra={labelExtras}>
                    <label className="flex cursor-pointer select-none items-center gap-2">
                      <input
                        type="checkbox"
                        checked={paid.lockedText}
                        onChange={(e) => paid.onLockedText(e.target.checked)}
                        className="h-4 w-4 accent-accent"
                      />
                      Lock the text too (fan must pay to read)
                    </label>
                  </ExtraRow>
                )}
                <MediaTray
                  accountId={accountId}
                  attached={paid.attached}
                  onChange={paid.onAttached}
                  onOpenVaultPicker={paid.onOpenVaultPicker}
                  price={paid.numericPrice}
                  previewCount={paid.previewCount}
                  onPreviewCountChange={paid.onPreviewCount}
                  selectTile
                />
              </>
            )}
          </div>
          {tags && (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-[14px] text-fg">Tag other Creator(s)</span>
                <TagCreatorsPicker accountId={accountId} selected={tags.selected} onChange={tags.onChange} addLabel="Add Creator" />
              </div>
              <TaggedCreatorChips selected={tags.selected} onChange={tags.onChange} />
            </div>
          )}
          {extras}
        </div>
      </div>
    </IfCard>
  );
}
