from __future__ import annotations

_SEND = "LoyalFans sends besides a plain text DM are not wired; each needs its own read-back (RECIPES Send)"
_CHAT_WRITE = "LoyalFans chat writes besides a plain text are not wired"
_READ_STATE = "LoyalFans read state shows on the fan's side; the Relay never changes it (RECIPES Reads)"
_GALLERY = "LoyalFans gallery read marks the chat read (RECIPES Reads)"
_MONEY = "LoyalFans sales are read only from the receipts list; this call is not wired"
_LISTS = "LoyalFans fan lists proven, not wired (RECIPES 5)"
_BLOCK = "LoyalFans blocking is ruled out: the owner keeps it closed (RECIPES 6)"
_FOLLOW = "LoyalFans follow and unfollow are writes the fan can see, proven from a fan account only (RECIPES 2)"
_FAN_SEARCH = "LoyalFans follower search proven, not wired (RECIPES 7)"
_TEXT = "LoyalFans inbox search does not look at message text (RECIPES 7)"
_VAULT = "LoyalFans media library not captured"
_UNCAPTURED = "LoyalFans has no capture for this yet"

REFUSED: dict[str, str] = {
    **dict.fromkeys((
        "send_mass_message", "post_message", "prepare_message", "schedule_message", "schedule_mass_message"), _SEND),
    **dict.fromkeys((
        "cancel_scheduled_mass_message", "unsend_mass_message", "unsend_message", "edit_queued_message",
        "queued_message", "scheduled_messages", "upload_media", "upload_claim", "materialize_via_message",
        "materialize_to_vault", "gif_search", "gif_trending", "like_message", "unlike_message", "pin_message",
        "unpin_message", "unpin_all_messages", "hide_message", "bookmark_message", "delete_chat", "hide_chat",
        "unhide_chat", "mute_chat", "unmute_chat", "set_fan_custom_name", "set_fan_note", "get_pinned_messages",
        "message_templates"), _CHAT_WRITE),
    **dict.fromkeys((
        "mark_chat_read", "mark_all_chats_read", "mark_chat_unread"), _READ_STATE),
    "chat_media": _GALLERY,
    **dict.fromkeys((
        "transactions", "earning_stats", "earnings_chart", "chargebacks", "chargebacks_chart", "chargebacks_ratio",
        "mass_message_buyers", "payout_balances", "payout_check_receive", "payout_invoice", "payout_requests",
        "payouts_chart", "request_payout", "update_withdrawal_period", "referral_payouts", "referrals",
        "referrals_balance", "referrals_chart", "resubscribe_user", "set_subscription_discount", "create_promo",
        "delete_promo", "finish_promo", "promotions", "promotions_chart", "promotions_stats", "create_bundle",
        "delete_bundle", "edit_bundle", "subscription_bundles", "update_subscription", "offer_claims",
        "create_trial_link", "delete_trial_link", "trial_links", "trial_links_sorted", "trials_chart",
        "trials_shared_with_me", "trials_stats", "share_trial_stats"), _MONEY),
    **dict.fromkeys((
        "add_user_to_list", "add_users_to_lists", "remove_user_from_list", "get_lists", "get_list", "list_users_in",
        "clear_list", "list_posts_in", "set_list_pinned_to_chat", "add_link_claimers_to_list", "create_list",
        "rename_list", "delete_list", "chat_folders"), _LISTS),
    **dict.fromkeys((
        "block_user", "unblock_user", "restrict_user", "unrestrict_user"), _BLOCK),
    **dict.fromkeys((
        "unfollow_user", "following", "follow_user"), _FOLLOW),
    **dict.fromkeys((
        "search_users", "performers_search"), _FAN_SEARCH),
    "search_chat": _TEXT,
    **dict.fromkeys((
        "vault_lists", "vault_media", "vault_media_by_id", "vault_media_lookup_hash", "vault_media_processing",
        "add_media_to_vault_list", "remove_media_from_vault_list", "create_vault_list", "delete_vault_list",
        "rename_vault_list", "sort_vault_lists", "set_vault_lists_custom_order", "hide_vault_media"), _VAULT),
    **dict.fromkeys((
        "add_social_button", "add_users_link", "archive_post", "block_stream_viewer", "bookmarks_all",
        "campaign_claimers", "campaigns_chart", "campaigns_stats", "cancel_scheduled", "close_all_sessions",
        "comment_on_post", "countries", "create_guest", "create_label", "create_post", "create_story",
        "create_tracking_link", "delete_post", "delete_social_button", "delete_story", "delete_tracking_link",
        "delete_users_link", "edit_post", "engagement_messages", "fans_activity", "get_post", "highlight",
        "iter_online_subscribers", "labels", "like_post", "list_posts", "list_users", "mass_message_history",
        "messages_chart", "my_profile_stats", "my_settings", "my_start_date", "my_stats_overview",
        "my_stats_top_posts", "my_stories_archive", "notification_settings", "notifications", "notifications_count",
        "notifications_read", "patch_notification_settings", "patch_security_settings", "patch_story_settings",
        "pin_post", "post_comments", "post_stats", "post_story", "post_story_from_url", "post_users", "posts_chart",
        "posts_top", "publish_schedule", "put_security_settings", "qr_views", "recent_expired_subscribers",
        "release_form_mentions", "release_forms", "reset_stream_key", "save_queued_post", "schedule_stream",
        "schedules", "schedules_later_chat", "schedules_later_post", "search_posts", "sessions",
        "set_reply_on_subscribe", "settings_story", "share_campaign_stats", "social_buttons",
        "social_media_providers", "sort_labels", "stats_top", "stories_chart", "stories_feed", "stories_top",
        "story_viewers", "streaks", "streaks_top", "stream_blocked_users", "stream_viewers", "streams_chart",
        "streams_feed", "streams_top", "subscribers", "subscribers_chart", "subscribers_latest", "subscribers_top",
        "subscription_counts_all", "tagged_friend_users", "today_activity", "toggle_release_form", "tracking_links",
        "tracking_links_shared_with_me", "tracking_links_sorted", "unblock_stream_viewer", "unlike_post",
        "unpin_post", "unshare_campaign_stats", "update_profile", "user_highlights", "user_photos", "user_posts",
        "user_stories", "user_streams", "user_videos", "users_links"), _UNCAPTURED),
}
