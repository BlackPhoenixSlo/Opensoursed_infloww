"use client";

import { useEffect, useRef } from "react";
import { useRouter } from "next/navigation";

import { useFanslyDoc } from "@/lib/fanslyMirrorDoc";
import { useMirrorPick } from "@/lib/mirrorPick";
import { onFrameReady, routeFrameLinks } from "@/lib/mirrorFrame";

export function FanslyMirrorFrame({ src, title }: { src: string; title: string }) {
  const ref = useRef<HTMLIFrameElement>(null);
  const router = useRouter();
  const { shown } = useMirrorPick("fansly");
  const key = `${src}|${shown ?? ""}`;
  useFanslyDoc(ref, src, shown);

  useEffect(() => {
    const frame = ref.current;
    if (!frame) return;
    return onFrameReady(frame, (doc) => routeFrameLinks(doc, "/fansly-manager/", shown, (href) => router.push(href)));
  }, [key, shown, router]);

  return (
    <div className="flex flex-col flex-1 min-h-0">
      <iframe key={key} ref={ref} src={src} title={title} className="block w-full flex-1 min-w-0 min-h-0 border-0 bg-bg" />
    </div>
  );
}
