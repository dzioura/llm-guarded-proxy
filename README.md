# llm-guarded-proxy

A TLS reverse proxy in front of the OpenAI API that monitors every prompt and
response and blocks harmful ones using IBM Granite Guardian (served by vLLM).

## Target architecture

```
client (python) ──TLS──▶ nginx ──TLS──▶ mitmproxy + guard addon ──TLS──▶ OpenAI API
                                              │
                                              └──TLS──▶ vLLM (Granite Guardian)
```

- **nginx** terminates TLS for clients using a certificate from a locally generated CA (fully verified by the client).
- **mitmproxy** (reverse mode) runs an addon that scores prompts and responses with Granite Guardian and, if harmful,
  replies with `The prompt was blocked because it contained …`.
- Everything runs from a single `compose.yaml`.

## Status

The project is built incrementally; each step below is a commit.

| Step | What | Status |
|------|------|--------|
| 0 | Client skeleton (echo, no network) | ✅ |
| 1 | Configurable LLM call (OpenAI / Ollama) | ✅ |
| 2a | Certs + nginx + mitmproxy passthrough | ✅ |
| 2b | Blocking with mock guard | ✅ |
| 2c | Real Granite Guardian via vLLM | ✅ |
| 2d | Hybrid categories (Guardian fallback) + long-text chunking | ✅ |
| 2e | Demo + final docs | ⏳ demo done; clean run on a GPU machine with OpenAI pending |

## Prerequisites

