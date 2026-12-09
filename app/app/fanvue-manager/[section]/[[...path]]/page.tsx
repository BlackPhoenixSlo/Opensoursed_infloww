import type { Metadata } from "next";
import { notFound, redirect } from "next/navigation";

import { FanvueManagerPage } from "@/components/fanvue-manager/FanvueManagerPage";
import { fanvueRouteOf } from "@/lib/fanvueManagerRoute";

type Props = {
  params: Promise<{ section: string; path?: string[] }>;
  searchParams: Promise<{ creator?: string | string[] }>;
};

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { section, path = [] } = await params;
  const route = fanvueRouteOf(section, path, null);
  return route?.kind === "page" ? { title: `Fanvue Manager: ${route.title}` } : {};
}

export default async function Page({ params, searchParams }: Props) {
  const { section, path = [] } = await params;
  const { creator } = await searchParams;
  const route = fanvueRouteOf(section, path, typeof creator === "string" ? creator : null);
  if (!route) notFound();
  if (route.kind === "redirect") redirect(route.to);
  return <FanvueManagerPage pageKey={route.key} title={route.title} />;
}
