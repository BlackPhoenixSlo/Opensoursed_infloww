import { MP } from "@/lib/messagesPro";
import { priceText, type Priced } from "@/lib/platformCurrency";
import type { AccountPlatform } from "@/lib/platformTable";
import { cn } from "@/lib/utils";

export const PPV_BORDER = "border-[var(--inf-ppv-border,var(--color-border))]";
export const PPV_FILL = "bg-[var(--inf-ppv,var(--color-accent))]";
export const PPV_TEXT = "text-[var(--inf-ppv-text,#ffffff)]";

export function PpvStatusLine({ price, paid, platform, row }: {
  price: number;
  paid: boolean;
  platform: AccountPlatform;
  row?: Priced;
}) {
  return (
    <div className={cn(MP.messageList.paidTag,
                       paid ? "text-ok" : "text-[var(--inf-unpaid,var(--color-fg-dim))]")}>
      <span>{priceText(platform, Math.round(price * 100), row)}</span>{paid ? " · paid" : " · not paid"}
    </div>
  );
}

export function tipLabel(amount: number | null | undefined, platform: AccountPlatform, row?: Priced): string {
  return (amount ?? 0) > 0 ? `💰 Tip ${priceText(platform, Math.round(amount! * 100), row)}` : "💰 Tip";
}

export function ppvPriceLabel(price: number, platform: AccountPlatform, row?: Priced): string {
  return priceText(platform, Math.round(price * 100), row, () => `$${price % 1 === 0 ? price : price.toFixed(2)}`);
}
