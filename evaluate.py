"""Run the synthetic corpus through the actual OCR and extraction boundary."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import unicodedata

from extraction import extract
from ingestion import parse, IngestionError

TARGETS = {"upi_id": .98, "account_number": .98, "ifsc": .98, "full_name": .95,
           "requested_amount": .95, "sanctioned_amount": .95, "statement_amount": .95,
           "address": .90}


def normalize(key, value):
    if key.endswith("_amount"):
        try:
            return Decimal(value)
        except InvalidOperation:
            return None
    if key in {"address", "full_name", "product_type", "status"}:
        return " ".join(unicodedata.normalize("NFC", value).split())
    return value


def score(root, row):
    blob = (root / row["path"]).read_bytes()
    if hashlib.sha256(blob).hexdigest() != row["sha256"]:
        raise ValueError("Fixture checksum mismatch")
    counts = Counter(files=1)
    try:
        result = extract(parse(blob))
    except IngestionError:
        result = dict(fields=[], doc_type=None, confidence=0)
        counts["unreadable"] = 1
    counts["type_matches"] = int(result["doc_type"] == row["doc_type"])
    counts["type_review"] = int(result["confidence"] < .85)
    fields = defaultdict(list)
    for field in result["fields"]:
        fields[field["field_name"]].append(field)
    outcomes = {}
    for key in set(fields) | set(row["fields"]):
        expected = row["fields"].get(key)
        observed = fields[key]
        hit = (len(observed) == 1 and expected is not None
               and normalize(key, observed[0]["value"]) == normalize(key, expected)
               and observed[0]["page"] == row["page"])
        outcomes[key] = Counter(
            support=int(expected is not None), exact=int(hit),
            missed=int(expected is not None and not observed),
            false_positives=len(observed) if expected is None else 0,
            extracted=len(observed), pending=sum(f["status"] == "pending" for f in observed),
            incorrect_auto=int(not hit and any(f["status"] == "accepted" for f in observed)))
    return row["split"], counts, outcomes


def evaluate(root, workers):
    rows = [json.loads(line) for line in (root / "truth.jsonl").read_text().splitlines()]
    customers = {r["customer_id"] for r in rows}
    if (Counter(r["split"] for r in rows) != {"dev": 360, "calibration": 120, "test": 240}
            or len({r["path"] for r in rows}) != 720 or len(customers) != 240
            or len({(r["customer_id"], r["split"]) for r in rows}) != 240):
        raise ValueError("Incorrect corpus counts or overlapping customers")
    totals = defaultdict(Counter)
    metrics = defaultdict(lambda: defaultdict(Counter))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i, (split, counts, outcomes) in enumerate(pool.map(lambda r: score(root, r), rows), 1):
            totals[split].update(counts)
            for name, outcomes_for_field in outcomes.items():
                metrics[split][name].update(outcomes_for_field)
            if i % 60 == 0:
                print(f"Processed {i} files", flush=True)
    for split in metrics.values():
        for field in split.values():
            field["accuracy"] = field["exact"]/field["support"] if field["support"] else None
            field["review_rate"] = field["pending"]/field["extracted"] if field["extracted"] else None
    heldout = {key: v["accuracy"] for key, v in metrics["test"].items() if v["support"]}
    failures = [key for key, threshold in TARGETS.items() if heldout.get(key, 0) < threshold]
    return dict(documents=totals, fields=metrics, failed_targets=failures), heldout


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(".local"))
    parser.add_argument("--workers", type=int, default=4, choices=range(1,9))
    args = parser.parse_args()
    report, heldout = evaluate(args.root / "fixtures", args.workers)
    (args.root / "evaluation.json").write_text(json.dumps(report, indent=2, sort_keys=True))
    (args.root / "accuracy.json").write_text(json.dumps(heldout, indent=2, sort_keys=True))
    print(json.dumps(report, indent=2, sort_keys=True))
    raise SystemExit(int(bool(report["failed_targets"])))
