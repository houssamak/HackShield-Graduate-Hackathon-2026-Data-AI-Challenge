"""Chargement des formulaires, des polices et des devis texte."""

import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

Money = Annotated[Decimal, Field(ge=0, decimal_places=2, allow_inf_nan=False)]
NonEmpty = Annotated[str, Field(min_length=1)]


class Incident(BaseModel):
    date: date
    type: NonEmpty | None = None
    description: NonEmpty
    estimated_amount_eur: Money | None = None


class Attachment(BaseModel):
    path: NonEmpty


class Policy(BaseModel):
    policy_id: NonEmpty
    effective_from: date | None = None
    effective_to: date | None = None
    coverage: list[NonEmpty] | NonEmpty
    deductible_eur: Money

    @model_validator(mode="after")
    def check_period(self):
        if self.effective_from and self.effective_to and self.effective_from > self.effective_to:
            raise ValueError("La période de la police est inversée.")
        return self


class Claim(BaseModel):
    claim_id: NonEmpty
    domain: Literal["auto"] = "auto"
    policy_id: NonEmpty | None = None
    policy: Policy | None = None
    incident: Incident
    estimated_amount_eur: Money | None = None
    attachments: list[NonEmpty | Attachment] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_policy_id(self):
        if not self.policy_id and not self.policy:
            raise ValueError("La référence de la police est requise.")
        if self.policy_id and self.policy and self.policy_id != self.policy.policy_id:
            raise ValueError("Le formulaire contient deux références de police différentes.")
        return self


class Estimate(BaseModel):
    reference: NonEmpty
    date: date
    amount_eur: Money


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"), parse_float=Decimal)


def load_claim(path: Path, claim_id: str | None) -> Claim:
    raw = read_json(path)
    if isinstance(raw, list):
        matches = [item for item in raw if isinstance(item, dict) and item.get("claim_id") == claim_id]
        if len(matches) != 1:
            raise ValueError("Le fichier doit contenir exactement un dossier pour l'identifiant demandé.")
        raw = matches[0]
    claim = Claim.model_validate(raw)
    if claim_id is not None and claim.claim_id != claim_id:
        raise ValueError("L'identifiant demandé diffère de celui du formulaire.")
    return claim


def load_policy(path: Path, claim: Claim) -> Policy | None:
    if claim.policy is not None:
        return claim.policy
    policies = read_json(path)
    if not isinstance(policies, list):
        raise ValueError("Le registre de polices doit contenir une liste.")
    matches = [item for item in policies if isinstance(item, dict) and item.get("policy_id") == claim.policy_id]
    if len(matches) > 1:
        raise ValueError("La police est définie plusieurs fois dans le registre.")
    return Policy.model_validate(matches[0]) if matches else None


def load_estimate(path: Path, claim: Claim) -> tuple[Estimate | None, Path | None, str | None]:
    references = [item if isinstance(item, str) else item.path for item in claim.attachments]
    documents = [path.parent / item for item in references if Path(item).suffix.lower() == ".txt"]
    if len(documents) != 1:
        issue = "Devis texte manquant." if not documents else "Plusieurs devis texte référencés."
        return None, None, issue
    document = documents[0]
    try:
        text = document.read_text(encoding="utf-8-sig")
        fields = {}
        for key, label in (("reference", r"R[ée]f[ée]rence"), ("date", "Date du devis"),
                           ("amount_eur", "Montant total TTC")):
            matches = re.findall(rf"^[^\S\r\n]*{label} *: *([^\r\n]+)$", text, re.I | re.M)
            if len(matches) != 1:
                raise ValueError(f"Champ {label} absent ou ambigu.")
            fields[key] = matches[0].strip()
        amount = re.fullmatch(r"(\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d{1,2})?)\s*(?:EUR|€)",
                              fields["amount_eur"], re.I)
        if amount is None:
            raise ValueError("Montant TTC en euros illisible.")
        fields["amount_eur"] = re.sub(r"\s+", "", amount[1]).replace(",", ".")
        return Estimate.model_validate(fields), document, None
    except FileNotFoundError:
        return None, document, "Fichier de devis manquant."
    except (OSError, ValueError) as error:
        return None, document, f"Devis inexploitable. {error}"
