import os
import ssl
import sys

from openai import APIConnectionError, APIStatusError, DefaultHttpxClient, OpenAI


def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"error: {name} is not set (see .env.example)")
    return value


API_KEY = require_env("OPENAI_API_KEY")
MODEL = require_env("OPENAI_MODEL")
BASE_URL = os.environ.get("OPENAI_BASE_URL", "").strip() or None
CA_CERT = os.environ.get("PROXY_CA_CERT", "").strip() or None


def http_client() -> DefaultHttpxClient | None:
    if not CA_CERT:
        return None
    # cafile= replaces the system trust store, so only certs issued by the
    # proxy's own CA are accepted; hostname checking stays on.
    return DefaultHttpxClient(verify=ssl.create_default_context(cafile=CA_CERT))


# One retry only: once the guard proxy sits in front, every retry is another
# full round of safety checks, so silent retries would multiply load.
client = OpenAI(api_key=API_KEY, base_url=BASE_URL, max_retries=1, http_client=http_client())


def ask(prompt: str) -> str:
    completion = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
    )
    return completion.choices[0].message.content or ""


def ask_and_print(prompt: str) -> bool:
    try:
        print(ask(prompt))
        return True
    except APIConnectionError as exc:
        print(f"error: cannot reach {client.base_url}: {exc.__cause__ or exc}", file=sys.stderr)
    except APIStatusError as exc:
        print(f"error: HTTP {exc.status_code} from {client.base_url}: {exc.message}", file=sys.stderr)
    return False


def repl() -> None:
    print(f"Model {MODEL} at {client.base_url}. Enter a prompt (Ctrl-D or 'exit' to quit).")
    while True:
        try:
            prompt = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if prompt.lower() in {"exit", "quit"}:
            return
        if prompt:
            ask_and_print(prompt)


def main(argv: list[str]) -> int:
    if argv:
        return 0 if ask_and_print(" ".join(argv)) else 1
    repl()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
