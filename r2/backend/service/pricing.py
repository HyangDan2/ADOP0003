"""R2 B0.1 — reference pricing service (Gate A prototype).

One engine, N parts: the same code fits an independent linear/ridge relation
``Price = f(spec A, spec B, ...)`` per part and answers a price query with an
explicit basis. Nothing here is exposed to the user as a statistical setting.

This is the Gate A *reference* implementation used by the four-screen prototype
and by the contract tests. It is deliberately small; Gate B keeps the contract
and replaces the internals with the product pricing engine (reusing the verified
R1.0 regression core). It never invents a price: when evidence is missing the
answer is ``NEEDS_REVIEW`` with an issue code (WO-R2-B01-0002 §2, AC-14).
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

import numpy as np

from ..core.contracts.entities import (
    ModelMetrics,
    Part,
    PriceObservation,
    PriceQuote,
    PricingModel,
    SpecDefinition,
    SpecValue,
)
from ..core.contracts.enums import (
    IssueCode,
    ObservationState,
    PriceBasis,
    PricingAlgorithm,
    PricingModelStatus,
    SpecValueType,
)

MIN_OBSERVATIONS_FOR_MODEL = 6
SIMILAR_MAX_RELATIVE_DISTANCE = 0.25
RIDGE_ALPHA = 1e-6


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def canonical_spec(spec_values: dict[str, SpecValue]) -> dict[str, float | str]:
    """Normalise spec values so 100, 100.0 and "100" are not three records."""
    out: dict[str, float | str] = {}
    for key, value in spec_values.items():
        if isinstance(value, bool):
            raise ValueError(f"spec '{key}' cannot be boolean")
        if isinstance(value, (int, float)):
            out[key] = round(float(value), 6)
        else:
            text = value.strip()
            if not text:
                raise ValueError(f"spec '{key}' must not be blank")
            out[key] = text
    return out


def spec_fingerprint(spec_values: dict[str, SpecValue]) -> str:
    payload = json.dumps(canonical_spec(spec_values), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


# ---------------------------------------------------------------------------
# specification validation against the part's own dynamic schema
# ---------------------------------------------------------------------------


def validate_spec(part: Part, spec_values: dict[str, SpecValue]) -> dict[str, float | str]:
    """Return the canonical spec, or raise ``ValueError`` with a field message."""
    definitions = {spec.key: spec for spec in part.spec_definitions}
    unknown = [key for key in spec_values if key not in definitions]
    if unknown:
        raise ValueError(f"unknown spec key(s): {', '.join(sorted(unknown))}")
    canonical = canonical_spec(spec_values)
    missing = [spec.key for spec in part.spec_definitions if spec.required and spec.key not in canonical]
    if missing:
        raise ValueError(f"missing required spec key(s): {', '.join(missing)}")
    for key, value in canonical.items():
        _check_value(definitions[key], value)
    return canonical


def _check_value(definition: SpecDefinition, value: float | str) -> None:
    kind = definition.value_type
    if kind in (SpecValueType.NUMBER, SpecValueType.INTEGER):
        if not isinstance(value, float):
            raise ValueError(f"spec '{definition.key}' needs a number")
        if kind is SpecValueType.INTEGER and abs(value - round(value)) > 1e-9:
            raise ValueError(f"spec '{definition.key}' needs an integer")
        if definition.min_value is not None and value < definition.min_value:
            raise ValueError(f"spec '{definition.key}' is below {definition.min_value}")
        if definition.max_value is not None and value > definition.max_value:
            raise ValueError(f"spec '{definition.key}' is above {definition.max_value}")
    else:
        if not isinstance(value, str):
            raise ValueError(f"spec '{definition.key}' needs text")
        if kind is SpecValueType.CATEGORY and value not in definition.options:
            raise ValueError(
                f"spec '{definition.key}' must be one of: {', '.join(definition.options)}"
            )


# ---------------------------------------------------------------------------
# per-part feature layout and model
# ---------------------------------------------------------------------------


@dataclass
class NumericFeature:
    key: str
    mean: float
    std: float
    min_value: float
    max_value: float


@dataclass
class CategoricalFeature:
    key: str
    options: tuple[str, ...]  # reference level first, kept for domain checks
    levels: tuple[str, ...]  # one-hot levels (reference excluded)


@dataclass
class FeatureLayout:
    numeric: list[NumericFeature] = field(default_factory=list)
    categorical: list[CategoricalFeature] = field(default_factory=list)
    text_keys: tuple[str, ...] = ()

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(f.key for f in self.numeric) + tuple(f.key for f in self.categorical)

    @property
    def width(self) -> int:
        return len(self.numeric) + sum(len(f.levels) for f in self.categorical)

    def encode(self, spec: dict[str, float | str]) -> np.ndarray | None:
        """Encode one spec row; ``None`` means the row is outside the domain."""
        row: list[float] = []
        for feature in self.numeric:
            value = spec.get(feature.key)
            if not isinstance(value, float):
                return None
            if value < feature.min_value - 1e-9 or value > feature.max_value + 1e-9:
                return None
            row.append((value - feature.mean) / feature.std if feature.std > 0 else 0.0)
        for feature in self.categorical:
            value = spec.get(feature.key)
            if not isinstance(value, str) or value not in feature.options:
                return None
            for level in feature.levels:
                row.append(1.0 if value == level else 0.0)
        return np.asarray(row, dtype=float)


def build_layout(part: Part, observations: list[PriceObservation]) -> FeatureLayout:
    """Feature layout is a pure function of the part schema + training rows."""
    layout = FeatureLayout()
    canonical_rows = [canonical_spec(obs.spec_values) for obs in observations]
    for definition in sorted(part.spec_definitions, key=lambda spec: spec.sort_order):
        key = definition.key
        if definition.value_type in (SpecValueType.NUMBER, SpecValueType.INTEGER):
            values = [row[key] for row in canonical_rows if isinstance(row.get(key), float)]
            if len(values) < 2:
                continue
            array = np.asarray(values, dtype=float)
            std = float(array.std(ddof=0))
            layout.numeric.append(
                NumericFeature(
                    key=key,
                    mean=float(array.mean()),
                    std=std,
                    min_value=float(array.min()),
                    max_value=float(array.max()),
                )
            )
        elif definition.value_type is SpecValueType.CATEGORY:
            seen: list[str] = []
            for row in canonical_rows:
                value = row.get(key)
                if isinstance(value, str) and value not in seen:
                    seen.append(value)
            ordered = [option for option in definition.options if option in seen]
            if len(ordered) < 2:
                continue
            layout.categorical.append(
                CategoricalFeature(key=key, options=tuple(ordered), levels=tuple(ordered[1:]))
            )
        else:  # TEXT: kept for domain identity only, not encoded
            layout.text_keys = (*layout.text_keys, key)
    return layout


@dataclass
class TrainedPricer:
    part: Part
    layout: FeatureLayout
    weights: np.ndarray
    intercept: float
    model: PricingModel
    mean_price: float
    min_price: float
    max_price: float
    observations: list[PriceObservation]

    def predict(self, spec: dict[str, float | str]) -> tuple[float | None, IssueCode | None]:
        for key in self.layout.text_keys:
            seen = {canonical_spec(obs.spec_values).get(key) for obs in self.observations}
            if spec.get(key) not in seen:
                return None, IssueCode.OUT_OF_DOMAIN
        row = self.layout.encode(spec)
        if row is None:
            return None, IssueCode.OUT_OF_DOMAIN
        value = float(row @ self.weights + self.intercept)
        if not math.isfinite(value) or value <= 0:
            return None, IssueCode.INSUFFICIENT_DATA
        if value < self.min_price * 0.2 or value > self.max_price * 5.0:
            # an estimate this far outside the observed price range is not evidence
            return None, IssueCode.INSUFFICIENT_DATA
        return round(value, 4), None

    def quote(self, spec: dict[str, float | str], issues: list[IssueCode]) -> PriceQuoteBuilder:
        value, issue = self.predict(spec)
        if issue is not None:
            issues.append(issue)
            return PriceQuoteBuilder(unit_price=None)
        spread = (self.max_price - self.min_price) / self.mean_price if self.mean_price else 1.0
        confidence = max(0.05, min(0.95, 1.0 - min(1.0, (self.model.metrics.rmse or 0.0) / (self.mean_price or 1.0) * 2 + spread * 0.1)))
        return PriceQuoteBuilder(unit_price=value, model_id=self.model.model_id, confidence=round(confidence, 4))


@dataclass
class PriceQuoteBuilder:
    unit_price: float | None = None
    model_id: str | None = None
    confidence: float | None = None


def train_pricer(part: Part, observations: list[PriceObservation], *, as_of: date | None = None) -> TrainedPricer | None:
    """Fit one part's price relation. Returns ``None`` when data cannot support it."""
    usable = [
        obs
        for obs in observations
        if obs.state is ObservationState.ACTIVE
        and (as_of is None or obs.effective_from <= as_of)
        and obs.currency == part.default_currency
        and obs.price_unit == part.default_price_unit
    ]
    if len(usable) < MIN_OBSERVATIONS_FOR_MODEL:
        return None
    layout = build_layout(part, usable)
    if layout.width == 0:
        return None
    rows = []
    targets = []
    for obs in usable:
        encoded = layout.encode(canonical_spec(obs.spec_values))
        if encoded is None:
            continue
        rows.append(encoded)
        targets.append(obs.unit_price)
    if len(rows) < MIN_OBSERVATIONS_FOR_MODEL or len(rows) <= layout.width + 1:
        return None
    X = np.vstack(rows)
    y = np.asarray(targets, dtype=float)
    # ridge on standardised numeric columns; the constant is handled by an intercept
    gram = X.T @ X + RIDGE_ALPHA * np.eye(X.shape[1])
    weights = np.linalg.solve(gram, X.T @ y)
    intercept = float(y.mean())
    fitted = X @ weights + intercept
    residual = y - fitted
    rmse = float(np.sqrt(np.mean(residual**2)))
    mae = float(np.mean(np.abs(residual)))
    denom = float(np.sum((y - y.mean()) ** 2))
    r2 = float(1.0 - float(np.sum(residual**2)) / denom) if denom > 0 else None
    algorithm = PricingAlgorithm.LINEAR if X.shape[1] <= 4 else PricingAlgorithm.RIDGE
    model = PricingModel(
        model_id=f"PM-{part.part_id[:18]}-v1",
        part_id=part.part_id,
        algorithm=algorithm,
        feature_keys=layout.keys,
        coefficients={key: float(weight) for key, weight in zip(layout.keys, weights)},
        intercept=intercept,
        metrics=ModelMetrics(
            n_observations=len(usable),
            n_features=layout.width,
            rmse=round(rmse, 6),
            mae=round(mae, 6),
            r2=round(r2, 6) if r2 is not None else None,
            holdout_n=0,
            baseline_rmse=round(float(y.std(ddof=0)), 6),
        ),
        trained_at=utcnow(),
        status=PricingModelStatus.ACTIVE,
        training_fingerprint=hashlib.sha256(
            "|".join(sorted(obs.observation_id for obs in usable)).encode("utf-8")
        ).hexdigest()[:32],
    )
    return TrainedPricer(
        part=part,
        layout=layout,
        weights=weights,
        intercept=intercept,
        model=model,
        mean_price=float(y.mean()),
        min_price=float(y.min()),
        max_price=float(y.max()),
        observations=usable,
    )


