# Configuration

Copy the template and fill in one of its two blocks:

```sh
cp .env.example .env
```

| Variable | Required | Description |
|----------|----------|-------------|
| `UPSTREAM_URL` | no | Where the proxy forwards requests. Empty or unset means `https://api.openai.com`. For Ollama on the host: `http://host.docker.internal:11434`. |
| `OPENAI_API_KEY` | yes | OpenAI key. For Ollama any non-empty value (e.g. `ollama`). |
| `OPENAI_MODEL` | yes | Model name, e.g. `gpt-6-luna` (OpenAI) or `llama3.2:3b` (Ollama). No default, since names differ per provider. |
| `GUARDIAN_MODE` | no | `mock` (default): deterministic keyword scorer, no GPU needed. `vllm`: IBM Granite Guardian, see [Guardian setup](guardian-setup.md). |
| `GUARDIAN_URL` | no | vLLM base URL. Default `https://vllm:8000`, the compose service. An `https://` URL must present a cert from the local CA. |
| `GUARDIAN_ALLOW_HTTP` | no | `true` allows an `http://` `GUARDIAN_URL` (a remote vLLM on a trusted network), with a startup warning. Default `false`: mitmproxy refuses to start on plain HTTP. |
| `GUARDIAN_MODEL` | no | Model served by vLLM. Default `ibm-granite/granite-guardian-3.1-2b`. |
| `GUARDIAN_API_KEY` | no | Bearer key for a remote vLLM, which must be started with the same key. Not needed for the compose service, which publishes no port; if set, it is passed to it as `VLLM_API_KEY`. Default none. |
| `GUARDIAN_THRESHOLD` | no | Block when the harm score is at or above this value, in (0, 1]. Default `0.7`, see [Threshold](threshold.md). |
| `GUARDIAN_TIMEOUT_S` | no | Seconds to wait for each Guardian call before failing closed. Default `10`. |
| `GUARDIAN_CHUNK_CHARS` | no | Longer text is checked in overlapping windows of this many characters. Default `1200`, see [Long text](long-text.md). |
| `GUARDIAN_MAX_CHARS` | no | Longer prompts and replies are blocked as too long, without calling Guardian. At least `GUARDIAN_CHUNK_CHARS`. Default `32000`, see [Long text](long-text.md#size-limit). |
| `PROXY_MAX_BODY_SIZE` | no | nginx's request body limit (`client_max_body_size`); larger requests get HTTP 413. Default `1m`. Raise it with `GUARDIAN_MAX_CHARS` past ~250,000. |
| `GUARDIAN_FAIL_OPEN` | no | `true` lets traffic through when the guard is unavailable. Default `false`. |
| `AUDIT_LOG_CONTENT` | no | `true` adds the prompt/response text to the audit log. Default `false` (hash only). |
| `PROXY_PORT` | no | Host port for the proxy, bound to `127.0.0.1` only; used for host-side checks (`demo.sh`, `openssl s_client`). Default `8443`. |
| `COMPOSE_PROFILES` | no | `guardian` starts the local vLLM service. Leave unset for mock mode or a remote vLLM. |
| `HF_TOKEN` | no | Hugging Face token for faster model downloads. |
| `VLLM_*` | no | vLLM tuning for the compose service, see [Guardian setup](guardian-setup.md#vllm-settings). |

Invalid guard settings stop mitmproxy at startup, so a misconfigured proxy refuses traffic (502) instead of
running without its guard.

Inside Compose the client always talks to the proxy (`https://llm-proxy/v1`, trusting only the local CA), so
`OPENAI_BASE_URL` and `PROXY_CA_CERT` are set by `compose.yaml`, not `.env`. They only matter when running
`client/app.py` outside Docker.

`.env` is gitignored; never commit real keys.

## Local Ollama (macOS)

For development without an OpenAI key:

```sh
brew install ollama
brew services start ollama
ollama pull llama3.2:3b
```

Then in `.env`: `UPSTREAM_URL=http://host.docker.internal:11434`, `OPENAI_API_KEY=ollama`,
`OPENAI_MODEL=llama3.2:3b`.

## Running

```sh
docker compose up -d                 # certs, mitmproxy, nginx (+ vllm with COMPOSE_PROFILES=guardian)
docker compose logs -f mitmproxy     # watch guard decisions
docker compose logs -f vllm          # first start: model download and load
docker compose run --rm tests        # unit tests (no network)
docker compose run --rm --build client "Say hi"   # single prompt
docker compose run --rm client       # interactive; type exit or Ctrl-D to quit
```

The client sends the prompt as a single-turn chat completion (non-streaming) through the proxy and prints the reply.
Connection failures and HTTP errors are reported on stderr with a non-zero exit code.
