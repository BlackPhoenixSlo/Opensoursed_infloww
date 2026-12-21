"use client";


import { IF_BTN, SettingsPanel } from "@/components/settings/SettingsPanel";
import AboutDiagnostics from "@/components/settings/AboutDiagnostics";
import { useHidesDesktopDownload } from "@/hooks/useHidesDesktopDownload";
import { REPO_URL } from "@/lib/repoUrl";
import { version } from "@/package.json";
import { cn } from "@/lib/utils";
import { BRAND_LOGO, BRAND_NAME, DESKTOP_PLATFORMS, DESKTOP_URL } from "@/lib/brand";

const LINK = "text-[length:var(--if-fs)] text-[var(--if-accent)] hover:underline underline-offset-2";

export default function AboutTab() {
  const hidesDownload = useHidesDesktopDownload();
  return (
    <SettingsPanel title="About">
      <div className="pt-10 pb-10">
        <div className="flex w-full flex-col items-center text-center">
          {BRAND_LOGO ? (
            // eslint-disable-next-line @next/next/no-img-element -- a static PNG from public/
            <img src={`${BRAND_LOGO}-512.png`} alt={BRAND_NAME} className="mb-6 size-[88px] rounded-full" />
          ) : (
            <div
              role="img"
              aria-label={BRAND_NAME}
              className="mb-6 grid w-[88px] h-[88px] place-items-center rounded-[16px] bg-[var(--if-list-bg)] px-2 text-[14px] font-semibold leading-tight tracking-tight text-[var(--if-fg)]"
            >
              <span aria-hidden>{BRAND_NAME}</span>
            </div>
          )}
          <p className="mb-8 text-[length:var(--if-fs)] text-[var(--if-fg)]">Version {version}</p>
          {!hidesDownload && (
            <div className="mb-4 flex flex-wrap w-[760px] max-w-full items-center justify-between gap-4 rounded border border-[var(--if-line)] p-4 text-left">
              <div>
                <p className="text-[length:var(--if-fs-lg)] font-medium text-[var(--if-fg)]">Get the desktop app</p>
                <p className="text-[length:var(--if-fs)] text-[var(--if-fg-2)]">{BRAND_NAME} for {DESKTOP_PLATFORMS}</p>
              </div>
              <a href={DESKTOP_URL} className={cn(IF_BTN, "inline-flex shrink-0 items-center")}>
                Download
              </a>
            </div>
          )}
          <a href={`${REPO_URL}/blob/main/LICENSE`} target="_blank" rel="noopener noreferrer" className={LINK}>
            MIT License
          </a>
          <AboutDiagnostics />
        </div>
      </div>
    </SettingsPanel>
  );
}
