"""Check the first-load size of the frontend against NFR-P3 (≤ 30 KB compressed).

Builds the page and assets exactly as the server does (``ldlp.web.pages.build``) and measures
each one gzip-compressed at level 6 (a typical proxy setting, a bit worse than the server's own
level 9). Exits with 1 when the total is over the budget.

    uv run python scripts/check_budget.py
"""

import gzip
import sys

from ldlp.web.pages import build

BUDGET = 30 * 1024


def measure() -> dict[str, tuple[int, int]]:
    """``{name: (raw bytes, gzip bytes)}`` for everything a first visit downloads."""
    return {
        name: (len(asset.body), len(gzip.compress(asset.body, compresslevel=6, mtime=0)))
        for name, asset in build().first_load().items()
    }


def main() -> int:
    sizes = measure()
    width = max(len(name) for name in sizes)
    for name, (raw, packed) in sizes.items():
        print(f"{name:<{width}}  {raw:>7,} B  {packed:>6,} B gz")
    total = sum(packed for _, packed in sizes.values())
    verdict = "OK" if total <= BUDGET else "OVER BUDGET"
    print(
        f"{'total':<{width}}  {sum(r for r, _ in sizes.values()):>7,} B  {total:>6,} B gz"
        f"  (budget {BUDGET:,} B) {verdict}"
    )
    return 0 if total <= BUDGET else 1


if __name__ == "__main__":
    sys.exit(main())
