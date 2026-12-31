# automation-cost

What the automations cost per hour on a throwaway seeded stack: the real relay, a fake OnlyFans, a stub LLM.
Nothing leaves the machine (`net_guard`), nothing in `service/` knows it is being measured.

```
BENCH_ROOT=<tree to measure> SLOP_PY=<venv>/bin/python \
  <venv>/bin/python scripts/automation-cost/bench.py --creators 12 --scale medium --warm 120 --seconds 300 --out a.json
<venv>/bin/python scripts/automation-cost/diff_sends.py a.json b.json
```

`wcfi_tick.py [--fans 250] [--msgs 30] [--ticks 10] [--live]` is the small one: CPU and SQL of one welcome-bot tick that
sends nothing, on one Creator whose chats are all answered. `--live` writes one message per Creator between ticks, each in its own commit, like a busy inbox.
`--creators N --cap M` ticks N such Creators in turn with the chat book capped at M messages (a tree without the book ignores the cap).

`BENCH_ROOT` (both scripts) defaults to this checkout, so one bench can measure `main` and a branch. The run's temp folder is
deleted at the end, also after Ctrl-C (exit 130), SIGTERM (exit 143) or a crash; the relay is stopped first. Exit 1 = the file is
written but the run measured the wrong thing (no automation ran, a Creator's socket was down, a refused config, a failing chat); each reason is a `!!` line. Same `--seed` = same Creators,
fans, DMs, sales and new subscribers at the same second. One run is about warm + seconds + 1 minute.

## Columns

| column | what |
|---|---|
| `cpu_s` | thread CPU seconds per hour, loop and worker threads, charged to whoever scheduled the step |
| `block_ms` | longest single step on the event loop |
| `sql`, `commits`, `write_ms` | statements, write transactions, time from first write to commit |
| `of` | OnlyFans calls (`of_call_counter`) |
| `llm`, `tokens` | rows and tokens in `grok_calls`; Jev calls are printed apart |
| `runs`, `noop` | finished runs, and those whose stats show nothing sent, written or queued |

`auto <kind>` = an automation, claim and bookkeeping included. `timer <name>` = a background loop.
`route:` = a chatter's request, `write:` = a batched write (`of_writer`), mostly inbound events.

## Reading it

- Every rule fires once at boot. A kind with a cadence of 30 min or more therefore reads far too high per hour:
  use cost per run times its real runs per hour.
- Counts repeat within a few percent; CPU moves with the load of the box, so interleave runs and compare medians.
- The bots pick random delays, so two runs of the same code differ too. Compare the send diff with a same-code pair.
- `BENCH_PROFILE=1` adds a main-thread CPU sampler and a list of statements SQLAlchemy recompiled (`window.prof` in the JSON). It costs CPU: use it to find a cause, not to score.
- `window.stmt` keeps the first 180 characters of a statement: searching it for text near the end (`ON CONFLICT`) undercounts.
