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
    PriceEvidence,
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
    PriceKind,
    PricingAlgorithm,
    PricingModelStatus,
    SpecValueType,
)
from .policy import (
    SIMILAR_MAX_RELATIVE_DISTANCE,
    price_age_days,
    price_is_stale,
    similar_distance_allowed,
    similar_substitute_allowed,
)

MIN_OBSERVATIONS_FOR_MODEL = 6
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


def _part_observations(part: Part, observations: list[PriceObservation]) -> list[PriceObservation]:
    """Guard for policy 5: one part's price evidence never sees another part's rows.

    Every caller already filters by part id, so a violation means a bug that would
    silently share prices between part ids. Refuse it loudly instead of pricing
    one part with another part's history.
    """

    foreign = sorted({obs.part_id for obs in observations if obs.part_id != part.part_id})
    if foreign:
        raise ValueError(
            f"가격 실적은 부품별로 격리됩니다: {part.part_id} 계산에 다른 부품 {', '.join(foreign[:3])} "
            "실적이 섞였습니다."
        )
    return observations


def _training_rows(
    part: Part, observations: list[PriceObservation], as_of: date
) -> list[PriceObservation]:
    """The rows a part's price relation may learn from (policies 2, 3, 4, 5).

    * only confirmed observations of this part (a BOM fixed price never gets here);
    * only rows already in force on ``as_of`` — a future 적용일 is not evidence yet;
    * one row per (specification, 적용일): when the value of a dated fact was
      corrected, the correction replaces the value it supersedes.
    """

    newest: dict[tuple[str, date], PriceObservation] = {}
    for obs in observations:
        if obs.state is not ObservationState.ACTIVE:
            continue
        if obs.effective_from > as_of:
            continue
        if obs.currency != part.default_currency or obs.price_unit != part.default_price_unit:
            continue
        key = (spec_fingerprint(obs.spec_values), obs.effective_from)
        current = newest.get(key)
        if current is None or (obs.recorded_at, obs.revision_no) > (
            current.recorded_at,
            current.revision_no,
        ):
            newest[key] = obs
    return sorted(newest.values(), key=lambda obs: (obs.effective_from, obs.recorded_at))


def train_pricer(
    part: Part, observations: list[PriceObservation], *, as_of: date | None = None
) -> TrainedPricer | None:
    """Fit one part's price relation. Returns ``None`` when data cannot support it."""
    as_of = as_of or utcnow().date()
    observations = _part_observations(part, observations)
    usable = _training_rows(part, observations, as_of)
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


def latest_active_observation(
    observations: list[PriceObservation],
    fingerprint: str,
    as_of: date | None,
) -> PriceObservation | None:
    """The confirmed price in force for one specification on ``as_of`` (policy 3).

    Selection is by 적용일: the latest value whose ``effective_from`` has already
    arrived. Two refinements make "latest" mean what the business means:

    * a row that was superseded is out of force as soon as its successor is in
      force — so a *backdated correction* wins over the older value it corrected,
      even though its 적용일 is earlier;
    * a successor whose 적용일 is still in the future does not remove the current
      value — the old price stays in force until the new one starts.

    Nothing expires: there is no ``effective_to`` and an old price keeps being
    used (it is only marked as old).
    """

    as_of = as_of or utcnow().date()
    by_id = {obs.observation_id: obs for obs in observations}
    candidates = [
        obs
        for obs in observations
        if obs.state is ObservationState.ACTIVE
        and spec_fingerprint(obs.spec_values) == fingerprint
        and obs.effective_from <= as_of
    ]
    if not candidates:
        return None

    def successor_in_force(obs: PriceObservation) -> bool:
        if obs.superseded_by is None:
            return False
        successor = by_id.get(obs.superseded_by)
        if successor is None or successor.state is not ObservationState.ACTIVE:
            return False
        return successor.effective_from <= as_of

    in_force = [obs for obs in candidates if not successor_in_force(obs)]
    candidates = in_force or candidates
    candidates.sort(key=lambda obs: (obs.effective_from, obs.recorded_at, obs.revision_no))
    return candidates[-1]


