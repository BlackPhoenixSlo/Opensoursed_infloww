export const dynamic = "force-dynamic";

export function GET() {
  return Response.json(
    { id: process.env.NEXT_PUBLIC_BUILD_ID ?? "", staleReload: process.env.STALE_TAB_RELOAD !== "0" },
    { headers: { "Cache-Control": "no-store" } },
  );
}
