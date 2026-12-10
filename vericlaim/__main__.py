"""Commandes de traitement et d'évaluation."""

import argparse
import json
import statistics
import sys
from math import ceil
from pathlib import Path
from time import perf_counter

from .inputs import read_json
from .pipeline import process

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic-dataset"
CLAIMS = DATA / "claims.json"
POLICIES = DATA / "policies.json"
CONTRACT = DATA / "contracts" / "auto-policy-synthetic.md"
RESULTS = ROOT / "results"
DEMO_FIELD_REFERENCES = {
    ("ev-form-incident", "date"): "2026-11-17",
    ("ev-form-incident", "declared_amount"): "1850",
    ("ev-document-estimate", "date"): "2026-11-18",
    ("ev-document-estimate", "amount"): "1850",
}


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def evaluate():
    expected = read_json(DATA / "expected-results.json")
    rows = []
    field_checks = []
    for reference in expected:
        started = perf_counter()
        outcome = process(CLAIMS, POLICIES, CONTRACT, reference["claim_id"])
        elapsed = (perf_counter() - started) * 1000
        decision = outcome.decision
        valid = bool(decision)
        coverage_ok = valid and decision.decision == reference["coverage_decision"]
        route_ok = valid and decision.route == reference["route"]
        clauses_ok = valid and set(reference["required_citations"]) <= set(decision.contract_clauses)
        risk_ok = valid and decision.fraud_risk == reference["fraud_risk"]
        rows.append({
            "claim_id": reference["claim_id"], "expected": reference,
            "observed": decision.model_dump() if decision else None,
            "coverage_ok": coverage_ok, "route_ok": route_ok,
            "clauses_ok": clauses_ok, "risk_ok": risk_ok,
            "valid_output": valid, "error": outcome.error, "latency_ms": round(elapsed, 2),
        })
        if reference["claim_id"] == "CLM-SYN-001" and decision:
            save_json(RESULTS / "example-decision.json", decision.model_dump())
            save_json(RESULTS / "example-evidence-store.json", outcome.store.model_dump())
            evidence = {item.evidence_id: item.attributes for item in outcome.store.evidences}
            for (identifier, field), value in DEMO_FIELD_REFERENCES.items():
                observed = evidence.get(identifier, {}).get(field)
                field_checks.append({"evidence_id": identifier, "field": field, "expected": value,
                                     "observed": observed, "correct": observed == value})
    times = sorted(row["latency_ms"] for row in rows)
    review_matrix = {"true_positive": 0, "false_positive": 0, "false_negative": 0, "true_negative": 0}
    for row in rows:
        expected_review = row["expected"]["route"] == "fraud_review"
        observed_review = bool(row["observed"] and row["observed"]["route"] == "fraud_review")
        matrix_key = ("true_" if expected_review == observed_review else "false_")
        matrix_key += "positive" if observed_review else "negative"
        review_matrix[matrix_key] += 1
    summary = {
        "cases": len(rows),
        "coverage_correct": sum(row["coverage_ok"] for row in rows),
        "routing_correct": sum(row["route_ok"] for row in rows),
        "required_clauses_found": sum(row["clauses_ok"] for row in rows),
        "risk_categories_correct": sum(row["risk_ok"] for row in rows),
        "human_review": sum(row["observed"]["needs_human_review"] for row in rows if row["observed"]),
        "valid_outputs": sum(row["valid_output"] for row in rows),
        "invalid_outputs": sum(not row["valid_output"] for row in rows),
        "reference_fields_correct": sum(field["correct"] for field in field_checks),
        "reference_fields_checked": len(field_checks),
        "fraud_review_confusion_matrix": review_matrix,
        "mean_latency_ms": round(statistics.mean(times), 2),
        "p95_latency_ms": times[ceil(0.95 * len(times)) - 1],
        "external_api_cost_eur_per_claim": 0,
    }
    save_json(RESULTS / "evaluation.json", {"summary": summary, "cases": rows,
                                          "demo_field_checks": field_checks})
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return int(not all(all(row[key] for key in ("coverage_ok", "route_ok", "clauses_ok", "risk_ok"))
                       for row in rows))


def main():
    parser = argparse.ArgumentParser(description="Traitement de sinistres automobiles synthétiques.")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Traiter un dossier.")
    run.add_argument("claim_id", nargs="?")
    run.add_argument("--claims", type=Path, default=CLAIMS)
    run.add_argument("--policies", type=Path, default=POLICIES)
    run.add_argument("--contract", type=Path, default=CONTRACT)
    run.add_argument("--evidence-out", type=Path)
    commands.add_parser("evaluate", help="Évaluer les quatre dossiers synthétiques contrôlés.")
    ui = commands.add_parser("serve", help="Ouvrir l'interface de démonstration en local.")
    ui.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    try:
        if args.command == "evaluate":
            return evaluate()
        if args.command == "serve":
            from .web import serve

            serve(CLAIMS, POLICIES, CONTRACT, args.port)
            return 0
        outcome = process(args.claims, args.policies, args.contract, args.claim_id)
        if args.evidence_out:
            save_json(args.evidence_out, outcome.store.model_dump())
        if outcome.error:
            print(json.dumps({"error": outcome.error, "route": "human_review"}, ensure_ascii=False))
            return 2
        print(outcome.decision.model_dump_json(indent=2))
        return 0
    except (OSError, ValueError) as error:
        print(json.dumps({"error": str(error), "route": "human_review"}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
