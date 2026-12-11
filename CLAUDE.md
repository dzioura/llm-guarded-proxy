# CLAUDE.md

How to work in this repo. What the project is and why it is built this way: README.md and docs/.

## Ground rules
- Never read, print or edit `.env` or `.env.example`; the human edits them. Ask for the value of a setting
  instead of looking it up.
- Never print or send `GUARDIAN_API_KEY` or `OPENAI_API_KEY`. Anything that calls Guardian directly runs
  inside the mitmproxy container, which already has the key in its environment:
  `docker compose exec -T mitmproxy python3 - < script.py`. Keep such scripts out of the repo.
- Don't commit or push. Say when a change is ready and suggest a commit message.
- Change files with edit tools, never `sed` or scripts, so every change shows up as a reviewable diff.
- Work in small steps and run the tests after each one. Question a plan that seems wrong instead of
  following it.

## Running it
- Tests (no network, no GPU): `docker compose run --rm tests`. Run them after every code change.
- mitmproxy runs a copy of `mitm/` taken at startup, so code changes take effect only after
  `docker compose up -d --wait --force-recreate mitmproxy`.
- The stack: `docker compose up -d --wait`. `GUARDIAN_MODE=mock` needs no GPU; `vllm` uses `GUARDIAN_URL`,
  and the `guardian` profile starts vLLM locally (NVIDIA GPU, see docs/guardian-setup.md).
- One prompt through the proxy: `docker compose run --rm --no-deps -T client "prompt"`.
  Always pass `--no-deps`: without it, `run` recreates mitmproxy from `.env` and undoes any override you
  started it with.
- Check a decision in `logs/audit.jsonl` (score, verdict, reason). Prompt and reply text is only logged
  when `AUDIT_LOG_CONTENT=true`.
- Full demo: `./demo.sh`. It briefly restarts mitmproxy pointed at a dead Guardian, then restores it.
- After any experiment that overrides settings (`GUARDIAN_MODE=... docker compose up -d mitmproxy`),
  restore the `.env` settings with `docker compose up -d --wait mitmproxy`.

## Code rules
- Fail closed: a Guardian error, timeout, unparseable answer or failed chunk blocks. Don't add a path that
  allows on error; `GUARDIAN_FAIL_OPEN` is the only switch.
- `guard.py`, `categories.py`, `openai_shapes.py` and `audit.py` don't import mitmproxy, so they are tested
  without it. `guard_addon.py` stays a thin adapter.
- The thresholds (0.7, category 0.95) and the 1200-char window were measured on fp8 Granite Guardian 3.1-2b.
  Don't change them, the model or the quantization without measuring again (docs/threshold.md,
  docs/long-text.md).
- Check a claim about Guardian behaviour with a live run before writing it down; record the numbers in
  docs/.
- Comments explain why, not what. No step markers in code.
- Keep README.md an overview, about 120 lines. Details go in docs/.
