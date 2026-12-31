"use client";

import { memo, useEffect, useLayoutEffect, useRef, useState } from "react";

import type { OfRichTextEditor, OfRichTextEditorHandle } from "@/components/ui/OfRichTextEditor";
import { useChatDraft } from "@/lib/chatDrafts";
import type { FanId } from "@/lib/fanId";
import { MP } from "@/lib/messagesPro";
import { editorPlain, OF_TEXT_MAX } from "@/lib/ofRichText";
import { matchSensitiveWords, type CompiledWord } from "@/lib/sensitiveWords";
import { cn } from "@/lib/utils";

import { richFromEditor, type ComposerDraft } from "./composerDraft";
import { sameTextSignal, textSignal, type ComposerTextSignal } from "./composerSignal";
import { activeSlashQuery, initialSlash, slashReducer, type SlashAction } from "./composerSlash";
import { insertAtCursor } from "./EmojiPickerButton";
import { SensitiveWordWarning } from "./SensitiveWordWarning";

const SENSITIVE_SCAN_MS = 150;
const NO_HITS: readonly string[] = [];

export interface DraftChannel {
  get(): string;
  subscribe(fn: (text: string) => void): () => void;
  emit(text: string): void;
}

export function createDraftChannel(initial: string): DraftChannel {
  let current = initial;
  const listeners = new Set<(text: string) => void>();
  return {
    get: () => current,
    subscribe(fn) {
      listeners.add(fn);
      return () => { listeners.delete(fn); };
    },
    emit(text) {
      if (text === current) return;
      current = text;
      for (const fn of listeners) fn(text);
    },
  };
}

export interface SlashController {
  get(): string | null;
  dismiss(sticky: boolean): void;
  reset(): void;
  subscribe(fn: () => void): () => void;
  attach(): () => void;
}

export function createSlashController(channel: DraftChannel): SlashController {
  let state = initialSlash(channel.get());
  const listeners = new Set<() => void>();
  const apply = (action: SlashAction) => {
    const before = activeSlashQuery(state);
    state = slashReducer(state, action);
    if (activeSlashQuery(state) === before) return;
    for (const fn of listeners) fn();
  };
  const sync = (text: string) => apply({ type: "text", text });
  return {
    get: () => activeSlashQuery(state),
    dismiss: (sticky) => apply({ type: "dismiss", sticky }),
    reset: () => apply({ type: "reset" }),
    subscribe(fn) {
      listeners.add(fn);
      return () => { listeners.delete(fn); };
    },
    attach() {
      sync(channel.get());
      return channel.subscribe(sync);
    },
  };
}

function pushSignal(
  last: React.MutableRefObject<ComposerTextSignal>,
  sig: ComposerTextSignal,
  onSignal: (next: ComposerTextSignal) => void,
) {
  if (sameTextSignal(last.current, sig)) return;
  last.current = sig;
  onSignal(sig);
}

export interface ComposerInputHandle {
  setText(next: string): void;
  insert(snippet: string, spaceJoin?: boolean): void;
  focus(): void;
}

export interface ComposerInputProps {
  accountId: string | null;
  fanId: FanId;
  channel: DraftChannel;
  handleRef: React.MutableRefObject<ComposerInputHandle | null>;
  outSendDraft: string | null;
  richPlain: string | null;
  richHtml: string | null;
  richOn: boolean;
  richToolbar: boolean;
  richEditorMod: { OfRichTextEditor: typeof OfRichTextEditor } | null | undefined;
  disabled?: boolean;
  readOnly?: boolean;
  placeholder?: string;
  onSignal: (next: ComposerTextSignal) => void;
  onTextEmpty: () => void;
  onRichChange: (rich: ComposerDraft["rich"]) => void;
  onKeyDown: (e: React.KeyboardEvent<HTMLElement>) => void;
  onPaste: (e: React.ClipboardEvent<HTMLElement>) => void;
}

