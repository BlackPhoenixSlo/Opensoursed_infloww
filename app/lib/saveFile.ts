import { isAndroidShell, shellSave } from "@/lib/androidShell";
import { pushNotice } from "@/lib/notices";

export async function saveBlob(fileName: string, blob: Blob): Promise<void> {
  if (isAndroidShell()) return shellSave(fileName, blob);
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = fileName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

let failures = 0;

export function noticeOnFailure(save: Promise<unknown>): void {
  save.catch((e: unknown) => {
    pushNotice({ id: `download-failed:${++failures}`, label: "Download", text: e instanceof Error ? e.message : String(e) });
  });
}

export function downloadBlob(fileName: string, blob: Blob): void {
  noticeOnFailure(saveBlob(fileName, blob));
}
