# Gemini Neon speed prompts

Doc: https://claude.ai/artifact/2QSLEWaPURVtcgFS2kiexW

## Setup

Run every prompt below in T3 Code on **Antigravity → Gemini 4 Neon**, thought level **high** or **xhigh**, signed in as the Google account on the Ultra plan.

| Item | Value |
| --- | --- |
| Plan | Google AI Ultra (Neon + Carbon; Pro also has Neon) |
| T3 provider | Settings → Providers → Antigravity → Google account |
| Model for speed work | Gemini 4 Neon (plain, not Orchestrator) |
| Orchestrator (Neon) | Neon plans, Gemini 4 Hydrogen codes; cheaper bulk jobs only |
| Project rules | `AGENTS.md` (link to `CLAUDE.md`) |
| Global rules | `~/.gemini/GEMINI.md` |

Where a prompt says **founder**, heavy runs (full suites, builds, app stacks, browsers) go there at `nice -n 10`, never on the Mac.

## How to run

Neon works best on one long, clean task with a hard number to hit. From Theo's video ([I think I'm addicted to Neon](https://youtu.be/fpjDwg-1ATA)).

- **Measure first.** Repeatable benchmark before any change; every win needs a before/after number.
- **Hard target.** 50% fewer bytes, 5x faster. It keeps going until it hits the number.
- **Clean thread.** Off-topic messages make it stop early. Side questions in a forked thread.
- **Review from outside.** Review in a separate thread, paste findings back in.
- **Tag its PRs.** A word like `NBR` in titles makes them easy to find and close.
- **Small PRs.** One fix per PR; split anything huge before merge.
- **Its code as proof.** Messy but fast → hand the branch to Claude for the same wins, cleaner (prompt 5).

## Prompts from the video

Described in the video, not shown verbatim; rewritten for our app.

### 1. Cut bytes sent to the browser

Theo's run: 16 PRs, 69% fewer wire bytes, 3 hours.

```text
Measure real bytes over the wire first (relay→app HTTP + WS, desktop + phone sessions, compressed and uncompressed). Spawn workers to map every network path, build a scoreboard sorted by bytes. Target: 50% fewer total wire bytes. Kill payload the UI hides or never reads, duplicate streams, oversized JSON. One small vertical PR per fix, title+body tagged "NBR". Before opening each PR, a verifier re-measures and runs related tests; no PR without a measured before/after. Don't stop until 50% or you've proven the rest is irreducible.
```

### 2. Make chats open faster

Theo's run: Fable 20–30%, Neon 86% after 12 hours.

```text
First build a repeatable benchmark for opening a chat (/messages-pro/{acct}/{fan}) and loading the inbox, desktop + phone, on a seeded local stack. Then find everything taking >20 ms and fight it lower. Target: 5x faster. Be bold: try radical changes, measure each one, keep only what wins. Don't stop until you hit the target or prove a hard floor. Heavy runs on founder only, nice 10.
```

### 3. Delete useless tests

Theo's run removed 424k lines.

```text
Audit the test suites for tests that don't protect behaviour (restate implementation, duplicate others, test mocks). Use swarms. Delete them in themed PRs; full suite on founder must stay green and coverage of real paths must not drop. Use git history and the current diff to see what's already done.
```

### 4. Split one huge PR

```text
Break this PR into small, independently mergeable PRs in dependency order; each green on its own.
```

### 5. Use Neon's code as proof (run in Claude)

```text
Neon's branch X proves this speedup is possible. Reimplement the same wins cleaner and more reliably; match or beat its measured numbers.
```

## Extra prompts

Not from the video; same measure-then-target pattern. Prompt 9 likely matters most: most AE slowness is OnlyFans calls through proxies, not our code.

### 6. Page code size

```text
Measure Next bundle size per route; cut 50% of JS shipped to messages-pro and inbox (code-split, drop dead deps). Before/after per PR.
```

### 7. Slow DB queries

```text
Log every SQLite query >5 ms during a seeded inbox session; fix with indexes or batching until none exceed 5 ms.
```

### 8. Relay startup

```text
Measure relay cold start and the first inbox API call after deploy; target 3x faster.
```

### 9. OnlyFans calls on chat open

```text
Map every OnlyFans call made on chat open; remove, cache or parallelize the ones not needed for the first screen.
```

### 10. CI and test speed

```text
Full suite wall time on founder: target 50% faster without dropping tests that catch real bugs.
```

### 11. Automation load

```text
Measure what the automations cost per hour on a seeded local stack (10+ Creators, busy fans, OnlyFans mock, LLM stubbed; never prod, real OnlyFans or paid APIs). Per automation and per timer: CPU seconds, event-loop lag, DB queries and write time, OnlyFans calls, LLM calls and tokens, and wake-ups that end doing nothing. Build a scoreboard sorted by cost. Target: half the CPU and half the OnlyFans calls the automations use per hour, and chat open and send no slower while they run. Cut no-op wake-ups, polling that could react to events, repeated reads of the same data, OnlyFans calls two automations both make, and LLM calls whose output gets thrown away. Must not change what gets sent: same messages to the same fans in the same time windows (diff the send log before/after on the same seed). No double-sends. Background OnlyFans reads stay peek reads (never mark a chat read). Never throttle fan writes. Heavy runs off the laptop. One small PR per fix, tagged "NAL", each with measured before/after and related tests green. Don't stop until you hit the target or prove the rest is needed.
```
