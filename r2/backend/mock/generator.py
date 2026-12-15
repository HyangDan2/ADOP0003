"""Deterministic synthetic dataset for R2 B0.1 (Gate A reference dataset).

Design constraints from the master work order (WO-R2-B01-0004 §1 and CO-0005):

* >= 100 parts, >= 1,200 confirmed price observations, >= 8 product models,
  3 new-price scenarios;
* every part category has its own spec structure (nothing hard-coded in product
  code — this file only *produces* data that the schema declares);
* product models deliberately share parts, so one price change reaches several
  models;
* the set contains exact prices, estimable-but-unseen specs, out-of-domain specs,
  a part with too few observations, one foreign-currency part and one fixed-price
  BOM line, so "확인 필요" / incomplete-cost states are demonstrable;
* no real company data: every number is generated from a fixed seed.

Run ``python -m r2.backend.mock.generator`` (or ``scripts/r2/build_dataset.py``)
to regenerate ``r2/backend/mock/fixtures/dataset.json`` byte-identically.
"""

from __future__ import annotations

import json
import random
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SEED = 20261215
BASE = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
BASE_DATE = BASE.date()
FIXTURE_PATH = Path(__file__).with_name("fixtures") / "dataset.json"

#: category -> (korean label, spec definitions, price base, price per unit scale)
CATEGORIES: dict[str, dict[str, Any]] = {
    "LED": {
        "label": "LED",
        "price_base": 320.0,
        "price_unit": "EA",
        "specs": [
            ("size_mm", "크기", "number", "mm", 2.0, 8.0, 0.1, 0.55),
            ("efficacy_lm_w", "광효율", "number", "lm/W", 100.0, 200.0, 1.0, 0.30),
            ("power_w", "소비전력", "number", "W", 0.1, 2.0, 0.05, 0.22),
        ],
    },
    "PCB": {
        "label": "PCB",
        "price_base": 1450.0,
        "price_unit": "EA",
        "specs": [
            ("area_mm2", "면적", "number", "mm2", 500.0, 5000.0, 50.0, 0.60),
            ("layer_count", "Layer", "integer", None, 2, 8, 1, 0.35),
            ("thickness_mm", "두께", "number", "mm", 0.4, 2.0, 0.05, 0.18),
        ],
    },
    "확산판": {
        "label": "확산판",
        "price_base": 820.0,
        "price_unit": "EA",
        "specs": [
            ("area_mm2", "면적", "number", "mm2", 500.0, 5000.0, 50.0, 0.50),
            ("thickness_mm", "두께", "number", "mm", 0.3, 3.0, 0.05, 0.25),
            ("haze_pct", "Haze", "number", "%", 60.0, 95.0, 1.0, 0.20),
        ],
    },
    "광학필름": {
        "label": "광학필름",
        "price_base": 1100.0,
        "price_unit": "EA",
        "specs": [
            ("area_mm2", "면적", "number", "mm2", 600.0, 4000.0, 50.0, 0.45),
            ("film_type", "종류", "category", None, None, None, None, 0.30),
            ("grade", "등급", "category", None, None, None, None, 0.25),
        ],
        "options": {"film_type": ["PRISM", "DIFFUSER", "DBEF"], "grade": ["A", "B", "C"]},
    },
    "커버글라스": {
        "label": "커버글라스",
        "price_base": 6200.0,
        "price_unit": "EA",
        "specs": [
            ("thickness_mm", "두께", "number", "mm", 0.3, 2.0, 0.05, 0.40),
            ("glass_grade", "강화등급", "category", None, None, None, None, 0.35),
            ("print_color", "인쇄", "category", None, None, None, None, 0.10),
        ],
        "options": {
            "glass_grade": ["GORILLA", "DRAGONTRAIL", "SODA"],
            "print_color": ["BLACK", "WHITE", "NONE"],
        },
    },
    "방열시트": {
        "label": "방열시트",
        "price_base": 2400.0,
        "price_unit": "EA",
        "specs": [
            ("thickness_mm", "두께", "number", "mm", 0.1, 2.0, 0.05, 0.30),
            ("conductivity_wmk", "열전도도", "number", "W/mK", 1.0, 8.0, 0.1, 0.45),
            ("width_mm", "폭", "number", "mm", 50.0, 400.0, 10.0, 0.20),
        ],
    },
    "커넥터": {
        "label": "커넥터",
        "price_base": 530.0,
        "price_unit": "EA",
        "specs": [
            ("pin_count", "Pin수", "integer", None, 4, 80, 2, 0.50),
            ("pitch_mm", "Pitch", "number", "mm", 0.3, 2.0, 0.05, 0.25),
            ("material", "재질", "category", None, None, None, None, 0.15),
        ],
        "options": {"material": ["LCP", "PA9T", "PBT"]},
    },
    "하우징": {
        "label": "하우징",
        "price_base": 4300.0,
        "price_unit": "EA",
        "specs": [
            ("weight_g", "중량", "number", "g", 20.0, 500.0, 5.0, 0.55),
            ("material", "재질", "category", None, None, None, None, 0.25),
            ("finish", "도장", "category", None, None, None, None, 0.12),
        ],
        "options": {"material": ["PC", "ABS", "PC_ABS"], "finish": ["BLACK", "WHITE", "SILVER"]},
    },
}

