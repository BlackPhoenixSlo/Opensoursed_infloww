"use client";

import { memo, type ComponentProps } from "react";

import { usePricePlatform } from "@/hooks/usePricePlatform";
import { signedText } from "@/lib/platformCurrency";
import { FreePreviews, PpvRow } from "./PpvRow";
import { PpvTiles } from "./PpvTiles";

export const ComposerPpvSection = memo(function ComposerPpvSection({
  price, onPrice, lockText, onLockText, scheduleOn, at, onAt, onClear, disabled, lockOffReason,
  attached, previews, paid, onStepPreviews,
  view, uploads, accountId, reorder, byMedia, onRemove, gifs, onRemoveGif,
}: Omit<ComponentProps<typeof PpvRow>, "children" | "platform"> & ComponentProps<typeof PpvTiles> & {
  previews: number;
  paid: number | null;
  onStepPreviews: (by: 1 | -1) => void;
}) {
  const platform = usePricePlatform(accountId);
  return (
    <PpvRow
      platform={platform}
      price={price}
      onPrice={onPrice}
      lockText={lockText}
      onLockText={onLockText}
      scheduleOn={scheduleOn}
      at={at}
      onAt={onAt}
      onClear={onClear}
      disabled={disabled}
      lockOffReason={lockOffReason}
    >
      {attached.length > 0 && (
        <FreePreviews
          count={previews}
          total={attached.length}
          enabled={paid != null}
          onStep={onStepPreviews}
        />
      )}
      <PpvTiles
        attached={attached}
        view={{ ...view, priceLabel: signedText(platform, view.priceLabel) }}
        uploads={uploads}
        accountId={accountId}
        disabled={disabled}
        reorder={reorder}
        byMedia={byMedia}
        onRemove={onRemove}
        gifs={gifs}
        onRemoveGif={onRemoveGif}
      />
    </PpvRow>
  );
});
