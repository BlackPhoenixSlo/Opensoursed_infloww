"use client";

import { useRef } from "react";

import { useFanslyDoc } from "@/lib/fanslyMirrorDoc";
import { useFrameLinks } from "@/lib/mirrorDoc";
import { useMirrorPick } from "@/lib/mirrorPick";

export function FanslyMirrorFrame({ src, title }: { src: string; title: string }) {
  const ref = useRef<HTMLIFrameElement>(null);
  const { shown } = useMirrorPick("fansly");
  const key = `${src}|${shown ?? ""}`;
  useFanslyDoc(ref, src, shown);
  useFrameLinks(ref, key, "/fansly-manager/", shown);

  return (
    <div className="flex flex-col flex-1 min-h-0">
      <iframe key={key} ref={ref} src={src} title={title} className="block w-full flex-1 min-w-0 min-h-0 border-0 bg-bg" />
    </div>
  );
}
