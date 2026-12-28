import type { Metadata } from "next";
import { notFound, redirect } from "next/navigation";

import { LoyalfansMirrorChrome } from "@/components/loyalfans-manager/LoyalfansMirrorChrome";
import { LoyalfansMirrorFrame } from "@/components/loyalfans-manager/LoyalfansMirrorFrame";
import { EmptyState } from "@/components/ui/infloww";
import { loyalfansRouteOf } from "@/lib/loyalfans-mirror-route";

type Props = {
  params: Promise<{ path: string[] }>;
  searchParams: Promise<{ creator?: string | string[] }>;
};

export async function generateMetadata({ params }: Pick<Props, "params">): Promise<Metadata> {
  const route = loyalfansRouteOf((await params).path, null);
  return route && route.kind !== "redirect" ? { title: { absolute: route.title } } : {};
}

export default async function Page({ params, searchParams }: Props) {
  const { path } = await params;
  const { creator } = await searchParams;
  const route = loyalfansRouteOf(path, typeof creator === "string" ? creator : null);
  if (!route) notFound();
  if (route.kind === "redirect") redirect(route.to);
  return (
    <LoyalfansMirrorChrome label={route.label}>
      {route.kind === "notYet"
        ? <div className="flex h-chat items-center justify-center px-6"><EmptyState kind="data" text="This page is not in LoyalFans Manager yet." /></div>
        : <LoyalfansMirrorFrame src={route.src} title={route.title} />}
    </LoyalfansMirrorChrome>
  );
}
