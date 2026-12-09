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
| 2a | Certs + nginx + mitmproxy passthrough | ⏳ |
| 2b | Blocking with mock guard | ⏳ |
| 2c | Real Granite Guardian via vLLM | ⏳ |
| 2d | Hybrid categories + response checks | ⏳ |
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
| `OPENAI_API_KEY` | yes | OpenAI key. For Ollama any non-empty value (e.g. `ollama`). |
| `OPENAI_MODEL` | yes | Model name, e.g. `gpt-5-mini` (OpenAI) or `llama3.2:3b` (Ollama). No default, since names differ per provider. |
| `OPENAI_BASE_URL` | no | API endpoint. Empty means `https://api.openai.com/v1`. For Ollama on the host: `http://host.docker.internal:11434/v1`. |

`.env` is gitignored; never commit real keys.

### Local Ollama (macOS)

```sh
brew install ollama
brew services start ollama
ollama pull llama3.2:3b
```

## Running the client

Single prompt:

```sh
docker compose run --rm client "Say hi"
```

Interactive (type `exit` or Ctrl-D to quit):

```sh
docker compose run --rm client
```

The client sends the prompt as a single-turn chat completion (non-streaming) and prints the reply.
Connection failures and HTTP errors are reported on stderr with a non-zero exit code.
