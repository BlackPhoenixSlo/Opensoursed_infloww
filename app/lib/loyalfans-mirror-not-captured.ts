const REASONS: Readonly<Record<string, readonly string[]>> = {
  "we could not prove that reading the list leaves the creator's unread badge alone": [
    "notifications", "notifications/state-empty", "notifications/state-filter",
  ],
  "LoyalFans draws nothing at this address": ["hashtags", "store/my-video"],
  "LoyalFans shows this loading view for a moment only": [
    "analytics/state-loading", "home/state-loading", "messages/state-loading", "messages/thread/state-loading",
  ],
  "it lists or acts on real fans, so we never open it on a live account": [
    "fans/state-add-to-list", "fans/state-discount", "fans/state-row-menu", "home/state-friend-requests-menu", "home/state-mass-message-exclude",
    "home/state-post-comments", "home/state-post-reactions", "home/state-post-tippers", "mass-message-statistics/state-details",
  ],
  "it sits one click from a change that cannot be undone": [
    "mass-message-statistics/state-bump", "mass-message-statistics/state-unsend", "messages/thread/state-media-cover-edit",
    "settings/account/security/2fa/state-setup-email", "settings/account/security/2fa/state-setup-totp",
  ],
  "the account we copied has no fan lists of its own": [
    "fans/list", "fans/list/state-clear", "fans/list/state-delete", "fans/list/state-empty", "fans/list/state-rename", "fans/state-list-menu",
  ],
  "the account we copied has no labels": ["manage-labels/detail", "manage-labels/state-more"],
  "the account we copied has no Media Cloud folders": ["home/state-media-cloud-empty", "home/state-media-cloud-folder"],
  "the account we copied has nothing scheduled": ["schedule/state-delete-confirm", "schedule/state-empty-day", "schedule/state-event-preview"],
  "the account we copied has no discount campaigns": [
    "subscription-discounts/state-preview", "subscription-discounts/state-redeemers", "subscription-discounts/state-stop-confirm",
  ],
  "the account we copied never shows this empty view": [
    "analytics/state-empty", "mass-message-statistics/state-empty", "public-profile/state-empty",
  ],
  "LoyalFans has no such button on this page": [
    "analytics/state-export", "fans/state-sort", "home/state-media-cloud-viewer", "public-profile/state-subscribe-plans", "video-store/state-add",
  ],
  "opening a story tells LoyalFans it was viewed": ["home/state-story-viewer", "home/state-story-viewers"],
  "it opens your computer's own file picker or microphone prompt": ["home/state-story-create", "messages/thread/state-record-audio"],
  "the photo viewer stays empty when we copy it": ["home/state-media-viewer", "messages/thread/state-media-viewer"],
  "it needs typing or a click on a chat row, which the copying tool never does": ["messages/state-row-menu", "messages/state-search"],
  "LoyalFans draws it only on a phone": ["analytics/state-sort-widgets", "messages/thread/state-phone"],
};

export const NOT_CAPTURED: ReadonlyMap<string, string> = new Map(
  Object.entries(REASONS).flatMap(([why, ids]) => ids.map((id) => [id, why] as const)),
);
