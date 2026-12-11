# TLS

A one-shot `certs` service creates a private CA and server certificates in `./certs/out/` (gitignored) on the first
`docker compose up`; later runs reuse them. Delete the folder to regenerate. Certificates carry the extensions that
strict X.509 verification requires (Python 3.13+ enables it by default). The service runs with no network
(`network_mode: none`); openssl is baked into its image at build time.

## Certificate layout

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

Service private keys are world-readable (`0644`) on the host. The services run as different non-root users, so
the keys must be readable inside their containers. The CA key itself is `0600`. In production, give each key to
its service's user with mode `0600`, or use Docker secrets.

## Every hop

| Hop | Encryption | Verification |
|-----|------------|--------------|
| client → nginx | TLS, cert from local CA | client trusts only the local CA; hostname `llm-proxy` must match |
| nginx → mitmproxy | TLS, cert from local CA | `proxy_ssl_verify on` against the local CA; name `mitmproxy` must match |
| mitmproxy → OpenAI | TLS, public cert | mitmproxy's default verification against public CAs |
| mitmproxy → vLLM | TLS, cert from local CA | the guard trusts only the local CA; name `vllm` must match |

A remote vLLM for development ([Guardian setup](guardian-setup.md#on-another-machine-a-gpu-server-on-the-lan)) is
the exception: that hop is plain HTTP with an API key, allowed only with `GUARDIAN_ALLOW_HTTP=true`.

## Checking it

Check the proxy's certificate from the host:

```sh
openssl s_client -connect localhost:8443 -servername llm-proxy \
  -CAfile certs/out/ca.crt -verify_hostname llm-proxy -x509_strict </dev/null | grep 'Verify return'
```