def latest_revision(
    observations: list[PriceObservation], fingerprint: str
) -> PriceObservation | None:
    """The newest revision of one specification, whatever its 적용일 (B-03).

    A revision chain is per (part, specification): the next correction points at
    the newest revision, not at the value that happens to be in force today. This
    keeps ``revision_no`` monotonic even when a price is dated in the future.
    """

    candidates = [
        obs
        for obs in observations
        if obs.state is ObservationState.ACTIVE
        and spec_fingerprint(obs.spec_values) == fingerprint
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda obs: (obs.revision_no, obs.effective_from, obs.recorded_at))
    return candidates[-1]


def nearest_similar(
    part: Part,
    observations: list[PriceObservation],
    spec: dict[str, float | str],
    as_of: date | None,
) -> tuple[PriceObservation | None, float | None]:
    """Nearest in-force observation with identical text/category values.

    Distance is the largest relative numeric difference over the numeric specs
    (0 = same numbers). The caller decides whether such a neighbour may be used:
    the 0.25 tolerance is a sample-world reference, not a field standard.
    """
    as_of = as_of or utcnow().date()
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
        if obs.effective_from > as_of:
            continue
        if obs.currency != part.default_currency or obs.price_unit != part.default_price_unit:
            continue
        other = canonical_spec(obs.spec_values)
        if any(spec.get(key) != other.get(key) for key in discrete_keys):
            continue
        distance = 0.0
        for key in numeric_keys:
            left, right = spec.get(key), other.get(key)
            if not isinstance(left, float) or not isinstance(right, float):
                continue
            scale = max(abs(left), abs(right), 1e-9)
            if scale <= 1e-9:
                continue
            distance = max(distance, abs(left - right) / scale)
        if best is None or distance < best[0]:
            best = (distance, obs)
    if best is None:
        return None, None
    return best[1], best[0]


# ---------------------------------------------------------------------------
# quote
# ---------------------------------------------------------------------------


