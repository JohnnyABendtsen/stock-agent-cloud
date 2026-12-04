"""Apply per-market fetch results (one JSON file per market, produced by
fetch_market.py) to the shared database in a single pass, then do the
once-per-run bookkeeping (industry benchmarks, snapshots, run log).

Run by a single job after every per-market fetch job finishes, so only this
one job ever writes to data/stocks.db — avoids parallel jobs racing to commit
and push the same binary sqlite file.
"""
import glob
import json
import logging
import sys

from data import database, markets_config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("merge_market_results")


def main() -> int:
    if len(sys.argv) < 2:
        log.error("Usage: python merge_market_results.py <results_dir>")
        return 1
    results_dir = sys.argv[1]

    database.initialize_db()

    files = sorted(glob.glob(f"{results_dir}/*.json"))
    if not files:
        log.error("No result files found in %s — nothing to merge.", results_dir)
        return 1

    results = []
    for path in files:
        with open(path, encoding="utf-8") as f:
            results.append(json.load(f))

    markets = {r["market"] for r in results}
    run_id = database.run_log_start(markets)

    all_blocked: list[str] = []
    total_scored = 0
    for r in results:
        market, scored, blocked = r["market"], r["scored"], r["blocked"]
        for row in scored:
            database.upsert_stock(row)
        total_scored += len(scored)
        all_blocked.extend(blocked)
        log.info("%s: %d scored, %d blocked", market, len(scored), len(blocked))

    if all_blocked:
        database.log_fetch_failures(all_blocked, reason="blocked/incomplete fetch")

    database.run_log_finish(run_id, total_scored)

    if total_scored > 0:
        # Union with what's already recorded, not overwrite — each daily run
        # only covers the markets in this batch of result files.
        markets_config.save_last_downloaded(markets_config.load_last_downloaded() | markets)

    new_industries = database.sync_industry_benchmarks()
    database.write_all_snapshots()

    log.info(
        "Merged %d markets — %d stocks updated, %d blocked%s.",
        len(markets), total_scored, len(all_blocked),
        f" ({new_industries} new industries — set PE on Industry PE benchmarks)" if new_industries else "",
    )
    return 0 if total_scored > 0 else 2


if __name__ == "__main__":
    sys.exit(main())
