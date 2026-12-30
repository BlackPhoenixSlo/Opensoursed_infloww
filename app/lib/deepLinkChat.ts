import type { FanId } from "@/lib/fanId";
import { fanSources, pickFanName } from "@/lib/fanName";
import type { FanRecord, OFChatItem, OFUserMini } from "@/lib/relay";

export interface DeepLinkTarget {
  accountId: string;
  fanId: FanId;
}

export function deepLinkChat(
  link: DeepLinkTarget,
  profile: OFUserMini | null | undefined,
  fan?: Pick<FanRecord, "of_display_name" | "of_username" | "custom_nickname" | "avatar_url">,
  fallbackName?: string,
): OFChatItem {
  return {
    withUser: {
      id: link.fanId,
      name: profile?.name ?? pickFanName(fanSources(undefined, undefined, fan)) ?? fallbackName,
      username: profile?.username ?? fan?.of_username ?? undefined,
      avatar: profile?.avatar ?? fan?.avatar_url ?? null,
      customNickname: profile?.customNickname ?? null,
    },
    __accountId: link.accountId,
    hasUnread: false,
  };
}