def _blocked_quote(
    part: Part,
    spec: dict[str, float | str],
    *,
    as_of: date,
    currency: str,
    price_unit: str,
    issues: list[IssueCode],
    notes: list[str],
    sample_count: int = 0,
) -> PriceQuote:
    """A price the engine refuses to produce, with its reason attached."""

    issues = list(dict.fromkeys(issues))
    note = notes[0] if notes else "가격을 만들 수 있는 근거가 없습니다."
    return PriceQuote(
        part_id=part.part_id,
        spec_values=spec,
        basis=PriceBasis.NEEDS_REVIEW,
        currency=currency,
        price_unit=price_unit,
        sample_count=sample_count,
        issues=tuple(issues),
        notes=tuple(notes) or (note,),
        evidence=PriceEvidence(
            basis=PriceBasis.NEEDS_REVIEW,
            kind=PriceKind.NONE,
            as_of=as_of,
            note=note,
        ),
        computed_at=utcnow(),
    )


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
    """Answer one part+specification price query with its basis and evidence.

    Priority (WO-R2-B01-0002 §2): confirmed observation in force → learned model →
    verified simple substitute → 확인 필요. Every answer carries a
    :class:`PriceEvidence`; a refusal carries the reason it was refused.
    """
    spec = validate_spec(part, spec_values)
    observations = _part_observations(part, observations)
    as_of = as_of or utcnow().date()
    currency = currency or part.default_currency
    price_unit = price_unit or part.default_price_unit

    # policies 1 and 2 — no currency and no unit conversion, ever
    if currency != part.default_currency or price_unit != part.default_price_unit:
        mismatched = (
            IssueCode.CURRENCY_MISMATCH
            if currency != part.default_currency
            else IssueCode.UNIT_MISMATCH
        )
        reason = (
            f"통화 불일치: 이 부품의 기준 통화는 {part.default_currency}, 요청은 {currency}. "
            "환산 규칙이 없어 더하지 않고 계산을 막았습니다."
            if mismatched is IssueCode.CURRENCY_MISMATCH
            else f"단위 불일치: 이 부품의 기준 단가 단위는 {part.default_price_unit}, 요청은 {price_unit}. "
            "환산 규칙이 없어 계산을 막았습니다."
        )
        return _blocked_quote(
            part,
            spec,
            as_of=as_of,
            currency=currency,
            price_unit=price_unit,
            issues=[mismatched],
            notes=[reason],
        )

    fingerprint = spec_fingerprint(spec)
    exact = latest_active_observation(observations, fingerprint, as_of)
    if exact is not None:
        age = price_age_days(exact.effective_from, as_of)
        stale = price_is_stale(age)
        note = (
            f"적용일 {exact.effective_from.isoformat()} · {exact.source.value} 출처 확정가"
            + (f" · {age}일 경과(오래된 가격, 만료 없음)" if stale else "")
        )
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
            notes=(note,),
            evidence=PriceEvidence(
                basis=PriceBasis.CONFIRMED,
                kind=PriceKind.CONFIRMED,
                as_of=as_of,
                observation_id=exact.observation_id,
                effective_from=exact.effective_from,
                source=exact.source,
                source_ref=exact.source_ref,
                revision_no=exact.revision_no,
                age_days=age,
                stale=stale,
                note=note,
            ),
            computed_at=utcnow(),
        )

    issues: list[IssueCode] = []
    notes: list[str] = []

    if pricer is None:
        pricer = train_pricer(part, observations, as_of=as_of)
    if pricer is not None:
        builder = pricer.quote(spec, issues)
        if builder.unit_price is not None:
            note = (
                "같은 사양의 확정 가격이 없어 이 부품의 학습된 가격 관계로 추정했습니다 "
                f"(학습 표본 {pricer.model.metrics.n_observations}건)."
            )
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
                notes=(note,),
                evidence=PriceEvidence(
                    basis=PriceBasis.ESTIMATED_MODEL,
                    kind=PriceKind.ESTIMATED,
                    as_of=as_of,
                    model_id=builder.model_id,
                    model_trained_at=pricer.model.trained_at,
                    training_observations=pricer.model.metrics.n_observations,
                    note=note,
                ),
                computed_at=utcnow(),
            )

    # policy 6 — the 0.25 neighbour tolerance is a sample-world reference only
    similar, distance = nearest_similar(part, observations, spec, as_of)
    if similar is not None and similar_distance_allowed(distance):
        if not similar_substitute_allowed(part):
            issues.append(IssueCode.SIMILAR_NEEDS_APPROVAL)
            notes.append(
                f"가장 가까운 확정 사양과 상대 차이 {distance:.0%}이지만, 유사 사양 대체는 검증된 업무 "
                "허용 오차가 없어 적용하지 않았습니다(0.25는 합성 시험용 참고값입니다)."
            )
        else:
            note = (
                "학습 모델을 만들 수 없어 가장 가까운 확정 사양 가격을 참고했습니다 "
                f"(상대 차이 {distance:.0%}, 합성 시험용 참고 임계 {SIMILAR_MAX_RELATIVE_DISTANCE})."
            )
            return PriceQuote(
                part_id=part.part_id,
                spec_values=spec,
                basis=PriceBasis.ESTIMATED_SIMILAR,
                unit_price=similar.unit_price,
                currency=similar.currency,
                price_unit=similar.price_unit,
                sample_count=1,
                confidence=round(max(0.1, 0.6 * (1.0 - distance / SIMILAR_MAX_RELATIVE_DISTANCE)), 4),
                notes=(note,),
                evidence=PriceEvidence(
                    basis=PriceBasis.ESTIMATED_SIMILAR,
                    kind=PriceKind.ESTIMATED,
                    as_of=as_of,
                    effective_from=similar.effective_from,
                    similar_distance=round(distance, 6),
                    note=note,
                ),
                computed_at=utcnow(),
            )

    if not issues:
        active_count = sum(1 for obs in observations if obs.state is ObservationState.ACTIVE)
        issues.append(
            IssueCode.INSUFFICIENT_DATA
            if active_count < MIN_OBSERVATIONS_FOR_MODEL
            else IssueCode.OUT_OF_DOMAIN
        )
    notes.append("확정 가격도, 신뢰할 수 있는 추정 근거도 없어 가격을 만들지 않았습니다.")
    return _blocked_quote(
        part,
        spec,
        as_of=as_of,
        currency=currency,
        price_unit=price_unit,
        issues=issues,
        notes=notes,
        sample_count=sum(1 for obs in observations if obs.state is ObservationState.ACTIVE),
    )
