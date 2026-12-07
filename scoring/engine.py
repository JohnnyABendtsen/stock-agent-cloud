"""Combine all criteria scores into a single Stock Rating (1–10)."""
import logging

from scoring import moat, management, financials, valuation
from scoring.weights import load as load_weights

log = logging.getLogger(__name__)


def score_stock(row: dict, weights: dict | None = None) -> dict:
    if weights is None:
        weights = load_weights()

    result = dict(row)
    result["score_moat"]       = moat.score(row, weights.get("moat"))
    result["score_management"] = management.score(row, weights.get("management"))
    result["score_financial"]  = financials.score(row, weights.get("financial"))
    val_score, pe_label        = valuation.score(row, weights.get("valuation"))
    result["score_valuation"]  = val_score
    result["pe_label"]         = pe_label
    result["pe_label_1"]       = valuation.label_for_pe(row.get("pe_2027"), row.get("industry"))

    f = weights.get("final", {})
    total_pct = sum(f.get(k, 25) for k in ("moat", "management", "financial", "valuation"))
    if total_pct == 0:
        total_pct = 100

    raw = (
        result["score_moat"]       * f.get("moat",       25) / total_pct
        + result["score_management"] * f.get("management", 25) / total_pct
        + result["score_financial"]  * f.get("financial",  25) / total_pct
        + result["score_valuation"]  * f.get("valuation",  25) / total_pct
    )
    result["stock_rating"] = round(max(1.0, min(10.0, raw)), 2)
    return result


def score_all(rows: list[dict], weights: dict | None = None) -> list[dict]:
    """Score every row. A single row's unexpected scoring error is logged and
    that row is skipped — never crashes the whole batch (which would silently
    discard every other already-fetched row in it, e.g. a whole market in the
    per-market workflow jobs)."""
    w = weights or load_weights()
    scored = []
    for r in rows:
        try:
            scored.append(score_stock(r, w))
        except Exception:
            log.exception("Scoring failed for %s — skipping this row.", r.get("ticker"))
    return scored
