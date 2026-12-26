from __future__ import annotations

import asyncio  # noqa: F401  (test_pacing patches _common.asyncio.sleep — the global module)

# Patch the name the caller reads, including re-exports used by _language.
from ._knobs import (  # noqa: F401
    bool_knob, coerce_ids, test_mode,
)
from ._send_failure import (  # noqa: F401
    is_media_rejected_error, is_unreachable_fan_error,
    quarantine_if_undeliverable, schedule_recheck_rejected_media,
    send_dropping_bad_media, send_dropping_bad_media_sync, skip_unreachable_fan,
)
from ._skiplist import (  # noqa: F401
    HARD_SKIP_REASONS, MANUAL_RESTRICT_REASON, MUTED_CREATOR_REASON,
    OF_RESTRICTED_REASON, automation_restrict_status, classify_source,
    load_hard_skip_ids, load_of_restricted_ids,
    mark_muted_creator_skip, set_of_restricted_skip, should_skip_muted_creator,
    warm_of_restricted_ids,
    source_self_heal_set,
)
from ._model_pick import (  # noqa: F401
    DEFAULT_MODEL, JSON_OBJECT_PURPOSES, MODEL_PURPOSES, PURPOSE_DEFAULT_MODELS,
    purpose_default, resolve_model, resolve_model_and_fallback,
)
from ._prompt_rules import (  # noqa: F401
    BIO_CONSISTENCY_GUARDRAIL, LIVE_PROOF_GUARDRAIL, NO_NARRATION_RULE,
    ONPLATFORM_GUARDRAIL, PAINFUL_TEXTING, STYLE_HUMANIZER,
    STYLE_MAX_BUBBLES,
)
from ._textutil import (  # noqa: F401
    has_emoji, is_substantive_msg, nonempty,
    strip_emojis, strip_inverted_punct,
)
from ._style_flags import (  # noqa: F401
    CONSISTENCY_AUTOMATIONS, STYLE_AUTOMATIONS,
    CAT_STICKERS_KEY, CAT_STICKER_GAP_MIN_KEY, CAT_STICKER_SKIP_PCT_KEY,
    CAT_STICKER_SOLO_PCT_KEY, FACTGROUND_KEY, PAINFUL_TEXTING_KEY,
    STYLE_CONSISTENCY_KEYS,
    _STYLE_FORCE_OFF_ENV, _load_style_json, _parse_style_config, _resolve_style_flag,
    _style_default, _style_force_off, consistency_flag_key, load_cat_stickers_flag,
    load_consistency_flags, load_factground_flag, load_nonnative_flags,
    load_painful_texting_flag, load_spacing_flags, load_strip_emojis, load_style_flags,
    load_fan_address, load_typo_flags, load_voice_blocks, nonnative_flag_key, spacing_flag_key,
    typo_flag_key,
)
from ._nonnative import (  # noqa: F401
    NONNATIVE_MISSPELLINGS, NONNATIVE_OUTPUTS, NONNATIVE_PHRASES,
    apply_nonnative_spacing, apply_nonnative_style,
)
from ._typos import (  # noqa: F401
    _TYPO_FIX_MIN_EXCHANGES, _TYPO_FIX_STATE_KEY, _humanize_typos_impl, _slip_is_ugly,
    _typo_correction_allowed, apply_typo_throttle, humanize_typos,
)
from ._typing_hold import (  # noqa: F401
    _DEFAULT_TYPING_WPM, hold_with_typing,
    load_typing_wpm,
)
from ._fan_notes import (  # noqa: F401
    build_facts_note, build_rich_note,
    rich_note_cap, substitute_placeholders,
)
from ._inbound import (  # noqa: F401
    inbound_is_words,
)
from ._outbound_guard import (  # noqa: F401
    _OFF_DEFLECTIONS, apply_word_restriction,
    guard_offplatform, scan_offplatform,
)
from ._intent import (  # noqa: F401
    content_payer_fans,
)

from .names import (  # noqa: F401  (re-export)
    is_greetable_name,
    name_token, resolve_fan_name,
)
