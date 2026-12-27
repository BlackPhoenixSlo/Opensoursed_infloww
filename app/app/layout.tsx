import type { Metadata, Viewport } from "next";
import { cookies, headers } from "next/headers";
import localFont from "next/font/local";

import { ErrorBoundary } from "@/components/ErrorBoundary";
import Providers from "@/components/providers";
import InlineBoot from "@/components/InlineBoot";
import AuthGate from "@/components/auth/AuthGate";
import AppShell from "@/components/shell/AppShell";
import { IdlePreloader } from "@/components/shell/IdlePreloader";
import { ImpersonationBanner } from "@/components/ImpersonationBanner";
import { ShadowBanner } from "@/components/ShadowBanner";
import { NotificationToaster } from "@/components/NotificationToaster";
import { IfConfirmHost } from "@/components/ui/ifConfirm";
import { IdleOverlay } from "@/components/IdleOverlay";
import { ViewLeaseHeartbeat } from "@/components/ViewLeaseHeartbeat";
import { ApiKeyToaster } from "@/components/ApiKeyToaster";
import { MoneyRail } from "@/components/MoneyRail";
import { AssistantHost } from "@/components/assistant/AssistantHost";
import { DeepLinkTarget } from "@/components/DeepLinkTarget";
import { PageCreatorProvider } from "@/contexts/PageCreatorContext";
import { VaultDownloadHost } from "@/components/vault/VaultDownloadHost";

import { BRAND_ICONS, BRAND_NAME } from "@/lib/brand";
import { CHUNK_ERROR_BOOT_SCRIPT } from "@/lib/chunkReloadScript";
import { BOOT_PATH_HEADER } from "@/lib/inlineBoot";
import { inlinePaths, startInline } from "@/lib/inlineBoot.server";

import "./globals.css";

const ui = localFont({
  src: [
    { path: "./fonts/SuisseIntl-Regular-WebS.woff2", weight: "400", style: "normal" },
    { path: "./fonts/SuisseIntl-Medium-WebS.woff2", weight: "500", style: "normal" },
    { path: "./fonts/SuisseIntl-Bold-WebS.woff2", weight: "700", style: "normal" },
  ],
  display: "swap",
  variable: "--font-ui",
});
const videoSans = localFont({ src: "./fonts/schibsted-grotesk.woff2", weight: "400 900", display: "swap", preload: false, variable: "--font-video-sans" });
const videoSerif = localFont({ src: "./fonts/young-serif.woff2", weight: "400", display: "swap", preload: false, variable: "--font-video-serif" });

export const metadata: Metadata = {
  title: {
    default: BRAND_NAME,
    template: `%s · ${BRAND_NAME}`,
  },
  description: "OnlyFans agency dashboard — unified inbox + automations.",
  applicationName: BRAND_NAME,
  icons: BRAND_ICONS,
};

// Zoom locked on purpose: the dense desktop-mirror layout breaks at fractional zoom; OS-level text size still applies.
export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  maximumScale: 1,
  minimumScale: 1,
  userScalable: false,
  viewportFit: "cover",
  themeColor: "#000000",
};

const THEME_BOOT_SCRIPT = `
try {
  var t = localStorage.getItem('chatterly:theme');
  if (t === 'light') document.documentElement.setAttribute('data-theme', 'light');
} catch (_e) {}
`;

const SHELL_BOOT_SCRIPT = `
try {
  var s = window.fasttShell;
  if (s && s.isDesktop === true && s.platform === 'darwin') document.documentElement.setAttribute('data-shell', 'mac');
} catch (_e) {}
`;

// --vvh must exist before first paint, else the composer flashes below the iOS keyboard.
const VVH_BOOT_SCRIPT = `
(function(){
  var vv = window.visualViewport;
  if (!vv) return;
  function update(){
    var st = document.documentElement.style;
    st.setProperty('--vvh', vv.height + 'px');
    st.setProperty('--vvt', vv.offsetTop + 'px');
  }
  update();
  vv.addEventListener('resize', update);
  vv.addEventListener('scroll', update);
})();
`;

// passive:false is required: gesture* events are passive on iOS 14+, which silently no-ops preventDefault().
const PINCH_BLOCK_BOOT_SCRIPT = `
(function(){
  function block(e){ e.preventDefault(); }
  document.addEventListener('gesturestart',  block, { passive: false });
  document.addEventListener('gesturechange', block, { passive: false });
  document.addEventListener('gestureend',    block, { passive: false });
})();
`;


export const dynamic = "force-dynamic";

const SESSION_COOKIES = ["chatterly_session", "chatterly_chatter_session", ...(process.env.OI_CELL_MAP ? ["oi_actor"] : [])];

export default async function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  const jar = await cookies();
  const signedIn = SESSION_COOKIES.some((n) => jar.has(n));
  const h = await headers();
  const inline = signedIn
    ? startInline(
      inlinePaths(h.get(BOOT_PATH_HEADER), (n) => jar.get(n)?.value),
      h.get("cookie"),
      process.env.RELAY_URL || "http://127.0.0.1:8787",
    )
    : null;
  return (
    <html lang="en" className={`${ui.variable} ${videoSans.variable} ${videoSerif.variable}`} suppressHydrationWarning>
      <body className="min-h-dvh bg-bg text-fg antialiased" suppressHydrationWarning>
        {process.env.OI_CELL_MAP ? <meta name="oi-cells" content="1" /> : null}
        {process.env.OI_CELL_MAP && process.env.OI_ACCOUNT_PATHS ? <meta name="oi-account-paths" content={process.env.OI_ACCOUNT_PATHS} /> : null}
        {/* Boot scripts sit in <body>: App Router's <head> can drop inline scripts in dev. */}
        <script dangerouslySetInnerHTML={{ __html: THEME_BOOT_SCRIPT }} />
        <script dangerouslySetInnerHTML={{ __html: SHELL_BOOT_SCRIPT }} />
        <script dangerouslySetInnerHTML={{ __html: VVH_BOOT_SCRIPT }} />
        <script dangerouslySetInnerHTML={{ __html: PINCH_BLOCK_BOOT_SCRIPT }} />
        <script dangerouslySetInnerHTML={{ __html: CHUNK_ERROR_BOOT_SCRIPT }} />
        <InlineBoot data={inline} />
        {process.env.OI_SHADOW_COPY_AT ? <ShadowBanner copiedAt={process.env.OI_SHADOW_COPY_AT} /> : null}
        <Providers>
          <AuthGate signedIn={signedIn}>
            <PageCreatorProvider>
              <AssistantHost>
                <VaultDownloadHost>
                  <ErrorBoundary scope="impersonation-banner" fallback={null}><ImpersonationBanner /></ErrorBoundary>
                  <AppShell>{children}</AppShell>
                  <ErrorBoundary scope="idle-preloader" fallback={null}><IdlePreloader /></ErrorBoundary>
                  <ErrorBoundary scope="notification-toaster" fallback={null}><NotificationToaster /></ErrorBoundary>
                  <IfConfirmHost />
                  <ErrorBoundary scope="idle-overlay" fallback={null}><IdleOverlay /></ErrorBoundary>
                  <ViewLeaseHeartbeat />
                  <ErrorBoundary scope="api-key-toaster" fallback={null}><ApiKeyToaster /></ErrorBoundary>
                  <ErrorBoundary scope="money-rail" fallback={null}><MoneyRail /></ErrorBoundary>
                  <DeepLinkTarget />
                </VaultDownloadHost>
              </AssistantHost>
            </PageCreatorProvider>
          </AuthGate>
        </Providers>
      </body>
    </html>
  );
}
