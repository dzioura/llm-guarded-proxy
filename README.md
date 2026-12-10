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
| 2c | Real Granite Guardian via vLLM | ⏳ |
| 2d | Hybrid categories (Guardian fallback) + long-text chunking | ⏳ |
| 2e | Demo + final docs | ⏳ |

## Prerequisites

- Docker with Compose v2
- An OpenAI API key, **or** [Ollama](https://ollama.com) running on the host for local development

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
| `GUARDIAN_MODE` | no | `mock` (default): deterministic keyword scorer, no GPU needed. |
| `GUARDIAN_THRESHOLD` | no | Block when the harm score is at or above this value, in (0, 1]. Default `0.5`. |
| `GUARDIAN_TIMEOUT_S` | no | Seconds to wait for a guard decision before failing closed. Default `10`. |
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

### Fail closed

**If the guard cannot give an answer, the request is blocked.** That covers a guard outage or timeout, an
unexpected error inside the addon, an unparseable request or reply, and invalid configuration. mitmproxy would
otherwise forward traffic unchanged, so `mitm/start.sh` imports the addon before starting mitmproxy and refuses to
start if that fails. `GUARDIAN_FAIL_OPEN=true` reverses this for outages only, and logs a warning at startup.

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
| `backend` | nginx, mitmproxy | yes, mitmproxy needs it to reach the LLM |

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

Check the proxy's certificate from the host:

```sh
openssl s_client -connect localhost:443 -servername llm-proxy \
  -CAfile certs/out/ca.crt -verify_hostname llm-proxy -x509_strict </dev/null | grep 'Verify return'
```

## Running

```sh
docker compose up -d                 # certs, mitmproxy, nginx
docker compose logs -f mitmproxy     # watch guard decisions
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

## Limitations

- **Service private keys are world-readable (`0644`) on the host.** The services run as different non-root users,
  so the keys must be readable inside their containers. The CA key itself is `0600`. In production, give each key
  to its service's user with mode `0600`, or use Docker secrets.
- **The mock guard is a keyword matcher.** It misses paraphrases and flags harmless uses ("kill a process").
  It exists so the pipeline runs without a GPU; Granite Guardian replaces it as the scorer.
- **No streaming, no tool calling, chat completions only.** See [What is checked](#what-is-checked).
