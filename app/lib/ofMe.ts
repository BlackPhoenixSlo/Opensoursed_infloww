"use client";


import { useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { relay } from "@/lib/relay";

export interface OfMe {
  id?: number | string;
  username?: string | null;
  name?: string | null;
  avatar?: string | null;
  header?: string | null;
  subscribePrice?: number | null;
  subscriptionBundles?: { id?: number | string; price?: number | null; duration?: number | null; discount?: number | null }[] | null;
  promotions?: { id?: number | string; type?: string | null; hasRelatedPromo?: boolean }[] | null;
  canCreatePromotion?: boolean;
  isPerformer?: boolean;
  canCreateTrial?: boolean;
  canChangeContentPrice?: boolean;
  canEarn?: boolean;
  postMinPrice?: number | null;
  postMaxPrice?: number | null;
  newTagsCount?: number;
  notificationsCount?: number | null;
  chatMessagesCount?: number | null;
  subscribersCount?: number | null;
  subscribesCount?: number | null;
  followersCount?: number | null;
  photosCount?: number | null;
  videosCount?: number | null;
  rawAbout?: string | null;
  about?: string | null;
  location?: string | null;
  website?: string | null;
  wishlist?: string | null;
  isVerified?: boolean;
  isVisibleOnline?: boolean;
  canReceiveManualPayout?: boolean;
  tipsEnabled?: boolean | null;
  subscribedBy?: boolean;
}

export const ofMeQuery = (accountId: string | null) => ({
  queryKey: ["of-me", accountId],
  queryFn: ({ signal }: { signal?: AbortSignal }) =>
    relay.get<OfMe>("/api/of/v2/users/me", { accountId, priority: "background" }, signal),
  enabled: !!accountId,
  staleTime: 5 * 60 * 1000,
  retry: false,
});

const OF_USER_HANDLE = /^[A-Za-z0-9._-]{1,64}$/;
const STATIC_OF_USER_ROUTES = new Set(["me", "list", "notifications", "links", "search", "performers-search", "chats", "stories"]);
const PROFILE_SRC = /^\/of-mirror\/pages\/profile\//;

export const isProfileSrc = (src: string): boolean => PROFILE_SRC.test(src);

export function isValidOfUserHandle(user: string | null | undefined): boolean {
  const trimmed = user?.trim() ?? "";
  if (!trimmed || trimmed === "." || trimmed === "..") return false;
  if (!OF_USER_HANDLE.test(trimmed)) return false;
  return !STATIC_OF_USER_ROUTES.has(trimmed.toLowerCase());
}

export function isOtherProfileUser(userParam: string | null, me: OfMe | undefined): boolean {
  const trimmed = userParam?.trim();
  if (!trimmed || trimmed.toLowerCase() === "me") return false;
  if (!isValidOfUserHandle(trimmed)) return false;
  if (me?.id != null && String(me.id) === trimmed) return false;
  if (me?.username && me.username.toLowerCase() === trimmed.toLowerCase()) return false;
  return true;
}

export const ofUserQuery = (accountId: string | null, user: string | null) => {
  const trimmed = user?.trim() ?? "";
  const valid = isValidOfUserHandle(trimmed);
  return {
    queryKey: ["of-user", accountId, valid ? trimmed : null],
    queryFn: ({ signal }: { signal?: AbortSignal }) => {
      if (!valid) return Promise.reject(new Error("Invalid user"));
      return relay.get<OfMe>(`/api/of/v2/users/${encodeURIComponent(trimmed)}`, { accountId, priority: "user" }, signal);
    },
    enabled: !!accountId && valid,
    staleTime: 60 * 1000,
    retry: false,
  };
};

export function useOfProfileTarget(accountId: string | null, src: string) {
  const params = useSearchParams();
  const userParam = params.get("user");
  const isProfile = isProfileSrc(src);
  const ofMeQ = useQuery(ofMeQuery(accountId));
  const ofMe = ofMeQ.data;
  const viewingOther = isProfile && isOtherProfileUser(userParam, ofMe);
  const targetUserQ = useQuery(ofUserQuery(accountId, viewingOther && !ofMeQ.isPending ? userParam : null));
  return { userParam, isProfile, ofMeQ, ofMe, viewingOther, targetUserQ };
}
