import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { PrivacyMirrorChrome } from "@/components/privacy-manager/PrivacyMirrorChrome";
import { PrivacyMirrorFrame } from "@/components/privacy-manager/PrivacyMirrorFrame";
import { privacyRouteOf } from "@/lib/privacy-mirror-route";

type Props = { params: Promise<{ section: string; path?: string[] }> };

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { section, path = [] } = await params;
  const route = privacyRouteOf(section, path);
  return route ? { title: { absolute: route.title } } : {};
}

export default async function Page({ params }: Props) {
  const { section, path = [] } = await params;
  const route = privacyRouteOf(section, path);
  if (!route) notFound();
  return (
    <PrivacyMirrorChrome label={route.label}>
      <PrivacyMirrorFrame src={route.src} title={route.title} />
    </PrivacyMirrorChrome>
  );
}
