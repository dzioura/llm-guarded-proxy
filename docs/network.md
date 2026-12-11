# Network isolation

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
networks, and `localhost:8443` is needed for host-side checks. That is not a bypass: nginx only forwards to its
fixed `proxy_pass` target, which the client cannot change.

That port is published on `127.0.0.1` only, so the proxy is not reachable from the LAN, and on 8443 so it leaves
443 free on the host. Set `PROXY_PORT` if 8443 is taken.
