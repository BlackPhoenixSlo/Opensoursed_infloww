"use client";


import { useRef, useState, type Dispatch, type SetStateAction } from "react";
import { Library } from "lucide-react";

import { VaultPicker } from "@/components/chat/VaultPicker";
import { TagCreatorsPicker, TaggedCreatorChips, type TaggedCreatorChoice } from "@/components/chat/TagCreatorsPicker";
import { EmojiQuickRow } from "@/components/chat/EmojiBar";
import { EmojiPickerButton, insertAtCursor } from "@/components/chat/EmojiPickerButton";
import { GifPickerButton, GifPickerStrip, type PickedGif } from "@/components/chat/GifPicker";
import { Input, Textarea } from "@/components/ui/primitives";
import { IfButton } from "@/components/ui/infloww";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import type { VaultMedia } from "@/lib/relay";
import { mirrorThumbSrc, proxyImage } from "@/lib/mediaUrl";
import { useSensitiveHits } from "@/lib/sensitiveWords";
import { priceNote } from "@/lib/sendGuards";
import { SensitiveWordWarning } from "@/components/chat/SensitiveWordWarning";
import { ScriptTagsField } from "@/components/settings/ScriptTagsField";
import { OfRichTextEditor, type OfRichTextEditorHandle } from "@/components/ui/OfRichTextEditor";
import { isOfHtml, ofPlainText } from "@/lib/ofRichText";
import { plainLength } from "@/lib/ofRichTextEditor";
import { useCanOrFallback } from "@/hooks/useCan";

export { extractError } from "@/components/settings/extractError";
export { SCRIPT_TAG_MAX } from "@/components/settings/ScriptTagsField";

export interface TemplateDraft {
  id: string | number | null;
  title: string;
  text: string;
  price: string;
  lockedText: boolean;
  attached: VaultMedia[];
  previews: number[];
  taggedCreators: TaggedCreatorChoice[];
  gif: PickedGif | null;
  scriptId: string;
  scriptStep: string;
  tags: string[];
  notes: string;
}

export const EMPTY_REPLY: TemplateDraft = {
  id: null,
  title: "",
  text: "",
  price: "",
  lockedText: false,
  attached: [],
  previews: [],
  taggedCreators: [],
  gif: null,
  scriptId: "",
  scriptStep: "",
  tags: [],
  notes: "",
};

export function revealDraft() {
  if (window.matchMedia("(min-width: 768px)").matches) return;
  requestAnimationFrame(() => {
    document.getElementById("tpl-draft")?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  });
}

export const SCRIPT_NAME_MAX = 64;
export const SCRIPT_TEXT_MAX = 6500;
export const SCRIPT_NOTES_MAX = 256;

const FIELD_LABEL = "block text-sm mb-1";