PART_COUNT = 100
NO_MODEL_PARTS = {11, 27, 43, 59, 71, 83, 91, 99}  # 5 observations: too few for a model
RICH_PARTS = {0, 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 44, 48, 52, 60, 64, 68, 72, 76, 80}
REVISED_PARTS = {1, 5, 9, 13, 17, 21, 25, 29, 33, 37, 41, 45, 49, 53, 57}
VOID_PARTS = {3, 19, 35}
STALE_PARTS = {7, 39, 87}
FOREIGN_CURRENCY_PART = 42  # one USD part, used by a KRW product model


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _round_price(value: float) -> float:
    if value >= 1000:
        return float(round(value / 10.0) * 10)
    return float(round(value, 2))


def _build_parts(rng: random.Random) -> list[dict[str, Any]]:
    categories = list(CATEGORIES)
    parts: list[dict[str, Any]] = []
    per_category = {name: 0 for name in categories}
    for index in range(PART_COUNT):
        category = categories[index % len(categories)]
        per_category[category] += 1
        config = CATEGORIES[category]
        raw_specs = config["specs"]
        definitions: list[dict[str, Any]] = []
        for order, definition in enumerate(raw_specs):
            key, label, kind, unit, minimum, maximum, step, weight = definition
            entry: dict[str, Any] = {
                "key": key,
                "label": label,
                "value_type": kind,
                "required": True,
                "sort_order": order,
            }
            if unit is not None:
                entry["unit"] = unit
            if kind in ("number", "integer"):
                entry["min_value"] = minimum
                entry["max_value"] = maximum
            if kind == "category":
                entry["options"] = list(config.get("options", {}).get(key, []))
            definitions.append(entry)
        part_id = f"P-{index + 1:04d}"
        currency = "USD" if index == FOREIGN_CURRENCY_PART else "KRW"
        name_suffix = rng.choice(["A", "B", "C", "S", "P", "X"])
        parts.append(
            {
                "part_id": part_id,
                "code": f"{category_code(category)}-{per_category[category]:04d}",
                "name": f"{category} {name_suffix}{per_category[category]:02d}",
                "category": category,
                "spec_definitions": definitions,
                "default_currency": currency,
                "default_price_unit": config["price_unit"],
                "status": "active",
                "origin": "sample",
                "revision": 0,
                "created_at": _iso(BASE - timedelta(days=420)),
                "updated_at": _iso(BASE - timedelta(days=3)),
            }
        )
    return parts


def category_code(category: str) -> str:
    return {
        "LED": "LED",
        "PCB": "PCB",
        "확산판": "DIF",
        "광학필름": "FLM",
        "커버글라스": "CGL",
        "방열시트": "HTS",
        "커넥터": "CNT",
        "하우징": "HSG",
    }[category]


