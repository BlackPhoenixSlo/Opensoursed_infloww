"use client";

import { EditorSave } from "@/components/ui/ifModal";

export function ConfigEditorSave<D extends { enabled: boolean }, B extends { enabled?: boolean }>({
  draft, build, write, setEnabled, pending, error, refusal,
}: {
  draft: D;
  build: (d: D, opts?: { publish?: boolean }) => B | null;
  write: (body: B) => Promise<unknown>;
  setEnabled: (on: boolean) => void;
  pending: boolean;
  error: Error | null;
  refusal: string | null;
}) {
  const run = (body: B | null, on: boolean) => (body
    ? write(body).then(() => { setEnabled(on); return true; }, () => false)
    : Promise.resolve(false));
  const payload = build(draft);
  return (
    <EditorSave save={() => run(payload, draft.enabled)} canSave={!!payload && !(draft.enabled && refusal)} pending={pending}
      error={error ? error.message || "Save failed" : null} on={draft.enabled}
      publish={() => run(build(draft, { publish: true }), true)} canPublish={!refusal && !!build(draft, { publish: true })} refusal={refusal}
      turnOff={() => run({ enabled: false } as B, false)} />
  );
}
