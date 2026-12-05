"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";

import { onFrameReady, routeFrameLinks } from "@/lib/mirrorFrame";
import { ofMeQuery } from "@/lib/ofMe";
import { usePrivacyDoc } from "@/lib/privacyMirrorDoc";
import { useMirrorPick } from "@/lib/mirrorPick";
import { PRIVACY_MANAGER } from "@/lib/privacy-mirror-route";

export function PrivacyMirrorFrame({ src, title }: { src: string; title: string }) {
  const ref = useRef<HTMLIFrameElement>(null);
  const router = useRouter();
  const creator = useSearchParams()?.get("creator") || null;
  const { shown } = useMirrorPick("privacy");
  const key = `${src}|${creator ?? ""}|${shown ?? ""}`;
  usePrivacyDoc(ref, key, shown);
  const meLoading = useQuery(ofMeQuery(shown)).isLoading;
  const [loaded, setLoaded] = useState<string | null>(null);

  useEffect(() => {
    const frame = ref.current;
    if (!frame) return;
    const stop = onFrameReady(frame, (doc) => {
      const unroute = routeFrameLinks(doc, `${PRIVACY_MANAGER}/`, creator, (href) => router.push(href));
      if (doc.readyState === "complete" && doc.URL !== "about:blank") setLoaded(key);
      return unroute;
    });
    return () => {
      stop();
      setLoaded(null);
    };
  }, [key, creator, router]);

  return (
    <div className="flex flex-col h-chat" data-testid={loaded === key && !meLoading ? "privacy-mirror-ready" : undefined}>
      <iframe key={key} ref={ref} src={src} title={title} className="block w-full flex-1 min-w-0 min-h-0 border-0 bg-bg" />
    </div>
  );
}