export const ComposerInput = memo(function ComposerInput({
  accountId, fanId, channel, handleRef, outSendDraft, richPlain, richHtml, richOn, richToolbar, richEditorMod,
  disabled, readOnly, placeholder, onSignal, onTextEmpty, onRichChange, onKeyDown, onPaste,
}: ComposerInputProps) {
  const [text, setDraftText] = useChatDraft(accountId, fanId);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const editorRef = useRef<OfRichTextEditorHandle | null>(null);
  const textRef = useRef(text);
  textRef.current = text;
  const appliedRef = useRef(text);
  const outSendDraftRef = useRef(outSendDraft);
  outSendDraftRef.current = outSendDraft;
  const richPlainRef = useRef(richPlain);
  richPlainRef.current = richPlain;
  const lastSignalRef = useRef<ComposerTextSignal>(textSignal(text, outSendDraft, richPlain));

  const applyText = (next: string, notifyEmpty = true, nextRichPlain = richPlainRef.current) => {
    const prevTrimmed = textRef.current.trim();
    textRef.current = next;
    appliedRef.current = next;
    channel.emit(next);
    setDraftText(next);
    pushSignal(lastSignalRef, textSignal(next, outSendDraftRef.current, nextRichPlain), onSignal);
    if (notifyEmpty && next.trim() === "" && prevTrimmed !== "") onTextEmpty();
  };

  useEffect(() => {
    if (text === appliedRef.current) return;
    appliedRef.current = text;
    channel.emit(text);
    pushSignal(lastSignalRef, textSignal(text, outSendDraftRef.current, richPlainRef.current), onSignal);
  }, [text, channel, onSignal]);

  useLayoutEffect(() => {
    pushSignal(lastSignalRef, textSignal(textRef.current, outSendDraft, richPlain), onSignal);
  }, [outSendDraft, richPlain, onSignal]);

  const applyRef = useRef(applyText);
  applyRef.current = applyText;
  const focus = () => {
    if (editorRef.current) editorRef.current.focus();
    else textareaRef.current?.focus({ preventScroll: true });
  };
  useLayoutEffect(() => {
    handleRef.current = {
      setText: (next) => applyRef.current(next, false),
      insert: (snippet, spaceJoin = false) => {
        if (editorRef.current) {
          editorRef.current.insert(snippet);
          return;
        }
        const cur = textRef.current;
        const ta = textareaRef.current;
        if (ta) insertAtCursor(ta, cur, snippet, (next) => applyRef.current(next, true));
        else applyRef.current(spaceJoin && cur ? `${cur} ${snippet}` : cur + snippet, true);
      },
      focus,
    };
    return () => { handleRef.current = null; };
  }, [handleRef]);

  useLayoutEffect(() => {
    const ta = textareaRef.current;
    if (!ta || globalThis.CSS?.supports?.("field-sizing", "content")) return;
    const frame = requestAnimationFrame(() => {
      ta.style.height = "auto";
      if (ta.scrollHeight) ta.style.height = `${ta.scrollHeight}px`;
    });
    return () => cancelAnimationFrame(frame);
  }, [text]);

  function handleRichEditorChange(value: string) {
    const next = richFromEditor(value, editorPlain);
    applyText(next.text, true, next.rich?.plain ?? null);
    onRichChange(next.rich);
  }

  return (
    <div className="flex min-w-0">
      {richOn && richEditorMod ? (
        <richEditorMod.OfRichTextEditor
          ref={editorRef}
          value={richHtml ?? text}
          onChange={handleRichEditorChange}
          toolbar={richToolbar}
          disabled={disabled}
          readOnly={readOnly}
          onKeyDown={onKeyDown}
          onPaste={onPaste}
          maxLength={OF_TEXT_MAX}
          placeholder={placeholder ?? 'Press "/" + keyword to quickly search scripts'}
          aria-label="Message"
          className="w-full min-w-0 rounded-none border-0 bg-transparent"
          inputClassName={cn(MP.composer.input, MP.ours.Composer.input, MP.ours.Composer.richInput)}
        />
      ) : richOn && richHtml ? (
        <div
          role="textbox"
          aria-label="Message"
          aria-busy="true"
          className={cn(MP.composer.input, MP.ours.Composer.input, MP.ours.Composer.richInput, "w-full min-w-0 opacity-70")}
        >
          {text}
        </div>
      ) : (
        <textarea
          ref={textareaRef}
          value={text}
          onChange={(e) => applyText(e.target.value, true)}
          onKeyDown={onKeyDown}
          onPaste={onPaste}
          rows={1}
          disabled={disabled}
          readOnly={readOnly}
          placeholder={placeholder ?? 'Press "/" + keyword to quickly search scripts'}
          className={cn(
            MP.composer.input,
            MP.ours.Composer.input,
            "w-full bg-transparent placeholder:text-muted placeholder:truncate focus:outline-none resize-none overflow-y-auto [field-sizing:content] [will-change:transform]",
          )}
        />
      )}
    </div>
  );
});

function sameStrings(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((v, i) => v === b[i]);
}

function scanHits(text: string, translated: string | null, words: readonly CompiledWord[]): readonly string[] {
  return text && words.length > 0 ? matchSensitiveWords(`${text}\n${translated ?? ""}`, words) : NO_HITS;
}

export const ComposerSensitiveWarning = memo(function ComposerSensitiveWarning({
  channel, compiledWords, translatedChannel,
}: {
  channel: DraftChannel;
  compiledWords: readonly CompiledWord[];
  translatedChannel: DraftChannel;
}) {
  const [hits, setHits] = useState<readonly string[]>(NO_HITS);
  const wordsRef = useRef(compiledWords);
  wordsRef.current = compiledWords;
  const translatedRef = useRef<string | null>(translatedChannel.get() || null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    const scanNow = () => {
      timerRef.current = null;
      const next = scanHits(channel.get(), translatedRef.current, wordsRef.current);
      setHits((prev) => (sameStrings(prev, next) ? prev : next));
    };
    const arm = (t: string) => {
      if (timerRef.current) {
        clearTimeout(timerRef.current);
        timerRef.current = null;
      }
      if (!t) {
        setHits((prev) => (prev.length === 0 ? prev : NO_HITS));
        return;
      }
      timerRef.current = setTimeout(scanNow, SENSITIVE_SCAN_MS);
    };
    const unsub = channel.subscribe(arm);
    translatedRef.current = translatedChannel.get() || null;
    const unsubTranslated = translatedChannel.subscribe((nextTr) => {
      translatedRef.current = nextTr || null;
      if (channel.get() && wordsRef.current.length > 0 && timerRef.current) return;
      const next = scanHits(channel.get(), translatedRef.current, wordsRef.current);
      setHits((prev) => (sameStrings(prev, next) ? prev : next));
    });
    return () => {
      unsub();
      unsubTranslated();
      if (timerRef.current) {
        clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    };
  }, [channel, translatedChannel]);

  useEffect(() => {
    const t = channel.get();
    if (t && compiledWords.length > 0 && timerRef.current) return;
    const next = scanHits(t, translatedRef.current, compiledWords);
    setHits((prev) => (sameStrings(prev, next) ? prev : next));
  }, [channel, compiledWords, translatedChannel]);

  return <SensitiveWordWarning hits={hits} />;
});
