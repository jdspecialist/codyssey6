from __future__ import annotations

import sys

from .cli import run_cli


def main() -> int:
    """패키지 실행 진입점."""
    return run_cli()


if __name__ == "__main__":
    sys.exit(main())