# ---------------------------------------------------------------------------
# exact match and simple substitute
# ---------------------------------------------------------------------------


def latest_active_observation(observations: list[PriceObservation], fingerprint: str, as_of: date | None) -> PriceObservation | None:
    candidates = [
        obs
        for obs in observations
        if obs.state is ObservationState.ACTIVE
        and spec_fingerprint(obs.spec_values) == fingerprint
        and (as_of is None or obs.effective_from <= as_of)
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda obs: (obs.effective_from, obs.recorded_at, obs.revision_no))
    return candidates[-1]


def nearest_similar(
    part: Part,
    observations: list[PriceObservation],
    spec: dict[str, float | str],
    as_of: date | None,
) -> tuple[PriceObservation | None, float | None]:
    """Nearest active observation with identical text/category values.

    Only a *close* neighbour (relative numeric distance <= 0.25) is accepted as a
    simple substitute; otherwise the answer stays ``NEEDS_REVIEW``.
    """
    numeric_keys = [
        definition.key
        for definition in part.spec_definitions
        if definition.value_type in (SpecValueType.NUMBER, SpecValueType.INTEGER)
    ]
    discrete_keys = [
        definition.key
        for definition in part.spec_definitions
        if definition.value_type in (SpecValueType.CATEGORY, SpecValueType.TEXT)
    ]
    best: tuple[float, PriceObservation] | None = None
    for obs in observations:
        if obs.state is not ObservationState.ACTIVE:
            continue
        if as_of is not None and obs.effective_from > as_of:
            continue
        other = canonical_spec(obs.spec_values)
        if any(spec.get(key) != other.get(key) for key in discrete_keys):
            continue
        distance = 0.0
        comparable = True
        for key in numeric_keys:
            left, right = spec.get(key), other.get(key)
            if not isinstance(left, float) or not isinstance(right, float):
                continue
            scale = max(abs(left), abs(right), 1e-9)
            if scale <= 1e-9:
                continue
            distance = max(distance, abs(left - right) / scale)
        if not comparable:
            continue
        if best is None or distance < best[0]:
            best = (distance, obs)
    if best is None:
        return None, None
    return best[1], best[0]


