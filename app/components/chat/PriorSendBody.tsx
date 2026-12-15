import { priorSendLabel, priorSendMeta, type PriorSend } from "./priorSend";

export function PriorSendBody({ prior }: { prior: PriorSend }) {
  const meta = priorSendMeta(prior);
  return (
    <>
      <p className="line-clamp-3 whitespace-pre-line break-words">
        <strong>{priorSendLabel(prior)}</strong> <em>&quot;{prior.text}&quot;</em>
      </p>
      {meta && <p className="mt-1 text-[12px] text-muted">{meta}</p>}
      <p className="mt-2">Send again?</p>
    </>
  );
}