def _sample_spec(config: dict[str, Any], rng: random.Random) -> dict[str, Any]:
    spec: dict[str, Any] = {}
    for key, label, kind, unit, minimum, maximum, step, weight in config["specs"]:
        if kind == "category":
            options = config.get("options", {}).get(key, [])
            spec[key] = rng.choice(options)
        elif kind == "integer":
            value = rng.randrange(int(minimum), int(maximum) + 1, int(step) or 1)
            spec[key] = value
        else:
            steps = int(round((maximum - minimum) / step))
            value = minimum + rng.randrange(0, steps + 1) * step
            spec[key] = round(value, 4)
    return spec


def _price_for(config: dict[str, Any], spec: dict[str, Any], rng: random.Random) -> float:
    price = config["price_base"]
    for key, label, kind, unit, minimum, maximum, step, weight in config["specs"]:
        value = spec[key]
        if kind == "category":
            options = config.get("options", {}).get(key, [])
            position = options.index(value) if value in options else 0
            price *= 1.0 + weight * (position / max(1, len(options) - 1) - 0.4)
        else:
            span = (maximum - minimum) or 1.0
            normalised = (float(value) - minimum) / span
            price *= 1.0 + weight * (normalised - 0.5)
    price *= 1.0 + rng.uniform(-0.03, 0.03)
    return max(1.0, _round_price(price))


def _build_observations(parts: list[dict[str, Any]], rng: random.Random) -> list[dict[str, Any]]:
    observations: list[dict[str, Any]] = []
    for index, part in enumerate(parts):
        config = CATEGORIES[part["category"]]
        count = 12
        if index in NO_MODEL_PARTS:
            count = 5
        elif index in RICH_PARTS:
            count = 16
        period_days = 21
        latest_age = 300 if index in STALE_PARTS else rng.randrange(2, 20)
        specs: list[dict[str, Any]] = []
        for position in range(count):
            spec = _sample_spec(config, rng)
            while any(spec == existing for existing in specs):
                spec = _sample_spec(config, rng)
            specs.append(spec)
        for position, spec in enumerate(specs):
            age = latest_age + (count - 1 - position) * period_days
            effective = BASE_DATE - timedelta(days=age)
            recorded = datetime.combine(effective, datetime.min.time(), tzinfo=timezone.utc) + timedelta(
                hours=9, minutes=rng.randrange(0, 59)
            )
            observation = {
                "observation_id": f"PO-S{index + 1:04d}-{position + 1:02d}",
                "part_id": part["part_id"],
                "spec_values": spec,
                "unit_price": _price_for(config, spec, rng),
                "currency": part["default_currency"],
                "price_unit": part["default_price_unit"],
                "effective_from": effective.isoformat(),
                "source": "sample",
                "source_ref": "synthetic",
                "note": "",
                "recorded_at": _iso(recorded),
                "revision_no": 1,
                "supersedes": None,
                "superseded_by": None,
                "state": "active",
                "origin": "sample",
            }
            observations.append(observation)
        if index in VOID_PARTS and len(observations) > 0:
            part_observations = [obs for obs in observations if obs["part_id"] == part["part_id"]]
            if part_observations:
                part_observations[-1]["state"] = "void"
                part_observations[-1]["note"] = "오입력 취소"
        if index in REVISED_PARTS:
            part_observations = [obs for obs in observations if obs["part_id"] == part["part_id"]]
            if len(part_observations) >= 2:
                previous = part_observations[-2]
                current = part_observations[-1]
                current["revision_no"] = 2
                current["supersedes"] = previous["observation_id"]
                current["spec_values"] = dict(previous["spec_values"])
                current["unit_price"] = _round_price(previous["unit_price"] * rng.uniform(0.92, 1.12))
                previous["superseded_by"] = current["observation_id"]
    return observations


PRODUCT_NAMES = [
    ("M-001", '55" UHD 디스플레이 모듈', "TV 주력 모델"),
    ("M-002", '65" QLED 디스플레이 모듈', "프리미엄 TV"),
    ("M-003", '32" HD 사이니지 패널', "사이니지"),
    ("M-004", "차량용 12.3\" 클러스터", "모빌리티"),
    ("M-005", "노트북 16\" 패널 모듈", "IT"),
    ("M-006", "모니터 27\" QHD 모듈", "IT"),
    ("M-007", "산업용 15\" 터치 모듈", "산업"),
    ("M-008", "스마트워치 1.4\" 모듈", "웨어러블"),
]

