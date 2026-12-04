"use client";


import { useState } from "react";

import { BRAND_NAME } from "@/lib/brand";
import { inNativeShell, nativePlatform } from "@/lib/nativeShell";
import { hasShellNotify, osNotify } from "@/lib/osNotify";
import { pushWanted } from "@/lib/pushPrefs";
import type { NotifSettings } from "@/lib/notifSettings";
import {
  iosTab,
  OPTED_OUT,
  pushFailed,
  pushPermission,
  pushSupported,
  showLocalNotification,
  subscribePush,
  testPush,
  unsubscribePush,
  usePushState,
  why,
  type PushState,
} from "@/lib/webPush";

export const PUSH_HINT = "Tap Test to enable lock-screen alerts";
export const DENIED_MSG = "✗ Notifications are blocked for this site: no OS alerts at all. " +
  `Allow them in the browser's site settings (iPhone / iPad: Settings > Notifications > ${BRAND_NAME}).`;
export const IOS_TAB_MSG = "✗ On iPhone / iPad, alerts need the app: Share > Add to Home Screen, " +
  "open it from there, then tap Test.";
export const NATIVE_DENIED_MSG = "✗ Notifications are blocked for this app. " +
  `Allow them in iOS Settings > Notifications > ${BRAND_NAME}.`;
export const ANDROID_DENIED_MSG = "✗ Notifications are blocked for this app. " +
  `Allow them in Android Settings > Apps > ${BRAND_NAME} > Notifications.`;
export const NATIVE_WANT_MSG = "✗ Switch on OS notifications and at least one alert type, then tap Test.";
const nativeOffMessage = (reason: string | null) => `✗ Push is not available in this app${reason ? `: ${reason}` : ""}.`;
const TEST_BODY = "If you see this in your OS tray, it works.";
const TEST_TAG = "chatterly-test";

export function pushHintShown(settings: NotifSettings, push: PushState): boolean {
  return pushWanted(settings) && pushSupported() && push.id === null &&
    (push.failed !== null || pushPermission() === "default");
}

export function pushFailMessage(reason: string, perm: NotificationPermission | null): string {
  if (perm === "denied") {
    if (!inNativeShell()) return DENIED_MSG;
    return nativePlatform() === "android" ? ANDROID_DENIED_MSG : NATIVE_DENIED_MSG;
  }
  return `✗ push unavailable: ${reason}, alerts only while open`;
}

async function browserTest(): Promise<string> {
  if (typeof Notification === "undefined") return "✗ This browser has no Notification API.";
  let perm = Notification.permission;
  if (perm === "default") {
    try {
      perm = await Notification.requestPermission();
    } catch {
      return "✗ requestPermission threw";
    }
  }
  if (perm === "denied") return DENIED_MSG;
  if (perm !== "granted") return `✗ Permission ${perm}. Open the browser's site settings → allow Notifications.`;
  try {
    new Notification(`${BRAND_NAME} test`, { body: TEST_BODY, tag: TEST_TAG });
    return "✓ Fired — check your OS tray.";
  } catch (err) {
    return "✗ new Notification threw: " + (err as Error).message;
  }
}

export function OsPingSettings({ settings, update }: {
  settings: NotifSettings;
  update: (patch: Partial<NotifSettings>) => void;
}) {
  const [test, setTest] = useState<{ msg: string; sendable?: boolean } | null>(null);
  const push = usePushState();

  const toggle = (on: boolean) => {
    update({ osPing: on });
    if (!on) {
      void unsubscribePush();
      return;
    }
    const next = { ...settings, osPing: true };
    if (pushSupported() && pushWanted(next)) {
      void subscribePush(next).catch(() => {});
    } else if (!hasShellNotify() && typeof Notification !== "undefined" && Notification.permission === "default") {
      void Notification.requestPermission().catch(() => {});
    }
  };

  const runTest = async () => {
    if (hasShellNotify()) {
      setTest({ msg: "Sending to the desktop app…" });
      const ok = await osNotify({ id: `chatterly-test:${Date.now()}`, title: `${BRAND_NAME} test`, body: TEST_BODY });
      setTest({ msg: ok
        ? "✓ Handed to the OS — check your notifications."
        : `✗ The desktop app could not show it. Check the OS notification settings for ${BRAND_NAME}.` });
      return;
    }
    if (iosTab()) {
      setTest({ msg: IOS_TAB_MSG });
      return;
    }
    const native = inNativeShell();
    if (!native && (!pushSupported() || !pushWanted(settings))) {
      setTest({ msg: await browserTest() });
      return;
    }
    setTest({ msg: "Turning push on…" });
    try {
      // first: inside the tap, so it can ask the permission
      await subscribePush(settings, { retryNative: native });
      await showLocalNotification(`${BRAND_NAME} test`, { body: TEST_BODY, tag: TEST_TAG });
      setTest({
        msg: nativePlatform() === "android"
          ? "✓ Push registered. Send a test push to verify delivery."
          : "✓ Push on: lock screen alerts active",
        sendable: true,
      });
    } catch (e) {
      const perm = pushPermission();
      if (native && !pushSupported()) {
        setTest({ msg: nativeOffMessage(pushFailed()) });
      } else if (native && why(e) === OPTED_OUT) {
        setTest({ msg: NATIVE_WANT_MSG });
      } else {
        if (!native && perm === "granted") await browserTest();
        setTest({ msg: pushFailMessage(why(e), perm) });
      }
    }
  };

  const sendLater = async () => {
    setTest({ msg: "Push in 8 s: lock your phone now." });
    try {
      const r = await testPush(8);
      if (r.status === null) setTest({ msg: `✗ push not sent: ${r.reason}` });
      else if (r.status >= 300) setTest({ msg: `✗ the push service said ${r.status}${r.reason ? `: ${r.reason}` : ""}` });
    } catch (e) {
      setTest({ msg: `✗ test push failed: ${why(e)}` });
    }
  };

  return (
    <>
      <div className="mt-2 flex items-center justify-between gap-2">
        <label className="flex items-center gap-1.5 text-[11px] text-fg-dim cursor-pointer">
          <input
            type="checkbox"
            checked={settings.osPing}
            onChange={(e) => toggle(e.target.checked)}
            disabled={!settings.enabled}
          />
          OS notification when tab is unfocused
        </label>
        <button
          type="button"
          onMouseDown={(e) => { e.stopPropagation(); }}
          onClick={(e) => {
            e.preventDefault();
            e.stopPropagation();
            void runTest();
          }}
          className="px-2 py-0.5 text-[11px] rounded border border-border text-fg-dim hover:text-fg hover:bg-bg-elev-1"
          title="Verify OS notifications are working"
        >
          Test
        </button>
      </div>
      {(test || pushHintShown(settings, push)) && (
        <div className="mt-1.5 text-[10px] text-fg-dim leading-snug">
          {test?.msg ?? PUSH_HINT}
          {test?.sendable && push.id && (
            <>
              {" "}
              <button
                type="button"
                onMouseDown={(e) => { e.stopPropagation(); }}
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  void sendLater();
                }}
                className="underline underline-offset-2 hover:text-fg"
              >
                Send push in 8 s, lock your phone
              </button>
            </>
          )}
        </div>
      )}
    </>
  );
}