# ---------------------------------------------------------------------------
# quote
# ---------------------------------------------------------------------------


def make_quote(
    part: Part,
    observations: list[PriceObservation],
    spec_values: dict[str, SpecValue],
    *,
    as_of: date | None = None,
    pricer: TrainedPricer | None = None,
    currency: str | None = None,
    price_unit: str | None = None,
) -> PriceQuote:
    spec = validate_spec(part, spec_values)
    currency = currency or part.default_currency
    price_unit = price_unit or part.default_price_unit
    issues: list[IssueCode] = []
    notes: list[str] = []

    if currency != part.default_currency or price_unit != part.default_price_unit:
        issues.append(IssueCode.CURRENCY_MISMATCH if currency != part.default_currency else IssueCode.UNIT_MISMATCH)
        return PriceQuote(
            part_id=part.part_id,
            spec_values=spec,
            basis=PriceBasis.NEEDS_REVIEW,
            currency=currency,
            price_unit=price_unit,
            issues=tuple(issues),
            notes=("표준 통화·단위와 다릅니다. 환산 규칙이 없어 계산하지 않습니다.",),
            computed_at=utcnow(),
        )

    fingerprint = spec_fingerprint(spec)
    exact = latest_active_observation(observations, fingerprint, as_of)
    if exact is not None:
        return PriceQuote(
            part_id=part.part_id,
            spec_values=spec,
            basis=PriceBasis.CONFIRMED,
            unit_price=exact.unit_price,
            currency=exact.currency,
            price_unit=exact.price_unit,
            source_observation_id=exact.observation_id,
            sample_count=sum(
                1
                for obs in observations
                if obs.state is ObservationState.ACTIVE
                and spec_fingerprint(obs.spec_values) == fingerprint
            ),
            confidence=1.0,
            computed_at=utcnow(),
        )

    if pricer is None:
        pricer = train_pricer(part, observations, as_of=as_of)
    if pricer is not None:
        builder = pricer.quote(spec, issues)
        if builder.unit_price is not None:
            return PriceQuote(
                part_id=part.part_id,
                spec_values=spec,
                basis=PriceBasis.ESTIMATED_MODEL,
                unit_price=builder.unit_price,
                currency=currency,
                price_unit=price_unit,
                model_id=builder.model_id,
                sample_count=pricer.model.metrics.n_observations,
                confidence=builder.confidence,
                notes=("같은 사양의 확정 가격이 없어 이 부품의 학습된 가격 관계로 추정했습니다.",),
                computed_at=utcnow(),
            )

    similar, distance = nearest_similar(part, observations, spec, as_of)
    if similar is not None and distance is not None and distance <= SIMILAR_MAX_RELATIVE_DISTANCE:
        return PriceQuote(
            part_id=part.part_id,
            spec_values=spec,
            basis=PriceBasis.ESTIMATED_SIMILAR,
            unit_price=similar.unit_price,
            currency=similar.currency,
            price_unit=similar.price_unit,
            sample_count=1,
            confidence=round(max(0.1, 0.6 * (1.0 - distance / SIMILAR_MAX_RELATIVE_DISTANCE)), 4),
            notes=(
                "학습 모델을 만들 수 없어 가장 가까운 확정 사양 가격을 참고했습니다 "
                f"(상대 차이 {distance:.0%}).",
            ),
            computed_at=utcnow(),
        )

    if not issues:
        issues.append(IssueCode.INSUFFICIENT_DATA if len(observations) < MIN_OBSERVATIONS_FOR_MODEL else IssueCode.OUT_OF_DOMAIN)
    notes.append("확정 가격도, 신뢰할 수 있는 추정 근거도 없어 가격을 만들지 않았습니다.")
    return PriceQuote(
        part_id=part.part_id,
        spec_values=spec,
        basis=PriceBasis.NEEDS_REVIEW,
        currency=currency,
        price_unit=price_unit,
        sample_count=sum(1 for obs in observations if obs.state is ObservationState.ACTIVE),
        issues=tuple(dict.fromkeys(issues)),
        notes=tuple(notes),
        computed_at=utcnow(),
    )