LINE_PLAN: dict[str, list[tuple[int, float, str]]] = {
    # model code -> (part index, quantity, spec mode)  mode: exact | new | out | fixed
    # part index -> category: 0/8/16.. LED, 1/9/17.. PCB, 2/10/18.. 확산판,
    # 3/11/19.. 광학필름, 4/12/20.. 커버글라스, 5/13/21.. 방열시트,
    # 6/14/22.. 커넥터, 7/15/23.. 하우징
    "M-001": [(0, 96, "exact"), (1, 2, "exact"), (2, 1, "exact"), (3, 2, "exact"), (4, 1, "exact"), (5, 1, "exact"), (7, 1, "exact")],
    "M-002": [(8, 120, "exact"), (9, 2, "exact"), (10, 1, "exact"), (3, 2, "exact"), (4, 1, "exact"), (13, 2, "exact"), (15, 1, "exact")],
    "M-003": [(16, 48, "exact"), (17, 1, "exact"), (18, 1, "exact"), (7, 1, "fixed"), (22, 2, "exact")],
    "M-004": [(25, 1, "exact"), (20, 1, "exact"), (5, 1, "exact"), (14, 2, "exact"), (31, 1, "exact"), (24, 24, "new")],
    "M-005": [(0, 64, "exact"), (1, 2, "exact"), (26, 1, "exact"), (35, 2, "exact"), (39, 1, "exact")],
    "M-006": [(32, 72, "exact"), (41, 2, "exact"), (34, 1, "exact"), (35, 2, "exact"), (38, 1, "exact"), (47, 1, "exact")],
    "M-007": [(40, 36, "exact"), (49, 1, "exact"), (44, 1, "exact"), (55, 2, "exact"), (11, 1, "out")],
    "M-008": [(42, 1, "exact"), (43, 1, "exact"), (45, 1, "exact"), (48, 1, "exact"), (54, 2, "exact")],
}

#: part index -> model codes that must use the *same* specification, so one price
#: change demonstrably reaches every model that shares that composition.
SHARED_SPECS: dict[int, tuple[str, ...]] = {
    0: ("M-001", "M-005"),
    1: ("M-001", "M-005"),
    3: ("M-001", "M-002"),
    5: ("M-001", "M-004"),
    7: ("M-001", "M-003"),
    35: ("M-005", "M-006"),
}