export function TemplateDraftEditor({
  draft, setDraft, accountId, saving, saveErr, onSave, tagOptions = [], sequenceOptions = [],
}: {
  draft: TemplateDraft;
  setDraft: Dispatch<SetStateAction<TemplateDraft | null>>;
  accountId: string | null;
  saving: boolean;
  saveErr: string | null;
  onSave: () => void;
  tagOptions?: string[];
  sequenceOptions?: string[];
}) {
  const [pickerOpen, setPickerOpen] = useState(false);
  const [gifPickerOpen, setGifPickerOpen] = useState(false);
  const richRef = useRef<OfRichTextEditorHandle>(null);
  const rich = useCanOrFallback(accountId, "rich_text");
  const priceNum = Number(draft.price);
  const belowMin = priceNote(priceNum) !== null;
  const sensitiveHits = useSensitiveHits(isOfHtml(draft.text) ? ofPlainText(draft.text) : draft.text, accountId);
  const saveDisabled =
    !draft.text.trim() || saving || sensitiveHits.length > 0 || plainLength(draft.text) > SCRIPT_TEXT_MAX ||
    !draft.title.trim() || belowMin || (!!draft.scriptId.trim() && !/^\d+$/.test(draft.scriptStep.trim()));
  const saveButton = (
    <IfButton variant="primary" onClick={onSave} disabled={saveDisabled}>
      OK
    </IfButton>
  );

  const tagCreators = (
    <>
      <TagCreatorsPicker
        accountId={accountId}
        selected={draft.taggedCreators}
        onChange={(next) => setDraft((d) => d && { ...d, taggedCreators: next })}
      />
      {draft.taggedCreators.length > 0 && (
        <div className="flex-1 min-w-0">
          <TaggedCreatorChips
            selected={draft.taggedCreators}
            onChange={(next) => setDraft((d) => d && { ...d, taggedCreators: next })}
          />
        </div>
      )}
    </>
  );
  const togglePreview = (id: number) =>
    setDraft((d) => {
      if (!d) return d;
      const has = d.previews.includes(id);
      return { ...d, previews: has ? d.previews.filter((x) => x !== id) : [...d.previews, id] };
    });
  const paidCount = draft.attached.filter((m) => !draft.previews.includes(m.id)).length;

  const priceRow = (
    <div className="flex items-center gap-4 flex-wrap">
      <label className="text-xs text-fg-dim flex items-center gap-2">
        Message price
        <Input
          type="text"
          inputMode="decimal"
          value={draft.price}
          onChange={(e) => setDraft((d) => d && { ...d, price: e.target.value })}
          className="w-24 py-1 text-sm"
          placeholder="0.00"
        />
      </label>
      {Number(draft.price) > 0 && draft.attached.length > 0 && (
        <span className="text-xs text-fg-dim flex items-center gap-2">
          <span><span className="text-accent">{paidCount}</span> of {draft.attached.length} selected as PPV</span>
          <span aria-hidden>|</span>
          <label className="flex items-center gap-1 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={paidCount === draft.attached.length}
              onChange={(e) =>
                setDraft((d) => d && { ...d, previews: e.target.checked ? [] : d.attached.map((m) => m.id) })
              }
              className="accent-accent"
            />
            All
          </label>
        </span>
      )}
      <label
        title={EXTRA_LABEL}
        className="text-xs text-fg-dim flex items-center gap-1.5 cursor-pointer select-none"
      >
        <input
          type="checkbox"
          checked={draft.lockedText}
          disabled={!(Number(draft.price) > 0)}
          onChange={(e) => setDraft((d) => d && { ...d, lockedText: e.target.checked })}
          className="accent-accent"
        />
        Lock text behind price
      </label>
    </div>
  );

  return (
    <>
      <div id="tpl-draft" className="space-y-3">
        <div>
          <label htmlFor="script-name" className={FIELD_LABEL}>
            Name<span aria-hidden className="text-err ml-0.5">*</span>
          </label>
          <Input
            id="script-name"
            type="text"
            required
            maxLength={SCRIPT_NAME_MAX}
            value={draft.title}
            onChange={(e) => setDraft((d) => d && { ...d, title: e.target.value })}
            placeholder="Enter name"
            className="text-sm"
          />
        </div>
        <div>
          <label htmlFor="script-tags" className={FIELD_LABEL}>Tags</label>
          <ScriptTagsField
            tags={draft.tags}
            options={tagOptions}
            onChange={(tags) => setDraft((d) => d && { ...d, tags })}
          />
        </div>
        <div title={EXTRA_LABEL} className="flex items-end gap-2">
          <div className="flex-1">
            <label htmlFor="script-sequence" className={FIELD_LABEL}>Sequence</label>
            <Input
              id="script-sequence"
              type="text"
              list="script-sequence-options"
              maxLength={SCRIPT_NAME_MAX}
              value={draft.scriptId}
              onChange={(e) => setDraft((d) => d && { ...d, scriptId: e.target.value })}
              placeholder="None"
              className="text-sm"
            />
            <datalist id="script-sequence-options">
              {sequenceOptions.map((o) => <option key={o} value={o} />)}
            </datalist>
          </div>
          <div className="w-20">
            <label htmlFor="script-step" className={FIELD_LABEL}>Step</label>
            <Input
              id="script-step"
              type="text"
              inputMode="numeric"
              value={draft.scriptStep}
              onChange={(e) =>
                setDraft((d) => d && { ...d, scriptStep: e.target.value.replace(/[^\d]/g, "") })
              }
              disabled={!draft.scriptId.trim()}
              placeholder="1"
              className="text-sm"
            />
          </div>
        </div>
        {draft.scriptId.trim() && !/^\d+$/.test(draft.scriptStep.trim()) && (
          <div className="text-xs text-err -mt-2">Enter a step</div>
        )}

        <div className="space-y-1.5">
          <label id="reply-text-label" htmlFor={rich ? undefined : "reply-textarea"}
            onClick={() => richRef.current?.focus()} className={FIELD_LABEL}>
            Text<span aria-hidden className="text-err ml-0.5">*</span>
          </label>
          {rich ? (
            <OfRichTextEditor
              ref={richRef}
              id="reply-textarea"
              aria-labelledby="reply-text-label"
              value={draft.text}
              onChange={(text) => setDraft((d) => d && { ...d, text })}
              required
              maxLength={SCRIPT_TEXT_MAX}
              placeholder="Enter your message..."
            />
          ) : (
            <Textarea
              id="reply-textarea"
              value={isOfHtml(draft.text) ? ofPlainText(draft.text) : draft.text}
              onChange={(e) => setDraft((d) => d && { ...d, text: e.target.value })}
              maxLength={SCRIPT_TEXT_MAX}
              placeholder="Enter your message..."
              className="min-h-24 text-sm font-sans"
            />
          )}
          <SensitiveWordWarning hits={sensitiveHits} />
          <div className="flex items-center gap-1.5 flex-wrap">
            <EmojiQuickRow
              onInsert={(em) => {
                if (richRef.current) return richRef.current.insert(em);
                const ta = document.getElementById("reply-textarea") as HTMLTextAreaElement | null;
                if (ta) {
                  insertAtCursor(ta, draft.text, em, (s) =>
                    setDraft((d) => d && { ...d, text: s }),
                  );
                } else {
                  setDraft((d) => d && { ...d, text: (d.text || "") + em });
                }
              }}
            />
            <EmojiPickerButton
              align="left"
              onInsert={(em) => {
                if (richRef.current) return richRef.current.insert(em);
                const ta = document.getElementById("reply-textarea") as HTMLTextAreaElement | null;
                if (ta) {
                  insertAtCursor(ta, draft.text, em, (s) =>
                    setDraft((d) => d && { ...d, text: s }),
                  );
                } else {
                  setDraft((d) => d && { ...d, text: (d.text || "") + em });
                }
              }}
            />
            <span title={EXTRA_LABEL} className="contents">
              <GifPickerButton
                open={gifPickerOpen}
                onToggle={() => setGifPickerOpen((v) => !v)}
              />
            </span>
          </div>
          {gifPickerOpen && (
            <GifPickerStrip
              accountId={accountId}
              onClose={() => setGifPickerOpen(false)}
              onPick={(g) => {
                setDraft((d) => d && { ...d, gif: g });
                setGifPickerOpen(false);
              }}
            />
          )}
          {draft.gif && (
            <div className="flex items-center gap-2 bg-bg/60 border border-border rounded-md px-2 py-2">
              <span className="text-[10px] uppercase tracking-wide text-fg-dim">gif</span>
              <div className="relative w-14 h-14 rounded-md overflow-hidden border border-border bg-bg-elev-1">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src={draft.gif.thumbUrl || draft.gif.fullUrl}
                  alt={draft.gif.title || "GIF"}
                  className="w-full h-full object-cover"
                />
              </div>
              <button
                type="button"
                onClick={() => setDraft((d) => d && { ...d, gif: null })}
                className="text-[11px] text-fg-dim hover:text-fg ml-auto"
              >
                Remove GIF
              </button>
            </div>
          )}
        </div>

        <div className={FIELD_LABEL}>Media</div>
        {priceRow}
        <div className="flex items-center gap-2 flex-wrap">
          {draft.attached.map((m) => {
            const rawThumb =
              m.files?.thumb?.url ||
              m.files?.squarePreview?.url ||
              m.files?.preview?.url ||
              null;
            const thumb = m._thumb
              || proxyImage(rawThumb, accountId, m.id)
              || (accountId && m.id > 0 && m.type !== "audio" ? mirrorThumbSrc(accountId, m.id) : "");
            const isPpv = Number(draft.price) > 0;
            const isFree = isPpv && draft.previews.includes(m.id);
            return (
              <div
                key={m.id}
                className="relative w-14 h-14 rounded-md overflow-hidden border border-border bg-bg-elev-1 group"
              >
                {thumb ? (
                  <img src={thumb} alt="" loading="lazy" decoding="async" className="w-full h-full object-cover" />
                ) : (
                  <div className="w-full h-full grid place-items-center text-[10px] text-fg-dim">
                    {m.type}
                  </div>
                )}
                {isPpv && (
                  <label className="absolute bottom-0 left-0 right-0 flex items-center justify-center gap-1 bg-black/60 py-0.5 text-[9px] font-bold text-white cursor-pointer">
                    <input
                      type="checkbox"
                      checked={!isFree}
                      onChange={() => togglePreview(m.id)}
                      className="w-2.5 h-2.5 accent-accent"
                    />
                    Paid
                  </label>
                )}
                <button
                  type="button"
                  onClick={() =>
                    setDraft((d) => {
                      if (!d) return d;
                      return {
                        ...d,
                        attached: d.attached.filter((x) => x.id !== m.id),
                        previews: d.previews.filter((x) => x !== m.id),
                      };
                    })
                  }
                  className="absolute top-0.5 right-0.5 w-4 h-4 max-md:w-6 max-md:h-6 rounded-full bg-black/70 text-white grid place-items-center text-[10px] max-md:text-xs opacity-80 hover:opacity-100"
                  aria-label="Remove attachment"
                >
                  ✕
                </button>
              </div>
            );
          })}
          <button
            type="button"
            onClick={() => setPickerOpen(true)}
            disabled={!accountId}
            className="w-14 h-14 rounded-md border border-dashed border-border bg-transparent hover:bg-bg-elev-1 text-fg-dim hover:text-fg grid place-items-center text-xs gap-0.5"
            title="Attach media from vault"
          >
            <Library size={18} aria-hidden />
            <span aria-hidden>+</span>
          </button>
        </div>

        {belowMin && <div className="text-xs text-err -mt-2">Minimum $3 USD</div>}

        <div className="flex items-center gap-1.5 flex-wrap">{tagCreators}</div>

        <div>
          <label htmlFor="script-notes" className={FIELD_LABEL}>Internal notes</label>
          <Input
            id="script-notes"
            type="text"
            maxLength={SCRIPT_NOTES_MAX}
            value={draft.notes}
            onChange={(e) => setDraft((d) => d && { ...d, notes: e.target.value })}
            className="text-sm"
          />
        </div>
        <div className="flex items-center justify-end gap-2 pt-1">
          <IfButton onClick={() => setDraft(null)}>Cancel</IfButton>
          {saveButton}
        </div>

        {saveErr && (
          <div className="text-[11px] px-2.5 py-1.5 rounded-md border bg-err/10 border-err/30 text-err">
            ⚠ Save failed: {saveErr}
          </div>
        )}
      </div>

      <VaultPicker
        open={pickerOpen}
        onClose={() => setPickerOpen(false)}
        accountId={accountId}
        initialSelectedIds={draft.attached.map((m) => m.id)}
        onConfirm={(picked) => {
          // Fresh-claim dicts (negative ids) are ephemeral: drop them; vault ids work for both welcome and saved replies.
          const vaultOnly = picked.filter((m) => m.id > 0);
          const stillAttached = new Set(vaultOnly.map((m) => m.id));
          setDraft((d) =>
            d && {
              ...d,
              attached: vaultOnly,
              previews: d.previews.filter((id) => stillAttached.has(id)),
            },
          );
        }}
      />
    </>
  );
}