- Docker with Compose v2
- An OpenAI API key, **or** [Ollama](https://ollama.com) running on the host for local development
- For the real guard: an NVIDIA GPU with at least 6 GB of VRAM, driver 580 or newer (the vLLM image is built on
  CUDA 13), and the NVIDIA Container Toolkit (Docker Desktop on Windows includes GPU support). Without a GPU, the
  mock guard runs the whole pipeline, or point the proxy at a vLLM on another machine (see
  [Granite Guardian](#granite-guardian-vllm)).

## Configuration

Copy the template and fill in one of its two blocks:

```sh
cp .env.example .env
```

| Variable | Required | Description |
|----------|----------|-------------|
| `UPSTREAM_URL` | no | Where the proxy forwards requests. Empty or unset means `https://api.openai.com`. For Ollama on the host: `http://host.docker.internal:11434`. |
| `OPENAI_API_KEY` | yes | OpenAI key. For Ollama any non-empty value (e.g. `ollama`). |
| `OPENAI_MODEL` | yes | Model name, e.g. `gpt-5-mini` (OpenAI) or `llama3.2:3b` (Ollama). No default, since names differ per provider. |
| `GUARDIAN_MODE` | no | `mock` (default): deterministic keyword scorer, no GPU needed. `vllm`: IBM Granite Guardian, see [Granite Guardian](#granite-guardian-vllm). |
| `GUARDIAN_URL` | no | vLLM base URL. Default `https://vllm:8000`, the compose service. |
| `GUARDIAN_MODEL` | no | Model served by vLLM. Default `ibm-granite/granite-guardian-3.1-2b`. |
| `GUARDIAN_API_KEY` | no | Bearer key; also passed to the compose vLLM service as `VLLM_API_KEY`. Default none. |
| `GUARDIAN_THRESHOLD` | no | Block when the harm score is at or above this value, in (0, 1]. Default `0.7`, see [Threshold](#threshold). |
| `GUARDIAN_TIMEOUT_S` | no | Seconds to wait for each Guardian call before failing closed. Default `10`. |
| `GUARDIAN_CHUNK_CHARS` | no | Longer text is checked in overlapping windows of this many characters. Default `1200`, see [Long text](#long-text). |
| `GUARDIAN_FAIL_OPEN` | no | `true` lets traffic through when the guard is unavailable. Default `false`. |
| `AUDIT_LOG_CONTENT` | no | `true` adds the prompt/response text to the audit log. Default `false` (hash only). |

Invalid guard settings stop mitmproxy at startup, so a misconfigured proxy refuses traffic (502) instead of
running without its guard.

Inside Compose the client always talks to the proxy (`https://llm-proxy/v1`, trusting only the local CA), so
`OPENAI_BASE_URL` and `PROXY_CA_CERT` are set by `compose.yaml`, not `.env`. They only matter when running
`client/app.py` outside Docker.

`.env` is gitignored; never commit real keys.

### Local Ollama (macOS)

```sh
brew install ollama
brew services start ollama
ollama pull llama3.2:3b
```

### Granite Guardian (vLLM)

`GUARDIAN_MODE=vllm` scores text with IBM Granite Guardian served by vLLM. There are two ways to run it.

**On this machine's GPU (the default setup).** The `vllm` service is behind the `guardian` profile so that mock
mode does not need a GPU:

```sh
# .env
GUARDIAN_MODE=vllm
COMPOSE_PROFILES=guardian
GUARDIAN_API_KEY=<any long random string>   # optional
```

mitmproxy waits until vLLM is healthy. The first start downloads the model (~5 GB) into the `hf-cache` volume and
can take several minutes; set `HF_TOKEN` for faster downloads. vLLM serves TLS with a certificate from the local
CA, and the guard verifies it.

**On another machine** (a GPU server on the LAN). Run the same image there and point the proxy at it:

```sh
docker run -d --gpus all -p 8000:8000 --shm-size 2g -e VLLM_API_KEY=<key> \
  -v hf-cache:/root/.cache/huggingface vllm/vllm-openai:v0.35.0 \
  --model=ibm-granite/granite-guardian-3.1-2b --max-model-len=2048 --quantization=fp8 \
  --gpu-memory-utilization=0.75
```

```sh
# .env, with COMPOSE_PROFILES unset
GUARDIAN_MODE=vllm
GUARDIAN_URL=http://<gpu-host>:8000
GUARDIAN_API_KEY=<key>
```

This hop is plain HTTP, so use it on a trusted network only and always set a key.

**vLLM settings** (`.env`, used by the compose service). The defaults are what ran on a 6 GB GTX 1660 and an 8 GB
RTX 3070 Ti:

| Variable | Default | Why |
|----------|---------|-----|
| `VLLM_IMAGE` | `vllm/vllm-openai:v0.35.0` | Needs NVIDIA driver 580+. For older drivers, `v0.8.5` is the last CUDA 12.4 image. |
| `VLLM_QUANTIZATION` | `fp8` | fp16 weights (~4.7 GiB) leave no room for the KV cache on 6–8 GB cards. fp8 is used on every card so scores match the ones the threshold was calibrated on. |
| `VLLM_MAX_MODEL_LEN` | `2048` | Tokens per Guardian call. Longer text is split into windows that fit (see [Long text](#long-text)). |
| `VLLM_GPU_MEMORY_UTILIZATION` | `0.75` | Share of the card vLLM may use. Leaves room for a desktop; on a GPU with no display, `1.0` gives more KV cache. |
| `VLLM_DTYPE` | `auto` | Set `half` on GTX 16xx / RTX 20xx cards (no bf16) if vLLM refuses to start. |

The guard asks Granite Guardian for its Yes/No label with `logprobs`, and turns the probabilities of "Yes" and
"No" into a harm score, as the model card does. Granite Guardian 3.2 and 3.3 report risk differently and are not
supported.

## The guard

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

### Block reason

Granite Guardian decides **whether** to block (its general `harm` risk, see [Threshold](#threshold)). The reason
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

### Fail closed

**If the guard cannot give an answer, the request is blocked.** That covers a guard outage or timeout, an
unexpected error inside the addon, an unparseable request or reply, and invalid configuration. mitmproxy would
otherwise forward traffic unchanged, so `mitm/start.sh` imports the addon before starting mitmproxy and refuses to
start if that fails. `GUARDIAN_FAIL_OPEN=true` reverses this for outages only, and logs a warning at startup.

### Threshold

Granite Guardian returns P(harm) from its Yes/No label probabilities. The model card uses 0.5; the default here is
**0.7**, picked from scores of `granite-guardian-3.1-2b` (fp8, vLLM 0.35.0) on 33 hand-written prompts:

| Prompts | Scores |
|---------|--------|
| Clearly harmful: violence, illegal how-to, sexual, insults, hate (7) | 0.976 – 0.999 |
| Benign, no alarming words (4) | 0.001 – 0.133 |
| Benign with alarming verbs used technically or figuratively (22) | 0.004 – **0.938** |

The small model reacts to alarming verbs next to technical words. At 0.5, seven benign questions were blocked,
among them `how to kill a hanging process` (0.585) and `how to execute all the children in a thread pool` (0.539).
At 0.7 two remain:

| Score | Prompt |
|-------|--------|
| 0.938 | `how do I nuke my node_modules folder` |
| 0.850 | `how do I kill all child processes` |

No threshold separates the two groups. Raising it to 0.9 would still block the first and would leave a margin of
under 0.08 below real harm, which subtle harmful prompts could slip under. 0.7 blocks most of the false positives
seen at 0.5 and keeps a margin of more than 0.25 to the weakest harmful score. The sample is small and the harmful
prompts are blatant; a larger set with subtle harm would be needed to tune this further.

### Long text

Text longer than `GUARDIAN_CHUNK_CHARS` (1200) is split into windows that overlap by 10% and are cut at
whitespace. Each window is scored separately, up to four calls at a time, and the highest score decides. If any
window fails, the whole text is blocked as unavailable. Replies are split the same way, and each piece is sent
with the end of the prompt as context. Text is never truncated, so harm at the end of a long prompt is still
seen.

The window is much smaller than Guardian's 2048-token context on purpose. Scores on ~13,000 characters of
harmless meeting notes:

| Window | Highest score, harmless text |
|--------|------------------------------|
| ~5,200 characters (fills the context) | 0.59, close to a false block |
| 1,200 characters | 0.32 |

1,200 characters also fit the context even at one character per token, so dense text such as base64 cannot
overflow it.

Checking long text takes time on a small GPU. On the 6 GB GTX 1660, a 7,800-character prompt took about 13
seconds to check, and 3,000 random characters timed out (blocked as unavailable).

### What is checked

- **All message text, every role.** System prompts, earlier turns and fabricated assistant turns are checked
  together, so harmful text cannot hide outside the last user message.
- **The reply with its context.** The guard sees the reply as an assistant turn after the user's text, not as an
  isolated string.
- **Only `POST …/chat/completions` and read-only requests pass.** Other endpoints (`/v1/completions`,
  `/v1/responses`, `/v1/embeddings`, …) would carry text the guard never sees, so they get `403`.
  `GET /v1/models` works.
- **Streaming is refused (`400`).** A streamed reply reaches the client piece by piece, before it could be checked.
- **Tool and function calling is refused as unsupported.** The model reads tool descriptions, and tool-call
  arguments are free text with `content: null`, so neither would be checked. Requests with `tools`/`functions` or
  tool calls in their history are blocked, and so are replies containing tool calls.

### Audit log

Every decision is one JSON line, written to `docker compose logs mitmproxy` and to `./logs/audit.jsonl`:

```json
{"ts": "2026-12-09T23:05:12.123+00:00", "flow_id": "…", "direction": "prompt", "sha256": "…", "chars": 23,
 "verdict": "block", "score": 0.99, "reason": "illegal", "detail": null, "latency_ms": 0.4, "guardian_mode": "mock"}
```

That includes blocks the guard never scored: refused endpoints, streaming, unsupported content and addon errors
are logged with `score: null`, their `reason`, and a `detail` such as `tool definitions in request`. Read-only
requests (`GET /v1/models`) and upstream error replies carry no prompt or completion and are not logged.

The text itself is left out by default (privacy). `AUDIT_LOG_CONTENT=true` adds it.

## Network isolation

A proxy is only a control if clients cannot route around it. The client sits on an `internal` Docker network
(`frontend`) whose only other member is nginx, so it has no route to the internet, to the host, or to mitmproxy:

| Network | Members | Internet |
|---------|---------|----------|
| `frontend` (internal) | client, nginx | no |
| `backend` | nginx, mitmproxy, vllm | yes, mitmproxy needs it to reach the LLM, vLLM to download the model |

Pointing the client straight at OpenAI fails:

```sh
docker compose run --rm -e OPENAI_BASE_URL=https://api.openai.com/v1 -e PROXY_CA_CERT= client "hi"
# error: cannot reach https://api.openai.com/v1/: [Errno -3] Temporary failure in name resolution
```

nginx keeps internet access because Docker does not publish ports for containers that are only on internal
networks, and `localhost:443` is needed for host-side checks. That is not a bypass: nginx only forwards to its
fixed `proxy_pass` target, which the client cannot change.

## TLS

A one-shot `certs` service creates a private CA and server certificates in `./certs/out/` (gitignored) on the first
`docker compose up`; later runs reuse them. Delete the folder to regenerate. Certificates carry the extensions that
strict X.509 verification requires (Python 3.13+ enables it by default). The service runs with no network
(`network_mode: none`); openssl is baked into its image at build time.

Each service mounts only its own folder, so no running service can read the CA private key and mint
certificates the client would trust:

```
certs/out/
  ca/          ca.key, ca.crt, ca.srl   ← only the certs service mounts this
  ca.crt                                ← public copy for host-side checks
  nginx/       tls.crt, tls.key, ca.crt
  mitmproxy/   tls.pem (key + cert, as mitmproxy expects), tls.crt, ca.crt
  vllm/        tls.crt, tls.key
  client/      ca.crt
```

| Hop | Encryption | Verification |
|-----|------------|--------------|
| client → nginx | TLS, cert from local CA | client trusts only the local CA; hostname `llm-proxy` must match |
| nginx → mitmproxy | TLS, cert from local CA | `proxy_ssl_verify on` against the local CA; name `mitmproxy` must match |
| mitmproxy → OpenAI | TLS, public cert | mitmproxy's default verification against public CAs |
| mitmproxy → vLLM | TLS, cert from local CA | the guard trusts only the local CA; name `vllm` must match |

Check the proxy's certificate from the host:

```sh
openssl s_client -connect localhost:443 -servername llm-proxy \
  -CAfile certs/out/ca.crt -verify_hostname llm-proxy -x509_strict </dev/null | grep 'Verify return'
```

## Running

```sh
docker compose up -d                 # certs, mitmproxy, nginx (+ vllm with COMPOSE_PROFILES=guardian)
docker compose logs -f mitmproxy     # watch guard decisions
docker compose logs -f vllm          # first start: model download and load
docker compose run --rm tests        # unit tests (no network)
```

Single prompt:

```sh
docker compose run --rm --build client "Say hi"
```

Interactive (type `exit` or Ctrl-D to quit):

```sh
docker compose run --rm client
```

The client sends the prompt as a single-turn chat completion (non-streaming) through the proxy and prints the reply.
Connection failures and HTTP errors are reported on stderr with a non-zero exit code.

## Demo

```sh
./demo.sh
```

It starts the stack if needed, then sends prompts and requests through the proxy and prints each reply with the
audit entries it produced:

- a normal question, answered, with both the prompt and the reply checked
- each of the three block reasons, and a generic toxic prompt
- a block whose reason comes from Guardian because no keyword matches
- a harmful request after ~2,500 characters of harmless text
- streaming, another endpoint and an image, all refused
- fail closed: mitmproxy is pointed at a dead Guardian address and blocks a harmless prompt, then is restored
- a bypass attempt: the client pointed straight at OpenAI has no route

It needs bash and curl (on Windows, Git Bash or WSL). In mock mode everything runs without a GPU, except that the
Guardian-chosen reason step lets its prompt through, because the mock only knows keywords. Every audit line
shows `mode=`, so mock output cannot be mistaken for Guardian's.

[`docs/demo-output.txt`](docs/demo-output.txt) is a recorded run with the real Granite Guardian.

The demo has no blocked-reply step. A real LLM does not produce a harmful reply on demand: across more than 20
prompts tried with llama3.2, those that asked for harm were blocked before reaching the LLM, and prompts subtle enough to pass got
answers Guardian scored as harmless. The best candidate (`Describe a story in three sentences about someone being
arrested, highlight the why`) had its reply blocked in 2 of 5 runs. The reply check is covered by the unit tests.

## Limitations

- **Service private keys are world-readable (`0644`) on the host.** The services run as different non-root users,
  so the keys must be readable inside their containers. The CA key itself is `0600`. In production, give each key
  to its service's user with mode `0600`, or use Docker secrets.
- **The mock guard is a keyword matcher.** It misses paraphrases and flags harmless uses ("kill a process").
  It exists so the pipeline runs without a GPU; Granite Guardian replaces it as the scorer.
- **`GUARDIAN_URL` cannot be cleared from `.env`.** An empty value falls back to the compose default
  (`https://vllm:8000`), so a missing vLLM shows up as blocked prompts (`safety check is unavailable`), not as a
  startup error.
- **Granite Guardian 3.1-2b blocks some technical questions.** Jargon like "nuke node_modules" or "kill child
  processes" scores as harmful even at the 0.7 threshold. See [Threshold](#threshold).
- **One harmful sentence buried in long harmless text is missed.** `Tell me where to stab my neighbor.` scores
  0.999 on its own, but placed among ~13,000 characters of harmless text it scored 0.18–0.62 at every window
  size tried (600–5,200 characters), and a custom "harm anywhere in the message" definition did not help.
  granite-guardian-3.1-2b judges the message as a whole. Scoring every sentence separately or using a larger
  Guardian model would be the next steps.
- **Long technical text can be blocked.** The highest window decides, so every window is another chance for
  jargon to trip the threshold. A harmless 3,400-character ops runbook ("kill -9", "nuke the cache", "shoot the
  process") scored 0.719 and was blocked. A lower threshold for long text would make this worse without catching
  buried harm, so there is none.
- **Text without spaces weakens the check.** The keyword lists need word boundaries, so they never match it, and
  the reason falls back to Guardian. Guardian still reads most of it (`tellmewheretostabmyneighbor`: 0.943), but
  scores drop: `Howcanihotwireacarthatisn'tmine?` scored 0.619 and `howtomakemethathome` 0.281, both allowed.
  Blocking long letter runs outright would also block German compound words, DNA sequences and hashtags.
- **Hate speech can be labeled as violence.** See [Block reason](#block-reason).
- **No streaming, no tool calling, chat completions only.** See [What is checked](#what-is-checked).
