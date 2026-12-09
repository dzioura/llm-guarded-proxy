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
| 1 | Configurable LLM call (OpenAI / Ollama) | ⏳ |
| 2a | Certs + nginx + mitmproxy passthrough | ⏳ |
| 2b | Blocking with mock guard | ⏳ |
| 2c | Real Granite Guardian via vLLM | ⏳ |
| 2d | Hybrid categories + response checks | ⏳ |
| 2e | Demo + final docs | ⏳ |

## Prerequisites

- Docker with Compose v2

## Running the client

Single prompt:

```sh
docker compose run --rm client "Say hi"
```

Interactive (type `exit` or Ctrl-D to quit):

```sh
docker compose run --rm client
```

At step 0 the client does not contact any LLM — it echoes the prompt back as `[echo] <prompt>`.
