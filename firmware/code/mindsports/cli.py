"""Top-level CLI: `python -m mindsports` starts the daemon."""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in {"daemon", "boot", "backend", "frontend"}:
        command = args.pop(0)
        if command == "daemon":
            from .daemon import main as run
        elif command == "boot":
            from .boot import main as run
        elif command == "backend":
            from .backend.server import main as run
        else:
            from .frontend.__main__ import main as run
        return int(run(args))
    from .daemon import main as run

    return int(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
