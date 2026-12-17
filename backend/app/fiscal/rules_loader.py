"""Loads the versioned rules files. Rates live in `rules/*.yaml`, never in code."""

import itertools
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from app.fiscal.money import to_decimal

RULES_DIR = Path(__file__).parent / "rules"


class RuleError(Exception):
    """A rule cannot be applied. `code` is stable; `message` may be shown to the user."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(code)
        self.code = code
        self.message = message


class RuleSource(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    document: str
    edition: int
    article: str
    page: int

    def label(self) -> str:
        return f"{self.document} {self.edition}, article {self.article}, p. {self.page}"


class VatRatesRule(BaseModel):
    """The set of VAT rates in force during a period."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    kind: Literal["vat_rates"]
    description: str
    rates_percent: tuple[Decimal, ...]
    effective_from: date
    effective_to: date | None
    source: RuleSource
    note: str | None = None
    verified: bool
    verified_by: str | None
    verified_on: date | None

    @field_validator("rates_percent", mode="before")
    @classmethod
    def _quoted_rates(cls, value: Any) -> Any:
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError("rates must be quoted strings, so that they never pass through binary")
        return tuple(to_decimal(v) for v in value)

    @model_validator(mode="after")
    def _verification_is_signed(self) -> Self:
        if self.verified and not (self.verified_by and self.verified_on):
            raise ValueError(f"{self.id}: verified rules need verified_by and verified_on")
        return self

    def covers(self, day: date) -> bool:
        return self.effective_from <= day and (
            self.effective_to is None or day <= self.effective_to
        )


@dataclass(frozen=True)
class FiscalRules:
    vat_rates: tuple[VatRatesRule, ...]
    allow_unverified: bool

    def vat_rates_on(self, day: date) -> VatRatesRule:
        for rule in self.vat_rates:
            if rule.covers(day):
                if not rule.verified and not self.allow_unverified:
                    raise RuleError(
                        "rule_unverified",
                        f"La règle {rule.id} n'a pas encore été vérifiée par une personne ; "
                        "le calcul est désactivé dans cet environnement.",
                    )
                return rule
        raise RuleError(
            "no_rule_for_date",
            f"Aucune règle de taux de TVA n'est chargée pour la date du {day.isoformat()}. "
            f"Périodes couvertes : {self._periods()}.",
        )

    def _periods(self) -> str:
        return (
            "; ".join(
                f"{r.effective_from.isoformat()} → "
                f"{r.effective_to.isoformat() if r.effective_to else 'en vigueur'}"
                for r in self.vat_rates
            )
            or "aucune"
        )


def load_rules(allow_unverified: bool, directory: Path = RULES_DIR) -> FiscalRules:
    rules: list[VatRatesRule] = []
    for path in sorted(directory.glob("*.yaml")):
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        rules.extend(VatRatesRule.model_validate(entry) for entry in document["rules"])
    rules.sort(key=lambda r: r.effective_from)
    for previous, current in itertools.pairwise(rules):
        if previous.covers(current.effective_from):
            raise ValueError(f"rules {previous.id} and {current.id} overlap")
    return FiscalRules(tuple(rules), allow_unverified)
