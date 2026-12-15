"""R2 B0.1 — pricing policy register (Gate B, WO-R2-B01-0002).

The Acting PO fixed six behaviours for B0.1 in ``PO-GATE_A-PASS-20261215-001``
(“미결 정책 6건”). Gate A only described them in a document; this module makes
each one a named decision that the pricing and costing services actually
enforce, so a reviewer can read the decision, its enforcement point and the test
that pins it in one place.

Nothing here is a user setting. The register is internal: no screen lets a user
choose a conversion rule, an expiry rule, a provenance rule or a similarity
tolerance (WO-R2-B01-0003 §4, AC-11).

Policy summary (verbatim from the PO order):

1. 통화 환산 없음 — 다른 통화는 섞어 더하지 말고 사유와 함께 차단.
2. 단위 자동 환산 없음 — 동일 단위만 계산하고 불일치는 확인 필요.
3. 적용일에 도달한 유효 실적 중 최신값 사용 — 만료 정책은 추가하지 말고
   적용일과 오래된 가격 표시를 유지.
4. 고정 단가는 명시 입력·출처 표기된 BOM 라인에만 적용 — 별도 승인/만료
   체계 신규 개발 없음, 확정 실적·학습 데이터에 섞지 않음.
5. 가격 실적과 학습은 부품 ID별 격리 — 같은 부품 ID를 쓰는 모델은 재계산하되
   다른 부품 ID 간 가격 공유 없음.
6. 유사 사양 0.25는 합성 시험용 참고값 — 실사용에서는 검증된 근거가 없으면
   무조건 확인 필요, 임계 확대·임의 가격 생성 금지.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from ..core.contracts.entities import BomLine, Part
from ..core.contracts.enums import PriceSource, RecordOrigin

#: Nearest-neighbour tolerance used when a part has too few observations to learn
#: a relation. **Synthetic reference only** — it is the value the sample dataset
#: was designed around, not a field tolerance. Never widen it silently and never
#: let it produce a price outside the sample world (policy 6).
SIMILAR_MAX_RELATIVE_DISTANCE = 0.25
SIMILAR_DISTANCE_IS_SYNTHETIC_REFERENCE = True

#: A confirmed price older than this stays in force (policy 3 has no expiry) but
#: is marked as old so the screens can say so (dashboard “갱신이 필요한 부품”).
STALE_PRICE_DAYS = 270

#: Where the provenance of a BOM fixed price may come from. A price typed on a
#: line of a synthetic dataset is attributed to that dataset (``sample``); any
#: other line must carry its own source text (policy 4).
SAMPLE_FIXED_PRICE_SOURCE = PriceSource.SAMPLE.value


@dataclass(frozen=True)
class PricingPolicy:
    """One decided behaviour: what it is, where it is enforced, how it is pinned."""

    code: str
    title: str
    decision: str
    enforcement: str
    test: str


POLICY_REGISTER: tuple[PricingPolicy, ...] = (
    PricingPolicy(
        code="P-01-currency-no-conversion",
        title="통화 환산 없음",
        decision=(
            "서로 다른 통화의 단가는 더하지 않는다. 부품 기준 통화와 다른 입력은 등록 단계에서 "
            "거부(422)하고, BOM 라인에서는 그 라인만 currency_mismatch로 막으며 총액은 null이다."
        ),
        enforcement="pricing.make_quote / costing.compute_material_cost / engine._build_observation",
        test="tests/r2/test_pricing_policy.py::test_policy_01_a_foreign_currency_is_blocked_not_added",
    ),
    PricingPolicy(
        code="P-02-unit-no-conversion",
        title="단위 자동 환산 없음",
        decision=(
            "수량 단위가 부품 단가 단위와 같을 때만 곱한다. 다르면 환산하지 않고 "
            "unit_mismatch로 확인 필요로 남긴다."
        ),
        enforcement="pricing.make_quote / costing.compute_material_cost / engine._validate_line_input",
        test="tests/r2/test_pricing_policy.py::test_policy_02_a_different_unit_is_never_converted",
    ),
    PricingPolicy(
        code="P-03-latest-effective-observation",
        title="적용일 도달 유효 실적 중 최신값",
        decision=(
            "계산 기준일(as_of)에 이미 효력이 발생한 확정 실적 중 가장 최근 값을 쓴다. "
            "미래 적용일 실적은 그 날짜 전 계산에 쓰지 않는다. 만료 필드는 만들지 않으며, "
            "적용일과 경과일·오래된 가격 표시는 그대로 남긴다."
        ),
        enforcement="pricing.latest_active_observation / pricing.train_pricer / engine.spec_price_table",
        test="tests/r2/test_pricing_policy.py::test_policy_03_only_observations_effective_by_the_calculation_date_apply",
    ),
    PricingPolicy(
        code="P-04-fixed-price-provenance",
        title="고정 단가는 출처가 표기된 BOM 라인에만",
        decision=(
            "BOM에 명시 입력한 고정 단가는 그 라인에만 적용하고, 출처가 표기되지 않은 라인에는 "
            "적용하지 않는다(합성 데이터 라인은 데이터 출처로 인정). 승인·만료 체계는 만들지 않고, "
            "고정 단가는 확정 실적·학습 데이터에 넣지 않는다."
        ),
        enforcement="policy.fixed_price_source / costing.compute_material_cost / engine._apply_observation",
        test="tests/r2/test_pricing_policy.py::test_policy_04_a_fixed_price_needs_provenance_and_stays_out_of_learning",
    ),
    PricingPolicy(
        code="P-05-part-level-isolation",
        title="부품 ID별 격리",
        decision=(
            "가격 실적·학습 계수는 부품 ID별로만 존재한다. 한 부품의 실적 추가는 그 부품을 쓰는 "
            "제품 모델만 재계산하고, 다른 부품의 모델·계수·견적은 바뀌지 않는다."
        ),
        enforcement="pricing.train_pricer / engine._retrain / engine.products_using / engine._recalculate",
        test="tests/r2/test_pricing_policy.py::test_policy_05_price_evidence_never_crosses_part_ids",
    ),
    PricingPolicy(
        code="P-06-similar-needs-evidence",
        title="유사 사양은 검증된 근거가 있을 때만",
        decision=(
            "상대거리 0.25는 합성 시험용 참고값이며 현업 허용 오차가 아니다. 실사용(비합성) 데이터에서는 "
            "검증된 근거가 없으므로 유사 사양 대체를 쓰지 않고 확인 필요로 남긴다. 임계를 넓히거나 "
            "가격을 만들어내지 않는다."
        ),
        enforcement="policy.similar_substitute_allowed / pricing.make_quote",
        test="tests/r2/test_pricing_policy.py::test_policy_06_similar_substitution_is_a_sample_reference_only",
    ),
)

POLICY_BY_CODE: dict[str, PricingPolicy] = {policy.code: policy for policy in POLICY_REGISTER}


# ---------------------------------------------------------------------------
# gates read by the pricing/costing services
# ---------------------------------------------------------------------------


def similar_substitute_allowed(part: Part) -> bool:
    """May a *similar specification* price be used for this part (policy 6)?

    Only for parts that belong to the synthetic dataset. A part created or
    imported by a user has no verified tolerance, so the answer is
    ``NEEDS_REVIEW`` instead of a substitute price, whatever the distance is.
    """

    return part.origin is RecordOrigin.SAMPLE


def fixed_price_source(part: Part | None, line: BomLine) -> str | None:
    """Provenance of a BOM line's fixed price, or ``None`` when it must not apply.

    A fixed price is a number the user typed for that composition, so it carries
    no observation. Applying it still requires that someone can say where it came
    from: either the line's own ``fixed_source`` text, or — for a line that came
    with the synthetic dataset — that dataset as its origin.
    """

    if line.fixed_source:
        text = line.fixed_source.strip()
        if text:
            return text
    if part is not None and part.origin is RecordOrigin.SAMPLE:
        return SAMPLE_FIXED_PRICE_SOURCE
    return None


def fixed_price_source_enum(provenance: str | None) -> PriceSource | None:
    """Typed view of a provenance text, when it names a known source."""

    if not provenance:
        return None
    try:
        return PriceSource(provenance)
    except ValueError:
        return None


def price_age_days(effective_from: date, as_of: date) -> int:
    """Days between the 적용일 of a price and the day it is used on (never negative)."""

    return max(0, (as_of - effective_from).days)


def price_is_stale(age_days: int | None) -> bool:
    """An old price is marked, never expired (policy 3)."""

    return age_days is not None and age_days >= STALE_PRICE_DAYS


def similar_distance_allowed(distance: float | None) -> bool:
    """The reference tolerance itself — unchanged by Gate B, with no widening path."""

    return distance is not None and distance <= SIMILAR_MAX_RELATIVE_DISTANCE
