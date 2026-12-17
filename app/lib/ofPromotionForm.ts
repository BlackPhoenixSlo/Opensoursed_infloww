export type Audience = "new" | "expired" | "both";
export type PromoKind = "trial" | "discount";
export interface PromotionForm {
  audience: Audience;
  kind: PromoKind;
  limit: number;
  expiration: number;
  duration: number;
  percent: number;
  message: string;
}
export interface PromotionBody {
  discount: number;
  subscribe_counts: number;
  subscribe_days: number;
  finish_days: number;
  message: string;
  type: ("all" | "expired")[];
}

export const PROMOTION_DEFAULTS: PromotionForm = { audience: "new", kind: "trial", limit: 10, expiration: 7, duration: 7, percent: 5, message: "" };

export function promotionBody(f: PromotionForm): PromotionBody {
  const trial = f.kind === "trial";
  return {
    discount: trial ? 100 : f.percent,
    subscribe_counts: f.limit,
    subscribe_days: trial ? f.duration : f.expiration,
    finish_days: f.expiration,
    message: f.message,
    type: [...(f.audience !== "expired" ? (["all"] as const) : []), ...(f.audience !== "new" ? (["expired"] as const) : [])],
  };
}
