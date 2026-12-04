"""Fetch + score one market's tickers, writing the result to a JSON file.

Used by the per-market GitHub Actions jobs so each market's slow Yahoo fetch
runs as its own job, all in parallel — a separate merge_market_results.py run
then applies every market's results to the shared data/stocks.db and commits
once, so only one job ever writes to (and pushes) that file.

Read-only use of the database here (industry benchmarks for PE Val scoring)
— nothing in this script writes to it.
"""
import json
import logging
import sys
import time

from data import database, fetcher
from data.indices import MARKET_SOURCES, get_all_tickers
from scoring import engine
from scoring.weights import load as load_weights

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("fetch_market")


def main() -> int:
    if len(sys.argv) < 3:
        log.error("Usage: python fetch_market.py <market_key> <output_path>")
        return 1
    market, out_path = sys.argv[1], sys.argv[2]
    if market not in MARKET_SOURCES:
        log.error("Unknown market %r — expected one of %s", market, sorted(MARKET_SOURCES))
        return 1

    database.initialize_db()
    started = time.monotonic()

    tickers = get_all_tickers({market})
    log.info("Discovered %d tickers for %s", len(tickers), market)

    def on_progress(done: int, total: int) -> None:
        if done % 200 == 0 or done == total:
            log.info("Fetch progress: %d/%d", done, total)

    weights = load_weights()
    rows, blocked = fetcher.fetch_all(tickers, progress_callback=on_progress)
    scored = engine.score_all(rows, weights)

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"market": market, "scored": scored, "blocked": blocked}, f)

    elapsed = time.monotonic() - started
    log.info(
        "Done in %.1f min — %d scored, %d blocked.",
        elapsed / 60, len(scored), len(blocked),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
