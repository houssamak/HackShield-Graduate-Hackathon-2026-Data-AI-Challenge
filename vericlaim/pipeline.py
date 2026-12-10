"""Constitution des preuves, recherche contractuelle et arbitrage."""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
from sklearn.feature_extraction.text import TfidfVectorizer

from .inputs import load_claim, load_estimate, load_policy

FRAUD_THRESHOLD = 0.6
CONTRACT_QUERIES = (
    "Collision damage policy effective dates reported damage insured event",
    "Mechanical failure excluded without insured collision",
    "Evidence requirement claimant missing evidence human review",
    "Fraud review material contradictions declared date repair estimate",
    "Deductible subtracted eligible repair amount",
)


class Evidence(BaseModel):
    evidence_id: str = Field(pattern=r"^ev-[a-z0-9-]+$")
    source_type: Literal["form", "pdf", "contract"]
    source_ref: str
    claim: str
    confidence: float = Field(default=1, ge=0, le=1)
    attributes: dict = Field(default_factory=dict)


class Fraud(BaseModel):
    score: float = Field(ge=0, le=1)
    signals: list[str]
    risk: Literal["low", "high", "unknown"]
    evidence_ids: list[str]


class Consistency(BaseModel):
    status: Literal["consistent", "ambiguous", "inconsistent"]
    issues: list[str]


class EvidenceStore(BaseModel):
    claim_id: str
    domain: Literal["auto"] = "auto"
    evidences: list[Evidence]
    fraud: Fraud
    consistency: Consistency


class Decision(BaseModel):
    claim_id: str
    decision: Literal["covered", "not_covered", "undetermined"]
    route: Literal["automatic", "human_review", "fraud_review"]
    fraud_score: float = Field(ge=0, le=1)
    fraud_risk: Literal["low", "high", "unknown"]
    fraud_signals: list[str]
    eligible_amount_eur: float | None = None
    citations: list[str] = Field(min_length=1)
    contract_clauses: list[str]
    confidence: float = Field(ge=0, le=1)
    needs_human_review: bool
    explanation: str


@dataclass
class Outcome:
    store: EvidenceStore
    decision: Decision | None
    error: str | None = None


def make_evidence(evidence_id, source_type, source_ref, statement, **attributes):
    return Evidence(evidence_id=evidence_id, source_type=source_type, source_ref=source_ref,
                    claim=statement, attributes=attributes)


def retrieve_clauses(path: Path) -> list[Evidence]:
    text = path.read_text(encoding="utf-8-sig")
    headings = list(re.finditer(r"^## Clause (C-\d+) - (.+)$", text, re.M))
    if not headings or len({heading[1] for heading in headings}) != len(headings):
        raise ValueError("Contrat sans clauses lisibles ou avec des identifiants répétés.")
    sections = []
    for index, heading in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        sections.append(f"{heading[2]}\n{text[heading.end():end].strip()}")
    tfidf = TfidfVectorizer(stop_words="english")
    passages = tfidf.fit_transform(sections)
    similarity = tfidf.transform(CONTRACT_QUERIES) @ passages.T
    selected = {
        row.indices[row.data.argmax()] for row in similarity.tocsr()
        if row.nnz
    }
    return [
        make_evidence(f"ev-contract-{headings[index][1].lower()}", "contract",
                      f"{path.name}#{headings[index][1]}", sections[index],
                      clause_id=headings[index][1])
        for index in sorted(selected)
    ]


