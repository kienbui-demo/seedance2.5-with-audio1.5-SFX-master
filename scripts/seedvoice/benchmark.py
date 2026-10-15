"""Summarize observed quality reviews, not predicted model quality."""
import json
from pathlib import Path

from .config import UserError
from .jobs import number


def summarize(records: list[dict]):
    if not isinstance(records, list) or not records:
        raise UserError("Benchmark records must be a nonempty array of reviewed cases.")
    ids, rows = set(), []
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get("case_id"), str) or not record["case_id"]:
            raise UserError("Benchmark case needs case_id.")
        if record["case_id"] in ids:
            raise UserError("Benchmark case IDs must be unique.")
        ids.add(record["case_id"])
        attempts = record.get("attempts")
        features = record.get("features", [])
        if not isinstance(features, list) or any(not isinstance(f, str) for f in features):
            raise UserError("Benchmark features must be strings.")
        if not isinstance(attempts, list) or not attempts:
            raise UserError("Each benchmark case needs reviewed attempts.")
        for attempt in attempts:
            if not isinstance(attempt, dict) or type(attempt.get("accepted")) is not bool:
                raise UserError("Each benchmark attempt needs explicit accepted=true/false.")
            if number(attempt.get("paid_calls", 0), "paid_calls") < 0:
                raise UserError("paid_calls cannot be negative.")
            if "cost" in attempt and number(attempt["cost"], "cost") < 0:
                raise UserError("cost cannot be negative.")
        first_accepted = next((i + 1 for i, a in enumerate(attempts) if a["accepted"]), None)
        consumed = attempts[:first_accepted] if first_accepted else attempts
        rows.append({"case_id": record["case_id"], "features": features,
                     "first_accepted_attempt": first_accepted,
                     "paid_calls_to_outcome": sum(a.get("paid_calls", 0) for a in consumed),
                     "cost_to_outcome": sum(a["cost"] for a in consumed) if all("cost" in a for a in consumed) else None})

    def aggregate(group):
        n = len(group)
        accepted = [r for r in group if r["first_accepted_attempt"] is not None]
        costs_known = all(r["cost_to_outcome"] is not None for r in group)
        return {"cases": n, "first_pass_rate": sum(r["first_accepted_attempt"] == 1 for r in group) / n,
                "within_two_rate": sum(r["first_accepted_attempt"] in (1, 2) for r in group) / n,
                "mean_paid_calls_to_outcome": sum(r["paid_calls_to_outcome"] for r in group) / n,
                "cost_per_accepted_video": (sum(r["cost_to_outcome"] for r in group) / len(accepted))
                if costs_known and accepted else None}

    return {"overall": aggregate(rows), "by_feature": {f: aggregate([r for r in rows if f in r["features"]])
            for f in sorted({f for r in rows for f in r["features"]})}, "cases": rows,
            "note": "Observed reviews only. Missing cost is unknown, not zero; each attempt's calls/cost must be incremental."}


def from_file(path: Path):
    return summarize(json.loads(path.read_text(encoding="utf-8")))
