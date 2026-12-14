"use client";


import type { Preset, Slider } from "@/lib/training";
import { cn } from "@/lib/utils";
import s from "./training.module.css";

export function Dial({ slider, value, onChange }: { slider: Slider; value: number; onChange: (v: number) => void }) {
  const values = Array.from({ length: slider.max - slider.min + 1 }, (_, i) => slider.min + i);
  const id = `dial-${slider.id}`;
  return (
    <div className={s.segRow}>
      <span className={s.segText}>
        <span className={s.segLabel} id={id}>{slider.label}</span>
        {slider.help && <span className={s.segHelp}>{slider.help}</span>}
      </span>
      <div className={s.segWrap}>
        <div role="radiogroup" aria-labelledby={id} className={s.seg}>
          {values.map((v) => (
            <button key={v} type="button" role="radio" aria-checked={v === value} aria-label={`${slider.label} ${v}`}
              className={cn(s.segBtn, v === value && s.segOn)} onClick={() => onChange(v)}>
              {v}
            </button>
          ))}
        </div>
        <span className={s.segEnds} aria-hidden><span>{slider.low ?? "Low"}</span><span>{slider.high ?? "High"}</span></span>
      </div>
    </div>
  );
}

export function Presets({ presets, value, onPick }: { presets: Preset[]; value: string | null; onPick: (p: Preset) => void }) {
  return (
    <div role="radiogroup" aria-label="Difficulty preset" className={cn(s.seg, s.segPresets)}>
      {presets.map((p) => (
        <button key={p.id} type="button" role="radio" aria-checked={value === p.id}
          className={cn(s.segBtn, value === p.id && s.segOn)} onClick={() => onPick(p)}>{p.label}</button>
      ))}
      <span role="radio" aria-checked={value === null} aria-disabled className={cn(s.segBtn, s.segStatic, value === null && s.segOn)}>
        Custom
      </span>
    </div>
  );
}