def assess_risk(incident, document, collision):
    if not collision:
        return Fraud(score=0, signals=[], risk="low", evidence_ids=[])
    if document is None:
        return Fraud(score=0, signals=[], risk="unknown", evidence_ids=[])
    signals = []
    score = Decimal("0")
    if date.fromisoformat(document["date"]) < date.fromisoformat(incident["date"]):
        signals.append("Le devis est daté d'avant le sinistre déclaré.")
        score += Decimal("0.6")
    declared = Decimal(incident["declared_amount"])
    estimate = Decimal(document["amount"])
    if abs(declared - estimate) > max(Decimal("250"), declared * Decimal("0.20")):
        signals.append("L'écart entre les montants du formulaire et du devis dépasse le seuil.")
        score += Decimal("0.4")
    return Fraud(score=float(score), signals=signals,
                 risk="high" if score >= FRAUD_THRESHOLD else "low",
                 evidence_ids=["ev-form-incident", "ev-document-estimate"] if signals else [])


def build_store(claim_path: Path, policy_path: Path, contract_path: Path, claim_id: str | None):
    claim = load_claim(claim_path, claim_id)
    policy = load_policy(policy_path, claim)
    estimate, estimate_path, estimate_issue = load_estimate(claim_path, claim)
    incident_type = claim.incident.type
    if incident_type is None and policy and policy.coverage == "dommages collision":
        if re.search(r"\b(choc|collision)\b", claim.incident.description, re.I):
            incident_type = "collision"
    amount = claim.estimated_amount_eur
    if amount is None:
        amount = claim.incident.estimated_amount_eur
    incident = {"date": claim.incident.date.isoformat(), "kind": incident_type,
                "declared_amount": str(amount) if amount is not None else None}
    evidences = [make_evidence("ev-form-incident", "form", f"{claim_path.name}#{claim.claim_id}",
                              claim.incident.description, **incident)]
    issues = []
    if policy:
        coverage = ["collision_damage"] if policy.coverage == "dommages collision" else policy.coverage
        if isinstance(coverage, str):
            coverage = [coverage]
        verified = bool(policy.effective_from and policy.effective_to)
        active = policy.effective_from <= claim.incident.date <= policy.effective_to if verified else None
        evidences.append(make_evidence(
            "ev-policy-coverage", "contract",
            f"{claim_path.name}#/policy" if claim.policy else f"{policy_path.name}#{policy.policy_id}",
            f"Police {policy.policy_id}, garanties {', '.join(coverage)}.",
            coverage=coverage, active=active, deductible=str(policy.deductible_eur),
            effective_from=str(policy.effective_from) if verified else None,
            effective_to=str(policy.effective_to) if verified else None))
        if not verified:
            issues.append("Période de validité de la police indisponible.")
    else:
        issues.append("Police introuvable dans le registre.")
    document = None
    if estimate:
        document = {"date": estimate.date.isoformat(), "amount": str(estimate.amount_eur)}
        evidences.append(make_evidence(
            "ev-document-estimate", "pdf", f"{estimate_path.name}#Date du devis,Montant total TTC",
            f"Devis {estimate.reference} de {estimate.amount_eur} EUR, daté du {estimate.date}.",
            format="text/plain", reference=estimate.reference, **document))
    elif estimate_issue:
        issues.append(estimate_issue)
    if not incident_type:
        issues.append("Type de sinistre indéterminé.")
    if amount is None:
        issues.append("Montant déclaré manquant.")
    if issues:
        evidences.append(make_evidence("ev-dossier-issues", "form", claim_path.name,
                                      " ".join(issues), issues=issues))
    evidences.extend(retrieve_clauses(contract_path))
    collision = incident_type == "collision"
    fraud = assess_risk(incident, document, collision) if amount is not None else Fraud(
        score=0, signals=[], risk="unknown", evidence_ids=[])
    if incident_type not in {"mechanical_failure", "collision"}:
        fraud = Fraud(score=0, signals=[], risk="unknown", evidence_ids=[])
    status = "inconsistent" if fraud.signals else "ambiguous" if issues else "consistent"
    return EvidenceStore(claim_id=claim.claim_id, evidences=evidences, fraud=fraud,
                         consistency=Consistency(status=status, issues=[*issues, *fraud.signals]))


