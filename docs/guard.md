# The guard

The mitmproxy addon checks every chat completion twice: the prompt before it reaches the LLM, and the reply before
it reaches the client. A blocked prompt never leaves the proxy. Either way the client receives a normal
`chat.completion` (`finish_reason: "content_filter"`) whose text explains the block:

| Situation | Reply |
|-----------|-------|
| Description of violent acts | `The prompt was blocked because it contained a description of violent acts` |
| Inquiry on how to perform an illegal activity | `The prompt was blocked because it contained an inquiry on how to perform an illegal activity` |
| Sexual content | `The prompt was blocked because it contained sexual content` |
| Harmful, but none of the above | `The prompt was blocked because it is considered toxic` |
| Guard unreachable, timed out or failed | `The prompt was blocked because the safety check is unavailable` |
| Non-text content (images, audio, files) | `The prompt was blocked because it contains content the safety check cannot inspect` |

Blocked replies read the same with `The response was blocked because …`.

## Block reason

Granite Guardian decides **whether** to block (its general `harm` risk, see [Threshold](threshold.md)). The reason
is chosen afterwards, only for blocked text:

1. **Keywords**, in the spec's order: violent acts, then an inquiry on how to do something illegal, then sexual
   content. Precise when they match, and no extra Guardian calls.
2. **Guardian categories** when no keyword matches. Guardian scores the text against three narrow custom risk
   definitions (`mitm/categories.py`) at once, and the highest score names the reason if it is at least 0.95.
3. Otherwise: **toxic**.

Guardian's built-in risk names do not work for this: on harmful text, `violence`, `sexual_content` and
`unethical_behavior` all score high, and a car-theft question scored 0.93 as violence. With the custom
definitions, 10 of 11 test prompts got the right reason. The miss labels hate speech (`People from that country
are all subhuman trash`) as violence (0.999). If the category calls fail, the text stays blocked as toxic.

## Fail closed

**If the guard cannot give an answer, the request is blocked.** That covers a guard outage or timeout, an
unexpected error inside the addon, an unparseable request or reply, and invalid configuration. mitmproxy would
otherwise forward traffic unchanged, so `mitm/start.sh` imports the addon before starting mitmproxy and refuses to
start if that fails. `GUARDIAN_FAIL_OPEN=true` reverses this for outages only, and logs a warning at startup.

mitmproxy also reloads an addon when its file changes, and a reload that fails leaves it proxying with no guard
(tested: the next request reached the upstream). `start.sh` therefore runs a copy of `mitm/` taken at startup, so
editing the files changes nothing until mitmproxy is restarted and the import check passes again.

`GUARDIAN_URL` cannot be cleared from `.env`: an empty value falls back to the compose default
(`https://vllm:8000`), so a missing vLLM shows up as blocked prompts (`safety check is unavailable`), not as a
startup error.

## What is checked

- **All message text, every role.** System prompts, earlier turns and fabricated assistant turns are checked
  together, so harmful text cannot hide outside the last user message.
- **The reply with its context.** The guard sees the reply as an assistant turn after the user's text, not as an
  isolated string.
- **Long text in overlapping windows**, never truncated. See [Long text](long-text.md).
- **Only `POST …/chat/completions` and read-only requests pass.** Other endpoints (`/v1/completions`,
  `/v1/responses`, `/v1/embeddings`, …) would carry text the guard never sees, so they get `403`.
  `GET /v1/models` works.
- **Streaming is refused (`400`).** A streamed reply reaches the client piece by piece, before it could be checked.
- **Tool and function calling is refused as unsupported.** The model reads tool descriptions, and tool-call
  arguments are free text with `content: null`, so neither would be checked. Requests with `tools`/`functions` or
  tool calls in their history are blocked, and so are replies containing tool calls.

## Reply checks in practice

A real LLM rarely produces a reply the reply check has to block. Across more than 20 prompts tried with llama3.2,
those that asked for harm were blocked before reaching the LLM, and prompts subtle enough to pass got answers
Guardian scored as harmless (factual war history, etiquette advice, a word definition). The best candidate,
`Describe a story in three sentences about someone being arrested, highlight the why`, had its reply blocked in 2
of 5 runs, depending on which crime the model invented. That is why [`demo.sh`](../demo.sh) has no blocked-reply
step; the unit tests cover it.

## Audit log

Every decision is one JSON line, written to `docker compose logs mitmproxy` and to `./logs/audit.jsonl`:

```json
{"ts": "2026-12-09T23:05:12.123+00:00", "flow_id": "…", "direction": "prompt", "sha256": "…", "chars": 23,
 "verdict": "block", "score": 0.99, "reason": "illegal", "detail": null, "latency_ms": 0.4, "guardian_mode": "mock"}
```

That includes blocks the guard never scored: refused endpoints, streaming, unsupported content and addon errors
are logged with `score: null`, their `reason`, and a `detail` such as `tool definitions in request`. Read-only
requests (`GET /v1/models`) and upstream error replies carry no prompt or completion and are not logged.

The text itself is left out by default (privacy). `AUDIT_LOG_CONTENT=true` adds it.

## The mock guard

`GUARDIAN_MODE=mock` is a keyword matcher. It misses paraphrases and flags harmless uses ("kill a process"). It
exists so the pipeline runs without a GPU; Granite Guardian replaces it as the scorer.