def _observed_specs(part_id: str, observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for observation in observations:
        if observation["part_id"] != part_id or observation["state"] != "active":
            continue
        seen[json.dumps(observation["spec_values"], sort_keys=True)] = observation["spec_values"]
    return [seen[key] for key in sorted(seen)]


def _pick_spec(
    part: dict[str, Any],
    mode: str,
    observations: list[dict[str, Any]],
    rng: random.Random,
) -> dict[str, Any]:
    config = CATEGORIES[part["category"]]
    observed = _observed_specs(part["part_id"], observations)
    if mode == "exact" and observed:
        return dict(observed[rng.randrange(len(observed))])
    if mode == "new" and observed:
        spec = dict(observed[rng.randrange(len(observed))])
        for key, label, kind, unit, minimum, maximum, step, weight in config["specs"]:
            if kind in ("number", "integer") and spec.get(key) is not None:
                delta = (maximum - minimum) * rng.choice([-0.08, 0.08])
                value = min(maximum, max(minimum, float(spec[key]) + delta))
                spec[key] = round(value, 4) if kind == "number" else int(round(value))
        candidate = json.dumps(spec, sort_keys=True)
        if candidate in {json.dumps(item, sort_keys=True) for item in observed}:
            spec = _sample_spec(config, rng)
        return spec
    if mode == "out" and observed:
        spec = dict(observed[0])
        unseen: list[tuple[str, str]] = []
        seen_values = {item.get(key) for item in observed for key in item}
        for key, label, kind, unit, minimum, maximum, step, weight in config["specs"]:
            if kind == "category":
                options = config.get("options", {}).get(key, [])
                unseen.extend((key, option) for option in options if option not in seen_values)
        if unseen:
            key, option = unseen[0]
            spec[key] = option
        else:
            for key, label, kind, unit, minimum, maximum, step, weight in config["specs"]:
                if kind in ("number", "integer"):
                    spec[key] = maximum if kind == "number" else int(maximum)
        return spec
    return _sample_spec(config, rng)


def _build_products(
    parts: list[dict[str, Any]],
    observations: list[dict[str, Any]],
    rng: random.Random,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    products: list[dict[str, Any]] = []
    lines: list[dict[str, Any]] = []
    for model_code, name, description in PRODUCT_NAMES:
        product_id = f"PM-{model_code[-3:]}"
        currency = "KRW"
        products.append(
            {
                "product_model_id": product_id,
                "code": model_code,
                "name": name,
                "description": description,
                "currency": currency,
                "status": "active",
                "origin": "sample",
                "revision": 0,
                "created_at": _iso(BASE - timedelta(days=200)),
                "updated_at": _iso(BASE - timedelta(days=5)),
            }
        )
        used_specs: set[str] = set()
        for order, (part_index, quantity, mode) in enumerate(LINE_PLAN[model_code]):
            part = parts[part_index]
            spec = _pick_spec(part, mode, observations, rng)
            spec_key = json.dumps(spec, sort_keys=True)
            if spec_key in used_specs:
                continue
            used_specs.add(spec_key)
            line: dict[str, Any] = {
                "bom_line_id": f"{product_id}-L{order + 1:02d}",
                "product_model_id": product_id,
                "part_id": part["part_id"],
                "spec_values": spec,
                "quantity": quantity,
                "quantity_unit": part["default_price_unit"],
                "price_mode": "fixed" if mode == "fixed" else "auto",
                "note": "",
                "sort_order": order,
            }
            if mode == "fixed":
                line["fixed_unit_price"] = 5400.0
                line["fixed_currency"] = "KRW"
            lines.append(line)
    # force the designated (part, models) pairs onto one identical specification
    for part_index, model_codes in SHARED_SPECS.items():
        part_id = parts[part_index]["part_id"]
        reference = next(
            (
                line["spec_values"]
                for code in model_codes
                for line in lines
                if line["part_id"] == part_id and line["product_model_id"] == f"PM-{code[-3:]}"
            ),
            None,
        )
        if reference is None:
            continue
        for code in model_codes:
            for line in lines:
                if line["part_id"] == part_id and line["product_model_id"] == f"PM-{code[-3:]}":
                    line["spec_values"] = dict(reference)
    return products, lines


def _line_spec_for(lines: list[dict[str, Any]], part_id: str) -> dict[str, Any] | None:
    for line in lines:
        if line["part_id"] == part_id:
            return dict(line["spec_values"])
    return None


def observance_key(observation: dict[str, Any] | None) -> tuple[str, str, int]:
    if observation is None:
        return ("", "", 0)
    return (observation["effective_from"], observation["recorded_at"], observation["revision_no"])


def _spec_price(
    observations: list[dict[str, Any]], part_id: str, spec: dict[str, Any]
) -> float | None:
    """Price of this exact specification if known, else the part's mean price."""
    wanted = json.dumps(spec, sort_keys=True)
    for observation in observations:
        if observation["part_id"] != part_id or observation["state"] != "active":
            continue
        if json.dumps(observation["spec_values"], sort_keys=True) == wanted:
            return float(observation["unit_price"])
    prices = [
        float(observation["unit_price"])
        for observation in observations
        if observation["part_id"] == part_id and observation["state"] == "active"
    ]
    return round(sum(prices) / len(prices), 4) if prices else None


def _latest_price(observations: list[dict[str, Any]], part_id: str) -> dict[str, Any] | None:
    latest: dict[str, Any] | None = None
    for observation in observations:
        if observation["part_id"] != part_id or observation["state"] != "active":
            continue
        if latest is None or observance_key(observation) >= observance_key(latest):
            latest = observation
    return latest


def _build_scenarios(
    parts: list[dict[str, Any]], observations: list[dict[str, Any]], lines: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Scenarios touch the specifications that product BOMs actually use."""

    def row(part_index: int, factor: float, note: str) -> dict[str, Any]:
        part = parts[part_index]
        spec = _line_spec_for(lines, part["part_id"])
        base = _spec_price(observations, part["part_id"], spec or {})
        if spec is None or base is None:
            raise SystemExit(f"scenario part {part['code']} is not used by any BOM line")
        return {
            "part_code": part["code"],
            "spec_values": spec,
            "unit_price": _round_price(base * factor),
            "currency": part["default_currency"],
            "price_unit": part["default_price_unit"],
            "effective_from": BASE_DATE.isoformat(),
            "source": "sample",
            "note": note,
        }

    # S-03 resolves the deliberately unpriced 광학필름 line of M-007
    target_part_id = next(
        line["part_id"]
        for line in lines
        if line["product_model_id"] == "PM-007" and line["part_id"] == parts[11]["part_id"]
    )
    target_part = next(part for part in parts if part["part_id"] == target_part_id)
    target_spec = _line_spec_for(lines, target_part_id) or {}
    reference = _spec_price(observations, target_part_id, target_spec)

    return [
        {
            "scenario_id": "S-01",
            "name": "LED 3종 단가 인상",
            "description": "여러 제품 모델이 함께 쓰는 LED 3종 가격을 6~9% 올린다. 공유 부품 파급 확인용.",
            "rows": [row(0, 1.09, "LED 단가 인상"), row(4, 1.07, "LED 단가 인상"), row(8, 1.06, "LED 단가 인상")],
        },
        {
            "scenario_id": "S-02",
            "name": "PCB·확산판 5건 일괄 갱신",
            "description": "서로 다른 부품 5건을 한 번에 갱신한다. 일괄 입력·재계산 확인용.",
            "rows": [
                row(1, 1.05, "PCB 일괄 갱신"),
                row(9, 0.97, "PCB 원가 절감"),
                row(2, 1.04, "확산판 갱신"),
                row(10, 0.96, "확산판 원가 절감"),
                row(17, 1.03, "PCB 갱신"),
            ],
        },
        {
            "scenario_id": "S-03",
            "name": "확인 필요 사양에 확정 가격 등록",
            "description": "가격 근거가 없어 계산이 막힌 사양에 확정 단가를 등록해, 재료비가 완성되는지 본다.",
            "rows": [
                {
                    "part_code": target_part["code"],
                    "spec_values": target_spec,
                    "unit_price": _round_price((reference if reference else 1000.0) * 1.02),
                    "currency": target_part["default_currency"],
                    "price_unit": target_part["default_price_unit"],
                    "effective_from": BASE_DATE.isoformat(),
                    "source": "sample",
                    "note": "신규 사양 확정 가격",
                }
            ],
        },
    ]


def build_dataset() -> dict[str, Any]:
    rng = random.Random(SEED)
    parts = _build_parts(rng)
    observations = _build_observations(parts, rng)
    products, lines = _build_products(parts, observations, rng)
    scenarios = _build_scenarios(parts, observations, lines)
    return {
        "dataset_id": "adop0003-r2b01-sample-v1",
        "origin": "sample",
        "generated_at": _iso(BASE),
        "seed": SEED,
        "label": "모든 수치는 합성 데이터입니다. 실제 회사 데이터가 아닙니다.",
        "parts": parts,
        "observations": observations,
        "products": products,
        "bom_lines": lines,
        "scenarios": scenarios,
        "updates": [],
        "snapshots": [],
    }


def write_dataset(path: Path | None = None) -> Path:
    target = path or FIXTURE_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    dataset = build_dataset()
    target.write_text(
        json.dumps(dataset, ensure_ascii=False, indent=1, sort_keys=False) + "\n", encoding="utf-8"
    )
    return target


if __name__ == "__main__":
    path = write_dataset()
    dataset = json.loads(path.read_text(encoding="utf-8"))
    active = [obs for obs in dataset["observations"] if obs["state"] == "active"]
    print(f"wrote {path}")
    print(
        f"parts={len(dataset['parts'])} observations={len(dataset['observations'])} "
        f"active={len(active)} products={len(dataset['products'])} "
        f"bom_lines={len(dataset['bom_lines'])} scenarios={len(dataset['scenarios'])}"
    )
