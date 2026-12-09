import sys


def ask(prompt: str) -> str:
    return f"[echo] {prompt}"


def repl() -> None:
    print("Enter a prompt (Ctrl-D or 'exit' to quit).")
    while True:
        try:
            prompt = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if prompt.lower() in {"exit", "quit"}:
            return
        if prompt:
            print(ask(prompt))


def main(argv: list[str]) -> int:
    if argv:
        print(ask(" ".join(argv)))
    else:
        repl()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
