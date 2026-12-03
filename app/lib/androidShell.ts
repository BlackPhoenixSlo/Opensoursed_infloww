"use client";

import { nativePlatform } from "@/lib/nativeShell";
import { pushNotice } from "@/lib/notices";

const shellPlugin = () => (typeof window === "undefined" ? undefined : window.Capacitor?.Plugins?.AndroidShell);

export function isAndroidShell(): boolean {
  return nativePlatform() === "android";
}

export async function nativePushReady(): Promise<boolean> {
  if (!isAndroidShell()) return true;
  try {
    return (await shellPlugin()?.info?.())?.pushReady === true;
  } catch {
    return false;
  }
}

const CHUNK = 0x8000;

function base64(bytes: Uint8Array): string {
  let bin = "";
  for (let i = 0; i < bytes.length; i += CHUNK) bin += String.fromCharCode(...bytes.subarray(i, i + CHUNK));
  return btoa(bin);
}

let saves = 0;

export async function shellSave(name: string, blob: Blob): Promise<void> {
  const safe = name.replace(/[\\/\u0000-\u001f]/g, "_");
  let folder: string | undefined;
  try {
    const plugin = shellPlugin();
    if (!plugin?.saveFile) throw new Error("AndroidShell plugin missing");
    const data = base64(new Uint8Array(await blob.arrayBuffer()));
    const res = await plugin.saveFile({ name: safe, mime: blob.type.split(";")[0].trim() || "application/octet-stream", data });
    folder = res?.folder || undefined;
  } catch { }
  if (!folder) throw new Error(`Couldn't save ${safe}`);
  pushNotice({ id: `download:${++saves}`, label: "Download", text: `Saved to ${folder}` });
}
