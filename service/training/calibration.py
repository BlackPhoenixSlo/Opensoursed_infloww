from __future__ import annotations

PPV_BUY_RATE = 0.43
GHOST_AFTER_UNBOUGHT = 0.43
FAN_WORDS_MEDIAN = 5
FAN_WORDS_P90 = 16
NO_END_PUNCT = 0.83
ALL_LOWERCASE = 0.13
EMOJI = 0.14
MULTI_MESSAGE_TURN = 0.37
REPLY_MINUTES_DECILES = (0.3, 0.5, 0.8, 1.1, 1.6, 2.4, 3.7, 6.8, 17.0)
BUY_MINUTES_MEDIAN = 3.7
HAGGLE_MSG = 0.0047
FREEBIE_MSG = 0.0058
SCAM_MSG = 0.0015
PAID_CLAIM_MSG = 0.0009
CUSTOM_MSG = 0.0022

SECONDS_PER_REAL_MINUTE = 4.0
MIN_DELAY_S = 2.0
MAX_DELAY_S = 25.0
TYPING_S_PER_CHAR = 0.12
RETURN_DELAY_S = 60.0


def reply_delay_s(u: float, text_len: int) -> float:
    d = REPLY_MINUTES_DECILES
    pos = min(max(u, 0.0), 0.999) * (len(d) + 1) - 1
    if pos < 0:
        minutes = d[0] * (pos + 1)
    elif pos >= len(d) - 1:
        minutes = d[-1]
    else:
        i = int(pos)
        minutes = d[i] + (d[i + 1] - d[i]) * (pos - i)
    s = minutes * SECONDS_PER_REAL_MINUTE + text_len * TYPING_S_PER_CHAR
    return round(min(MAX_DELAY_S, max(MIN_DELAY_S, s)), 1)
