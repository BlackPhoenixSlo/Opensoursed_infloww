"use client";

import { useReducer, useRef, type FormEvent, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";

import { EmojiPickerButton } from "@/components/chat/EmojiBar";
import {
  canSubmit, outcomeOf, planSubmit, QUICK_REPLY_EMPTY, quickReplyReducer, type SendEnded,
} from "@/components/quickReply";
import { useChatMessages } from "@/hooks/useChatMessages";
import { useSendMessage } from "@/hooks/useSendMessage";
import type { FanId } from "@/lib/fanId";
import { ofMeQuery } from "@/lib/ofMe";
import { sendStash } from "@/lib/sendStash";
import { ReplyBar } from "./NotificationReplyBar";

export { EmojiPickerButton };

export function QuickReplyField({ accountId, fanId, name, initialText = "", autoFocus, trailing }: {
  accountId: string;
  fanId: FanId;
  name: string;
  initialText?: string;
  autoFocus?: boolean;
  trailing?: ReactNode;
}) {
  const [state, dispatch] = useReducer(quickReplyReducer, initialText, (text) => ({ ...QUICK_REPLY_EMPTY, text }));
  const inputRef = useRef<HTMLInputElement | null>(null);
  const handle = useChatMessages({ accountId, fanId });
  const meQ = useQuery(ofMeQuery(accountId));
  const sender = useSendMessage({
    accountId, fanId, hookHandle: handle,
    fromUserId: meQ.data?.id,
    fromUserName: meQ.data?.name ?? meQ.data?.username ?? "you",
  });

  const id = state.failed?.tempId;
  const readFailedBubble = () => id == null ? undefined : handle.data?.find((m) => m._tempId === id);
  const uncertain = Boolean(state.failed?.uncertain || readFailedBubble()?._failedUncertain);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const entry = id == null ? undefined : sendStash.get(id);
    const bubble = readFailedBubble();
    const uncertainNow = Boolean(uncertain || bubble?._failedUncertain || entry?.uncertain);
    if (!canSubmit(state, uncertainNow)) return;
    // A failed send keeps its bubble; resending retries or replaces it: one bubble, one send per message.
    const plan = planSubmit(state, {
      stashed: entry !== undefined,
      delivered: id != null && sendStash.delivered(id),
      pending: !!bubble?._pending,
      uncertain: uncertainNow,
    });
    if (plan.kind === "done" || plan.kind === "busy") return dispatch({ type: plan.kind });
    dispatch({ type: "submit" });
    let ended: SendEnded;
    let tempId: number | undefined = plan.kind === "retry" ? plan.tempId : undefined;
    try {
      if (plan.kind === "retry") {
        ended = await sender.retry(plan.tempId);
      } else {
        if (plan.kind === "replace") sender.cancelOptimistic(plan.tempId);
        const result = await sender.send(plan.payload);
        tempId = result?.tempId;
        ended = result ? await result.settled : undefined;
      }
    } catch (error) {
      ended = { error };
    }
    dispatch({ type: "settled", outcome: outcomeOf(ended), tempId });
  };

  const { text, sending, outcome } = state;
  const insert = (emoji: string) => {
    const el = inputRef.current;
    const start = el?.selectionStart ?? text.length;
    const end = el?.selectionEnd ?? start;
    dispatch({ type: "type", text: text.slice(0, start) + emoji + text.slice(end) });
    const caret = start + emoji.length;
    setTimeout(() => { el?.focus(); el?.setSelectionRange(caret, caret); }, 0);
  };
  return (
    <ReplyBar
      name={name}
      value={text}
      onChange={(t) => dispatch({ type: "type", text: t })}
      onSubmit={submit}
      canSend={canSubmit(state, uncertain)}
      disabled={sending}
      inputRef={inputRef}
      autoFocus={autoFocus}
      emoji={<EmojiPickerButton messagesPro align="left" onInsert={insert} disabled={sending} triggerClassName="w-7 h-7" />}
      trailing={trailing}
      status={<>
        {outcome?.ok && <div role="status" className="text-xs text-ok">Sent</div>}
        {outcome && !outcome.ok && <div role="alert" className="text-xs text-err">{outcome.reason}</div>}
      </>}
    />
  );
}