def arbitrate(store: EvidenceStore) -> Decision:
    evidence = {item.evidence_id: item.attributes for item in store.evidences}
    incident = evidence["ev-form-incident"]
    policy = evidence.get("ev-policy-coverage")
    document = evidence.get("ev-document-estimate")
    amount = None
    facts = ["ev-form-incident"]
    if policy:
        facts.append("ev-policy-coverage")
    decision, route = "undetermined", "human_review"
    confidence = 0.5
    if incident["kind"] == "mechanical_failure" and policy and policy["active"] is not None:
        decision, route, clauses = "not_covered", "automatic", ["C-02"]
        explanation, confidence = "Panne mécanique déclarée sans collision assurée. La clause C-02 exclut ce dommage.", 1
    elif store.fraud.risk == "high":
        route, clauses = "fraud_review", ["C-01", "C-04"]
        facts.extend(store.fraud.evidence_ids)
        explanation = "Vérification des contradictions requise. " + " ".join(store.fraud.signals)
    elif store.consistency.issues:
        clauses = ["C-03"]
        if "ev-dossier-issues" in evidence:
            facts.append("ev-dossier-issues")
        facts.extend(store.fraud.evidence_ids)
        explanation = "Revue humaine. " + " ".join(store.consistency.issues)
    elif incident["kind"] == "collision" and policy and policy["active"] and "collision_damage" in policy["coverage"] and document:
        if store.fraud.signals:
            clauses = ["C-01", "C-04"]
            facts.extend(store.fraud.evidence_ids)
            explanation = "Incohérence de montant à vérifier avant toute décision. " + " ".join(store.fraud.signals)
        else:
            decision, route, clauses = "covered", "automatic", ["C-01", "C-05"]
            confidence = 1
            facts.append("ev-document-estimate")
            amount = max(Decimal("0"), Decimal(document["amount"]) - Decimal(policy["deductible"]))
            explanation = (f"Collision couverte pendant la période de validité. Devis de {document['amount']} EUR, "
                           f"franchise de {policy['deductible']} EUR, montant admissible de {amount} EUR.")
    elif incident["kind"] == "collision" and policy:
        decision, route, clauses = "not_covered", "automatic", ["C-01"]
        confidence = 1
        explanation = "La date ou la garantie de la police ne remplit pas les conditions de couverture collision."
    else:
        clauses = ["C-03"]
        explanation = "Les clauses et les preuves disponibles exigent un examen humain du dossier."
    return Decision(claim_id=store.claim_id, decision=decision, route=route,
                    fraud_score=store.fraud.score, fraud_risk=store.fraud.risk,
                    fraud_signals=store.fraud.signals,
                    eligible_amount_eur=float(amount) if amount is not None else None,
                    citations=list(dict.fromkeys([*facts, *(f"ev-contract-{code.lower()}" for code in clauses)])),
                    contract_clauses=clauses, confidence=confidence,
                    needs_human_review=route != "automatic", explanation=explanation)


def validate_decision(store: EvidenceStore, decision: Decision):
    evidence_by_id = {item.evidence_id: item for item in store.evidences}
    if len(evidence_by_id) != len(store.evidences) or decision.claim_id != store.claim_id:
        raise ValueError("Identité du dossier ou identifiants de preuves incohérents.")
    unknown = set(decision.citations) - evidence_by_id.keys()
    if unknown:
        raise ValueError("Citation inconnue : " + ", ".join(sorted(unknown)))
    cited_clauses = {evidence_by_id[key].attributes.get("clause_id") for key in decision.citations}
    if not set(decision.contract_clauses) <= cited_clauses:
        raise ValueError("Clause sans preuve citée.")


def process(claim_path: Path, policy_path: Path, contract_path: Path, claim_id: str | None) -> Outcome:
    store = build_store(claim_path, policy_path, contract_path, claim_id)
    try:
        decision = arbitrate(store)
        validate_decision(store, decision)
    except ValueError as error:
        return Outcome(store, None, f"Sortie invalide. {error}")
    return Outcome(store, decision)
