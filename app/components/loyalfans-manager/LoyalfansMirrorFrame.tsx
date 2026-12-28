"use client";

import { useRef } from "react";
import { useSearchParams } from "next/navigation";

import { LOYALFANS_MANAGER } from "@/lib/loyalfans-mirror-nav";
import { useLoyalfansDoc } from "@/lib/loyalfansMirrorDoc";
import { useFrameLinks } from "@/lib/mirrorDoc";
import { useMirrorPick } from "@/lib/mirrorPick";

export function LoyalfansMirrorFrame({ src, title }: { src: string; title: string }) {
  const ref = useRef<HTMLIFrameElement>(null);
  const creator = useSearchParams()?.get("creator") || null;
  const { shown } = useMirrorPick("loyalfans");
  const key = `${src}|${creator ?? ""}|${shown ?? ""}`;
  useLoyalfansDoc(ref, key, shown);
  useFrameLinks(ref, key, `${LOYALFANS_MANAGER}/`, creator);

  return (
    <div className="flex flex-col flex-1 min-h-0">
      <iframe key={key} ref={ref} src={src} title={title} className="block w-full flex-1 min-w-0 min-h-0 border-0 bg-bg" />
    </div>
  );
}
