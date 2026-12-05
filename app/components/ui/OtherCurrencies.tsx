import { OTHER_CURRENCIES, otherSubtotals, type Subtotal } from "@/lib/format";
import { cn } from "@/lib/utils";

export function OtherCurrencies({ subs, own, inline, className }: {
  subs: Subtotal[] | null | undefined; own?: string | null; inline?: boolean; className?: string;
}) {
  const text = otherSubtotals(subs, own);
  if (!text) return null;
  if (inline) return <> · <span data-subtotals title={OTHER_CURRENCIES} className={cn("tabular-nums", className)}>{text}</span></>;
  return (
    <div data-subtotals title={OTHER_CURRENCIES} className={cn("text-[12px] leading-[17px] text-fg-dim tabular-nums", className)}>
      {text}
    </div>
  );
}
