"use client";

import type { ComponentProps } from "react";

import { FreePreviews, PpvRow } from "./PpvRow";
import { PpvTiles } from "./PpvTiles";

export function ComposerPpvSection({
  price, onPrice, lockText, onLockText, scheduleOn, at, onAt, onClear, disabled, lockOffReason,
  attached, previews, paid, onStepPreviews,
  view, uploads, accountId, reorder, byMedia, onRemove, gifs, onRemoveGif,
}: Omit<ComponentProps<typeof PpvRow>, "children"> & ComponentProps<typeof PpvTiles> & {
  previews: number;
  paid: number | null;
  onStepPreviews: (by: 1 | -1) => void;
}) {
  return (
    <PpvRow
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
        view={view}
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
}
