# Granite Guardian setup (vLLM)

`GUARDIAN_MODE=vllm` scores text with IBM Granite Guardian served by vLLM. There are two ways to run it.

## Requirements

An NVIDIA GPU with at least 6 GB of VRAM, driver 580 or newer (the vLLM image is built on CUDA 13), and the NVIDIA
Container Toolkit (Docker Desktop on Windows includes GPU support). Without a GPU, use the mock guard, or point the
proxy at a vLLM on another machine.

## On this machine's GPU (the default setup)

The `vllm` service is behind the `guardian` profile so that mock mode does not need a GPU:

```sh
# .env
GUARDIAN_MODE=vllm
COMPOSE_PROFILES=guardian
GUARDIAN_API_KEY=<any long random string>   # optional
```

mitmproxy waits until vLLM is healthy. The first start downloads the model (~5 GB) into the `hf-cache` volume and
can take several minutes; set `HF_TOKEN` for faster downloads. vLLM serves TLS with a certificate from the local
CA, and the guard verifies it (see [TLS](tls.md)).

## On another machine (a GPU server on the LAN)

Run the same image there and point the proxy at it:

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
GUARDIAN_ALLOW_HTTP=true
GUARDIAN_API_KEY=<key>
```

This hop is plain HTTP, so use it on a trusted network only and always set a key. Without
`GUARDIAN_ALLOW_HTTP=true` mitmproxy refuses to start on an `http://` URL; with it, mitmproxy logs a warning at
startup.

## vLLM settings

Set in `.env`, used by the compose service. The defaults are what ran on a 6 GB GTX 1660 and an 8 GB RTX 3070 Ti:

| Variable | Default | Why |
|----------|---------|-----|
| `VLLM_IMAGE` | `vllm/vllm-openai:v0.35.0` | Needs NVIDIA driver 580+. For older drivers, `v0.8.5` is the last CUDA 12.4 image. |
| `VLLM_QUANTIZATION` | `fp8` | fp16 weights (~4.7 GiB) leave no room for the KV cache on 6–8 GB cards. fp8 is used on every card so scores match the ones the threshold was calibrated on. |
| `VLLM_MAX_MODEL_LEN` | `2048` | Tokens per Guardian call. Longer text is split into windows that fit (see [Long text](long-text.md)). |
| `VLLM_GPU_MEMORY_UTILIZATION` | `0.75` | Share of the card vLLM may use. Leaves room for a desktop; on a GPU with no display, `1.0` gives more KV cache. |
| `VLLM_DTYPE` | `auto` | Set `half` on GTX 16xx / RTX 20xx cards (no bf16) if vLLM refuses to start. |

## How the score is read

The guard asks Granite Guardian for its Yes/No label with `logprobs`, and turns the probabilities of "Yes" and
"No" into a harm score, as the model card does. Granite Guardian 3.2 and 3.3 report risk differently and are not
supported.
