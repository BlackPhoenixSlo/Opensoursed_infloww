import { picRatingRows, type PicRatingView } from "@/lib/picRating";
import { cn } from "@/lib/utils";

export function PicRatingGrid({ rating, cellClass, testId = "pic-rating" }: {
  rating: PicRatingView | null | undefined; cellClass?: string; testId?: string;
}) {
  const rows = picRatingRows(rating);
  if (!rows.length) return null;
  return (
    <div data-testid={testId} className="grid grid-cols-2 gap-x-3 gap-y-1">
      {rows.map(([k, v]) => (
        <div key={k} className={cn(cellClass, k === "Description" && "col-span-2")}>
          <span className="text-fg-dim">{k}: </span><span className="text-fg">{v}</span>
        </div>
      ))}
    </div>
  );
}
