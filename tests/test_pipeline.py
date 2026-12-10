import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from vericlaim.__main__ import CLAIMS, CONTRACT, DATA, POLICIES, ROOT
from vericlaim.inputs import read_json
from vericlaim.pipeline import arbitrate, process, validate_decision


@pytest.mark.parametrize("reference", read_json(DATA / "expected-results.json"),
                         ids=lambda row: row["claim_id"])
def test_reference_cases(reference):
    result = process(CLAIMS, POLICIES, CONTRACT, reference["claim_id"])
    assert result.error is None
    assert result.decision.decision == reference["coverage_decision"]
    assert result.decision.route == reference["route"]
    assert result.decision.fraud_risk == reference["fraud_risk"]
    assert set(reference["required_citations"]) <= set(result.decision.contract_clauses)
    schema = read_json(ROOT / "contracts" / "evidence-store.schema.json")
    Draft202012Validator(schema).validate(result.store.model_dump())


def write_claim(directory, *, attachments=None, incident_date=None, amount=None):
    claim = read_json(CLAIMS)[0]
    claim["claim_id"] = "CLM-TEST"
    claim["attachments"] = ["estimate.txt"] if attachments is None else attachments
    if incident_date:
        claim["incident"]["date"] = incident_date
    if amount is not None:
        claim["estimated_amount_eur"] = amount
    path = directory / "claim.json"
    path.write_text(json.dumps(claim), encoding="utf-8")
    return path


def copy_estimate(directory: Path):
    text = (ROOT / "data" / "sample-claim" / "repair-estimate.txt").read_text(encoding="utf-8")
    path = directory / "estimate.txt"
    path.write_text(text, encoding="utf-8")
    return path


def test_extraction_and_arbitration_without_originals(tmp_path):
    form = write_claim(tmp_path)
    estimate = copy_estimate(tmp_path)
    result = process(form, POLICIES, CONTRACT, None)
    assert result.decision.eligible_amount_eur == 1550
    evidence = {item.evidence_id: item.attributes for item in result.store.evidences}
    assert evidence["ev-form-incident"]["date"] == "2026-11-17"
    assert evidence["ev-form-incident"]["declared_amount"] == "1850"
    assert evidence["ev-document-estimate"]["date"] == "2026-11-18"
    assert evidence["ev-document-estimate"]["amount"] == "1850"
    form.unlink()
    estimate.unlink()
    assert arbitrate(result.store) == result.decision


@pytest.mark.parametrize("contents", [None, b"\xff\xee", b"Texte sans date ni montant"])
def test_missing_or_unreadable_estimate(tmp_path, contents):
    form = write_claim(tmp_path)
    if contents is not None:
        (tmp_path / "estimate.txt").write_bytes(contents)
    result = process(form, POLICIES, CONTRACT, None)
    assert result.decision.route == "human_review"
    assert result.decision.fraud_risk == "unknown"
    assert result.store.consistency.issues


def test_invalid_date(tmp_path):
    form = write_claim(tmp_path, incident_date="2026-11-31")
    with pytest.raises(ValueError):
        process(form, POLICIES, CONTRACT, None)


def test_amount_only_requires_human_review(tmp_path):
    form = write_claim(tmp_path, amount=4800)
    copy_estimate(tmp_path)
    result = process(form, POLICIES, CONTRACT, None)
    assert result.decision.route == "human_review"
    assert result.decision.fraud_score == 0.4


def test_exclusion_declared_without_document(tmp_path):
    form = write_claim(tmp_path, attachments=[])
    claim = read_json(form)
    claim["incident"]["type"] = "mechanical_failure"
    form.write_text(json.dumps(claim), encoding="utf-8")
    result = process(form, POLICIES, CONTRACT, None)
    assert result.decision.decision == "not_covered"
    assert result.decision.contract_clauses == ["C-02"]


def test_rejects_nonexistent_citation():
    result = process(CLAIMS, POLICIES, CONTRACT, "CLM-SYN-001")
    result.decision.citations.append("ev-invented")
    with pytest.raises(ValueError, match="Citation inconnue"):
        validate_decision(result.store, result.decision)


def test_rejects_decision_when_applicable_clause_is_missing(tmp_path):
    contract = tmp_path / "contract.md"
    contract.write_text(CONTRACT.read_text(encoding="utf-8").split("## Clause C-05")[0], encoding="utf-8")
    result = process(CLAIMS, POLICIES, contract, "CLM-SYN-001")
    assert result.decision is None
    assert "ev-contract-c-05" in result.error
