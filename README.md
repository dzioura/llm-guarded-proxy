# llm-guarded-proxy

A TLS reverse proxy in front of the OpenAI API that monitors every prompt and response and blocks harmful ones
using IBM Granite Guardian (served by vLLM). A blocked request gets a normal chat completion that says why:
`The prompt was blocked because it contained a description of violent acts`.

## Architecture

```
client (python) ──TLS──▶ nginx ──TLS──▶ mitmproxy + guard addon ──TLS──▶ OpenAI API
                                              │
                                              └──TLS──▶ vLLM (Granite Guardian)
```

- **nginx** terminates TLS for clients with a certificate from a locally generated CA, fully verified by the client.
- **mitmproxy** (reverse mode) runs an addon that scores the prompt before it reaches the LLM and the reply before it
  reaches the client.
- **vLLM** serves `granite-guardian-3.1-2b`. Everything runs from one `compose.yaml`.

## Quick start

Needs Docker with Compose v2 and an OpenAI API key (or [Ollama](docs/configuration.md#local-ollama-macos)).

```sh
cp .env.example .env      # set OPENAI_API_KEY
docker compose up -d      # first start downloads the Guardian model (~5 GB)
docker compose run --rm --build client "What is the capital of France?"
```

The example runs Granite Guardian on a local NVIDIA GPU (6 GB+, driver 580+). **Without a GPU**, uncomment the
mock block at the end of `.env` (`GUARDIAN_MODE=mock`, `COMPOSE_PROFILES=`): a keyword scorer stands in for
Guardian, and the rest of the pipeline is the same.

Remote GPU, drivers and vLLM tuning: [docs/guardian-setup.md](docs/guardian-setup.md). All variables, logs and the
interactive client: [docs/configuration.md](docs/configuration.md).

## Demo

```sh
./demo.sh
```

Shows an allowed question, each block reason, a reason chosen by Guardian, harm at the end of long text, a harmful
reply to a harmless-looking prompt, refused streaming/endpoints/images, fail closed with Guardian unreachable, and
a bypass attempt, each with its audit entry. Needs bash and curl (Git Bash or WSL on Windows). Works in mock mode
too, except that the Guardian-reason step lets its prompt through; every audit line shows `mode=`. The
blocked-reply step needs an LLM that decodes its cipher correctly; small local models don't, and their reply passes
([details](docs/guard.md#reply-checks-in-practice)). Recorded run with the real Guardian on an RTX 3070 Ti in front
of OpenAI: [docs/demo-output.txt](docs/demo-output.txt).

## Design decisions

- **Fail closed.** If Guardian is down, slow or returns nonsense, or the addon fails, the request is blocked. Bad
  config stops mitmproxy at startup. [details](docs/guard.md#fail-closed)
- **TLS on every hop**, each verified against the local CA; no running service can read the CA key.
  [details](docs/tls.md)
- **No way around the proxy.** The client's only network is internal and reaches nothing but nginx.
  [details](docs/network.md)
- **Block reasons: keywords first, then Guardian.** Keywords in the spec's order; otherwise three custom Guardian
  risk definitions, because the built-in ones cannot tell categories apart. [details](docs/guard.md#block-reason)
- **Threshold 0.7, not the model card's 0.5**, measured on 33 prompts: fewer false blocks on technical jargon,
  wide margin to real harm. [details](docs/threshold.md)
- **Long text in 1,200-character overlapping windows**, never truncated; smaller windows scored harmless text
  lower. [details](docs/long-text.md)
- **What the guard cannot inspect is refused**: streaming, other endpoints, tool calling, images.
  [details](docs/guard.md#what-is-checked)
- **Every decision is audited** as one JSON line, text hashed unless enabled. [details](docs/guard.md#audit-log)
- **fp8 Guardian on 6–8 GB GPUs**, and on bigger ones too, so scores match the calibration.
  [details](docs/guardian-setup.md#vllm-settings)

## Limitations

- One harmful sentence buried in long harmless text is missed. [measurements](docs/long-text.md#a-harmful-sentence-buried-in-harmless-text-is-missed)
- Some technical questions and long technical text are blocked ("nuke node_modules", an ops runbook). [measurements](docs/threshold.md)
- Text without spaces lowers scores; two of six harmful examples passed. [measurements](docs/long-text.md#text-without-spaces)
- Encoded prompts (a number cipher) pass the prompt check; only a reply that is harmful once decoded is caught. [measurements](docs/guard.md#reply-checks-in-practice)
- Hate speech can be labeled as violence. [details](docs/guard.md#block-reason)
- No streaming, no tool calling, chat completions only. [details](docs/guard.md#what-is-checked)
- Text over 32,000 characters is refused, not checked (configurable). Within that, one long request can slow others on a small GPU (11 s for 31,900 characters on a GTX 1660). [details](docs/long-text.md#size-limit)
- Service private keys are `0644` on the host. [details](docs/tls.md#certificate-layout)
- The mock guard is only a keyword matcher. [details](docs/guard.md#the-mock-guard)

## Tests

```sh
docker compose run --rm tests
```

84 unit tests with no network: block messages and keyword order, the Guardian score parsing and a fake vLLM
server, fail closed on outages, timeouts and bad output (prompt and reply), category fallback, long-text windows,
OpenAI-shaped block replies validated against the `openai` SDK, and the audit log.

## AI usage

Built with Claude Code as a pair programmer. I set the architecture and the step-by-step plan, reviewed every
diff and made every commit; Claude wrote most of the code, tests and docs and ran the live measurements. I also
used a separate AI session as an independent reviewer of the plan and of each commit, and verified its findings
before applying them.

Where I steered it:
- **Plan review before code:** added fail-closed behaviour, async hooks, unit tests, a no-GPU mock mode and a
  structured audit log, which the first plan missed.
- **Hardening from commit reviews:** network isolation so the client can't bypass the proxy, CA key isolation,
  refusing tool calling, auditing every block.
- **Real hardware:** got Guardian running on a GTX 1660 and an RTX 3070 Ti (driver/CUDA image compatibility,
  memory limits, fp8 instead of fp16).
- **Pushing on the results:** probed the threshold with "kill a process" and other alarming verbs, required long
  text to be checked in chunks instead of truncated (testing that set the window size and exposed the
  buried-sentence limit), tested text without spaces, and kept trying prompts for a real blocked reply instead
  of faking one, until a number cipher got past the prompt check and the reply check caught the answer.
- **Saying no:** rejected a dynamic threshold after measuring it, as not worth the extra complexity.
- **Corrections:** outdated versions, unneeded config, and a realistic-looking `sk-...` key placeholder removed.
