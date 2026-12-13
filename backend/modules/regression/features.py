"""Feature engineering for WO-0002 (R01) and the REV.01 degree setting.

The layout is a pure function of the frozen ``Factor`` definitions and the
``PreprocessingConfig``; the fitted preprocessor is a pure function of the training
rows. Prediction rebuilds the same layout from the stored model record, so training
and prediction always use the identical transformation (verified by tests).

Encoding rules
--------------
* ``one_hot``: dummy coding with the first level (by ``order``, then label) as the
  reference level, so an intercept stays identifiable for OLS. Dummy columns are
  named ``<factor>=<level label>``.
* ``ordinal``: one column per categorical factor holding the level's index.
* continuous: the base column plus ``name^2`` .. ``name^degree`` when the user
  selected a higher degree (degree 1 by default; R1.0 exposes 1 and 2 only).
* interactions (independent option): every pairwise product of the continuous
  factors, named ``a*b``. They are generated columns, not entries inside a factor's
  own ``columns`` (mirrors the frozen model record convention).

Missing/invalid input
---------------------
Values are validated per contract: a categorical value must be a known ``level_id``;
a continuous value must be a finite number. Unknown levels during prediction raise
``OUT_OF_DOMAIN``; anything else invalid raises ``VALIDATION_ERROR``. Missing policy
``drop`` removes incomplete rows from training; ``impute_mean``/``impute_median``
fill continuous columns from training statistics only (a missing categorical value
cannot be imputed and drops the row, with a warning).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

from backend.core.contracts.entities import (
    Factor,
    FactorLevel,
    FeatureSchemaEntry,
    FeatureStat,
    NumericRange,
    PreprocessingConfig,
)
from backend.core.contracts.enums import FactorType, PreprocessingEncoder
from backend.core.contracts.errors import OutOfDomainError, ValidationError

KIND_CONTINUOUS = "continuous"
KIND_POLYNOMIAL = "polynomial"
KIND_DUMMY = "dummy"
KIND_ORDINAL = "ordinal"
KIND_INTERACTION = "interaction"

ZERO_VARIANCE = 1e-12


@dataclass(frozen=True)
class FactorSpec:
    """Factor definition needed for feature layout (from an entity or a model record)."""

    factor_id: str
    name: str
    display_name: str
    factor_type: FactorType
    unit: str | None = None
    levels: tuple[FactorLevel, ...] = ()
    range: NumericRange | None = None

    @classmethod
    def from_factor(cls, factor: Factor) -> "FactorSpec":
        return cls(
            factor_id=factor.factor_id,
            name=factor.name,
            display_name=factor.display_name,
            factor_type=factor.factor_type,
            unit=factor.unit,
            levels=tuple(sorted(factor.levels, key=lambda level: (level.order, level.label))),
            range=factor.range,
        )

    @classmethod
    def from_schema_entry(cls, entry: FeatureSchemaEntry) -> "FactorSpec":
        return cls(
            factor_id=entry.factor_id,
            name=entry.name,
            display_name=entry.display_name,
            factor_type=entry.factor_type,
            unit=entry.unit,
            levels=tuple(sorted(entry.levels, key=lambda level: (level.order, level.label))),
            range=entry.range,
        )

    @classmethod
    def from_factor_or_entry(cls, value: Factor | FeatureSchemaEntry) -> "FactorSpec":
        if isinstance(value, Factor):
            return cls.from_factor(value)
        return cls.from_schema_entry(value)


def factor_specs(factors: Sequence[Factor | FeatureSchemaEntry]) -> list[FactorSpec]:
    specs = [FactorSpec.from_factor_or_entry(factor) for factor in factors]
    _validate_specs(specs)
    return specs


def _validate_specs(specs: Sequence[FactorSpec]) -> None:
    if not specs:
        raise ValidationError("at least one factor is required for a regression model")
    names = [spec.name for spec in specs]
    if len(names) != len(set(names)):
        raise ValidationError("factor names must be unique to build a feature layout")
    for spec in specs:
        if spec.factor_type is FactorType.CATEGORICAL:
            if not spec.levels:
                raise ValidationError(f"categorical factor {spec.name!r} has no levels")
            level_ids = [level.level_id for level in spec.levels]
            if len(level_ids) != len(set(level_ids)):
                raise ValidationError(f"categorical factor {spec.name!r} has duplicate level ids")
        elif spec.range is None:
            raise ValidationError(f"continuous factor {spec.name!r} has no numeric range")


@dataclass(frozen=True)
class Column:
    """One design column and the factor it came from."""

    name: str
    factor_id: str
    kind: Literal["continuous", "polynomial", "dummy", "ordinal", "interaction"]
    degree: int = 1
    level_id: str | None = None
    interaction: tuple[str, str] | None = None


@dataclass(frozen=True)
class RawRow:
    values: dict[str, float]
    missing: tuple[str, ...] = ()
    invalid: tuple[str, ...] = ()
    out_of_domain: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        return not self.missing and not self.invalid and not self.out_of_domain


class FeatureLayout:
    """Per-factor columns plus the full ordered design column list."""

    def __init__(
        self,
        specs: Sequence[FactorSpec],
        config: PreprocessingConfig,
        entries: Sequence[FeatureSchemaEntry],
        columns: Sequence[Column],
        continuous_names: Sequence[str],
        reference_levels: Mapping[str, str],
    ) -> None:
        self.specs = tuple(specs)
        self.config = config
        self.entries = tuple(entries)
        self.columns = tuple(columns)
        self.continuous_names = tuple(continuous_names)
        self.reference_levels = dict(reference_levels)
        self._spec_by_id = {spec.factor_id: spec for spec in specs}
        self.factor_type_by_name = {spec.name: spec.factor_type for spec in specs}

    # -- construction -----------------------------------------------------
    @classmethod
    def build(
        cls, specs: Sequence[FactorSpec], config: PreprocessingConfig
    ) -> "FeatureLayout":
        _validate_specs(specs)
        degree = int(config.polynomial_degree)
        if degree < 1:
            raise ValidationError("polynomial_degree must be at least 1")
        entries: list[FeatureSchemaEntry] = []
        columns: list[Column] = []
        continuous: list[str] = []
        references: dict[str, str] = {}
        for spec in specs:
            factor_columns: list[Column] = []
            if spec.factor_type is FactorType.CATEGORICAL:
                if config.encoder is PreprocessingEncoder.ORDINAL:
                    factor_columns.append(
                        Column(spec.name, spec.factor_id, KIND_ORDINAL)
                    )
                else:
                    reference = spec.levels[0]
                    references[spec.factor_id] = reference.level_id
                    for level in spec.levels[1:]:
                        factor_columns.append(
                            Column(
                                f"{spec.name}={level.label}",
                                spec.factor_id,
                                KIND_DUMMY,
                                level_id=level.level_id,
                            )
                        )
            else:
                continuous.append(spec.name)
                factor_columns.append(Column(spec.name, spec.factor_id, KIND_CONTINUOUS))
                for extra in range(2, degree + 1):
                    factor_columns.append(
                        Column(f"{spec.name}^{extra}", spec.factor_id, KIND_POLYNOMIAL, degree=extra)
                    )
            columns.extend(factor_columns)
            entries.append(
                FeatureSchemaEntry(
                    factor_id=spec.factor_id,
                    name=spec.name,
                    display_name=spec.display_name,
                    factor_type=spec.factor_type,
                    unit=spec.unit,
                    levels=list(spec.levels),
                    range=spec.range,
                    columns=[column.name for column in factor_columns],
                )
            )
        if config.include_interactions:
            owner = {spec.name: spec.factor_id for spec in specs}
            for index, first in enumerate(continuous):
                for second in continuous[index + 1 :]:
                    columns.append(
                        Column(
                            f"{first}*{second}",
                            owner[first],
                            KIND_INTERACTION,
                            interaction=(first, second),
                        )
                    )
        return cls(specs, config, entries, columns, continuous, references)

    # -- introspection ----------------------------------------------------
    @property
    def column_names(self) -> list[str]:
        return [column.name for column in self.columns]

    @property
    def kind_by_column(self) -> dict[str, str]:
        return {column.name: column.kind for column in self.columns}

    def interaction_columns(self) -> list[Column]:
        return [column for column in self.columns if column.kind == KIND_INTERACTION]

    # -- encoding ---------------------------------------------------------
    def raw_row(self, factor_values: Mapping[str, Any]) -> RawRow:
        """Encode one input row without raising; problems are reported on the row."""

        values: dict[str, float] = {}
        missing: list[str] = []
        invalid: list[str] = []
        for spec in self.specs:
            value = factor_values.get(spec.factor_id)
            if value is None:
                missing.append(spec.name)
                continue
            if spec.factor_type is FactorType.CATEGORICAL:
                if not isinstance(value, str) or not value:
                    invalid.append(f"{spec.name} must be a level_id string")
                    continue
                levels = {level.level_id: level for level in spec.levels}
                level = levels.get(value)
                if level is None:
                    invalid.append(f"{spec.name}={value!r} is not a known level")
                    continue
                if self.config.encoder is PreprocessingEncoder.ORDINAL:
                    values[spec.name] = float(
                        [item.level_id for item in spec.levels].index(level.level_id)
                    )
                else:
                    for other in spec.levels[1:]:
                        values[f"{spec.name}={other.label}"] = (
                            1.0 if other.level_id == level.level_id else 0.0
                        )
            else:
                number = _as_float(value)
                if number is None:
                    invalid.append(f"{spec.name} must be a finite number")
                    continue
                values[spec.name] = number

        for column in self.columns:
            if column.kind == KIND_POLYNOMIAL:
                base = values.get(column.name.rsplit("^", 1)[0])
                values[column.name] = math.nan if base is None else base**column.degree
            elif column.kind == KIND_INTERACTION:
                first, second = column.interaction or ("", "")
                left = values.get(first)
                right = values.get(second)
                values[column.name] = (
                    math.nan if left is None or right is None else left * right
                )

        out_of_domain: list[str] = []
        for spec in self.specs:
            if spec.factor_type is not FactorType.CONTINUOUS or spec.range is None:
                continue
            number = values.get(spec.name)
            if number is None or not math.isfinite(number):
                continue
            if not spec.range.contains(number):
                out_of_domain.append(spec.name)
        return RawRow(
            values=values,
            missing=tuple(missing),
            invalid=tuple(invalid),
            out_of_domain=tuple(out_of_domain),
        )

    def strict_row(
        self,
        factor_values: Mapping[str, Any],
        *,
        where: str = "input",
        allow_extrapolation: bool = False,
    ) -> dict[str, float]:
        """Encode one row or raise the contract error that explains why it cannot."""

        extra = set(factor_values) - set(self._spec_by_id)
        if extra:
            raise ValidationError(f"{where} contains unknown factor ids: {sorted(extra)}")
        row = self.raw_row(factor_values)
        if row.missing:
            raise ValidationError(
                f"{where} is missing a value for factor(s): {', '.join(row.missing)}"
            )
        if row.invalid:
            messages = "; ".join(row.invalid)
            if "not a known level" in messages:
                raise OutOfDomainError(f"{where}: {messages}")
            raise ValidationError(f"{where}: {messages}")
        if row.out_of_domain and not allow_extrapolation:
            # Range checks are a warning at prediction time; training data must be
            # inside the declared design region.
            raise ValidationError(
                f"{where} is outside the declared factor range: "
                f"{', '.join(row.out_of_domain)}"
            )
        return {name: row.values[name] for name in self.column_names}


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


# ---------------------------------------------------------------------------
# Recorded-design decoding
# ---------------------------------------------------------------------------
#
# A model version records its design columns in ``feature_stats``. Prediction decodes
# those *recorded* columns by name instead of re-deriving the layout, so a model is
# replayed exactly as it was fitted — including designs built elsewhere (for example a
# full one-hot design with k dummies). Training uses the same decoder over the layout
# it generates itself, so both paths share one implementation.


@dataclass(frozen=True)
class Rule:
    """How one recorded design column is computed from factor values."""

    name: str
    kind: Literal["continuous", "ordinal", "dummy", "polynomial", "interaction"]
    factor_id: str
    level_label: str | None = None
    degree: int = 1
    interaction: tuple[str, str] | None = None


def build_rules(specs: Sequence[FactorSpec], column_names: Sequence[str]) -> tuple[Rule, ...]:
    by_name = {spec.name: spec for spec in specs}
    rules: list[Rule] = []
    seen: set[str] = set()
    for column in column_names:
        if column in seen:
            raise ValidationError(f"duplicate design column {column!r}")
        seen.add(column)
        if "=" in column:
            factor_name, label = column.split("=", 1)
            spec = by_name.get(factor_name)
            if spec is None or spec.factor_type is not FactorType.CATEGORICAL:
                raise ValidationError(
                    f"design column {column!r} does not match a categorical factor"
                )
            if label not in {level.label for level in spec.levels}:
                raise ValidationError(
                    f"design column {column!r} names an unknown level of {factor_name!r}"
                )
            rules.append(Rule(column, "dummy", spec.factor_id, level_label=label))
        elif "*" in column:
            first, second = column.split("*", 1)
            left = by_name.get(first)
            right = by_name.get(second)
            if (
                left is None
                or right is None
                or left.factor_type is not FactorType.CONTINUOUS
                or right.factor_type is not FactorType.CONTINUOUS
            ):
                raise ValidationError(
                    f"design column {column!r} is not an interaction of continuous factors"
                )
            rules.append(Rule(column, "interaction", left.factor_id, interaction=(first, second)))
        elif "^" in column:
            base, _marker, power = column.rpartition("^")
            spec = by_name.get(base)
            if spec is None or spec.factor_type is not FactorType.CONTINUOUS:
                raise ValidationError(
                    f"design column {column!r} is not a power of a continuous factor"
                )
            try:
                degree = int(power)
            except ValueError as exc:
                raise ValidationError(f"design column {column!r} has a non-integer power") from exc
            if degree < 2:
                raise ValidationError(f"design column {column!r} has an invalid power")
            rules.append(Rule(column, "polynomial", spec.factor_id, degree=degree))
        else:
            spec = by_name.get(column)
            if spec is None:
                raise ValidationError(
                    f"design column {column!r} does not match any factor"
                )
            kind: Literal["continuous", "ordinal"] = (
                "ordinal" if spec.factor_type is FactorType.CATEGORICAL else "continuous"
            )
            rules.append(Rule(column, kind, spec.factor_id))
    return tuple(rules)


def _factor_values_by_name(
    specs: Sequence[FactorSpec], factor_values: Mapping[str, Any]
) -> tuple[dict[str, float], dict[str, str], tuple[str, ...], tuple[str, ...]]:
    known = {spec.factor_id for spec in specs}
    extra = set(factor_values) - known
    if extra:
        raise ValidationError(f"input contains unknown factor ids: {sorted(extra)}")
    numbers: dict[str, float] = {}
    labels: dict[str, str] = {}
    missing: list[str] = []
    invalid: list[str] = []
    for spec in specs:
        value = factor_values.get(spec.factor_id)
        if value is None:
            missing.append(spec.name)
            continue
        if spec.factor_type is FactorType.CATEGORICAL:
            if not isinstance(value, str) or not value:
                invalid.append(f"{spec.name} must be a level_id string")
                continue
            level = next((item for item in spec.levels if item.level_id == value), None)
            if level is None:
                invalid.append(f"{spec.name}={value!r} is not a known level")
                continue
            labels[spec.name] = level.label
        else:
            number = _as_float(value)
            if number is None:
                invalid.append(f"{spec.name} must be a finite number")
                continue
            numbers[spec.name] = number
    return numbers, labels, tuple(missing), tuple(invalid)


def encode_row(
    specs: Sequence[FactorSpec], rules: Sequence[Rule], factor_values: Mapping[str, Any]
) -> RawRow:
    numbers, labels, missing, invalid = _factor_values_by_name(specs, factor_values)
    level_orders = {
        spec.name: [level.label for level in spec.levels] for spec in specs
    }
    values: dict[str, float] = {}
    for rule in rules:
        value = math.nan
        if rule.kind == "continuous":
            value = numbers.get(rule.name, math.nan)
        elif rule.kind == "ordinal":
            label = labels.get(rule.name)
            if label is not None:
                value = float(level_orders[rule.name].index(label))
        elif rule.kind == "dummy":
            factor_name = rule.name.split("=", 1)[0]
            label = labels.get(factor_name)
            if label is not None:
                value = 1.0 if label == rule.level_label else 0.0
        elif rule.kind == "polynomial":
            base, _marker, power = rule.name.rpartition("^")
            number = numbers.get(base)
            if number is not None:
                value = number ** int(power)
        elif rule.kind == "interaction":
            first, second = rule.interaction or ("", "")
            left = numbers.get(first)
            right = numbers.get(second)
            if left is not None and right is not None:
                value = left * right
        values[rule.name] = value
    return RawRow(values=values, missing=missing, invalid=invalid)


# ---------------------------------------------------------------------------
# Fitted preprocessing (scaler + imputation), fitted on training rows only
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FittedPreprocessor:
    layout: FeatureLayout
    stats: tuple[FeatureStat, ...]
    dropped_columns: tuple[str, ...]
    standardize: bool
    missing_policy: str
    impute_values: Mapping[str, float]
    rules: tuple[Rule, ...]

    @property
    def specs(self) -> tuple[FactorSpec, ...]:
        return self.layout.specs

    @property
    def columns(self) -> list[str]:
        return [stat.column for stat in self.stats]

    @property
    def column_index(self) -> dict[str, int]:
        return {stat.column: index for index, stat in enumerate(self.stats)}

    def interaction_rules(self) -> list[Rule]:
        return [rule for rule in self.rules if rule.kind == "interaction"]

    def interaction_owners(self) -> dict[str, str]:
        return {rule.name: rule.factor_id for rule in self.interaction_rules()}

    # -- training ---------------------------------------------------------
    @classmethod
    def fit(
        cls,
        layout: FeatureLayout,
        factor_values: Sequence[Mapping[str, Any]],
        *,
        warnings: list[str] | None = None,
        where: str = "training row",
    ) -> tuple["FittedPreprocessor", list[int]]:
        """Fit imputation and scaling on the given rows.

        Returns the fitted preprocessor and the indices of rows it can use. With the
        ``drop`` policy, rows with a missing factor value are excluded; a missing
        categorical value always excludes the row (there is no mean/median for a
        level and the contract has no mode policy).
        """

        collected = warnings if warnings is not None else []
        rules = build_rules(layout.specs, layout.column_names)
        encoded = [encode_row(layout.specs, rules, values) for values in factor_values]
        invalid = [
            (index, message)
            for index, row in enumerate(encoded)
            for message in row.invalid
        ]
        if invalid:
            index, message = invalid[0]
            raise ValidationError(f"{where} {index} is invalid: {message}")

        usable: list[int] = []
        missing_policy = str(layout.config.missing_policy)
        for index, row in enumerate(encoded):
            if not row.missing:
                usable.append(index)
                continue
            if missing_policy == "drop":
                continue
            categorical_missing = any(
                layout.factor_type_by_name.get(name) is FactorType.CATEGORICAL
                for name in row.missing
            )
            if categorical_missing:
                collected.append(
                    "범주형 인자 결측은 평균/중위수 대체 대상이 아니므로 해당 행을 제외했다"
                )
                continue
            usable.append(index)

        if not usable:
            raise ValidationError("no training row has a complete factor vector")
        dropped_rows = len(encoded) - len(usable)
        if dropped_rows:
            collected.append(
                f"결측 인자 값 때문에 {dropped_rows}개 학습 행을 제외했다 "
                f"(missing_policy={missing_policy!r})"
            )

        matrix = np.empty((len(usable), len(rules)), dtype=float)
        for position, index in enumerate(usable):
            row = encoded[index]
            for column_index, rule in enumerate(rules):
                matrix[position, column_index] = row.values.get(rule.name, math.nan)

        impute: dict[str, float] = {}
        if missing_policy in {"impute_mean", "impute_median"}:
            for column_index, rule in enumerate(rules):
                column = matrix[:, column_index]
                if not np.any(np.isnan(column)):
                    continue
                observed = column[~np.isnan(column)]
                if observed.size == 0:
                    impute[rule.name] = 0.0
                    collected.append(f"열 {rule.name!r}에 관측값이 없어 0으로 채웠다")
                elif missing_policy == "impute_median":
                    impute[rule.name] = float(np.median(observed))
                else:
                    impute[rule.name] = float(np.mean(observed))
                matrix[np.isnan(column), column_index] = impute[rule.name]

        if np.any(np.isnan(matrix)):  # pragma: no cover - defensive
            raise ValidationError("feature matrix still contains missing values after imputation")

        stats: list[FeatureStat] = []
        dropped: list[str] = []
        for column_index, rule in enumerate(rules):
            column = matrix[:, column_index]
            mean = float(np.mean(column))
            std = float(np.std(column))
            if std <= ZERO_VARIANCE:
                dropped.append(rule.name)
                collected.append(f"열 {rule.name!r}의 분산이 0이라 설계행렬에서 제외했다")
                continue
            stats.append(
                FeatureStat(
                    column=rule.name,
                    mean=mean,
                    std=std,
                    min_value=float(np.min(column)),
                    max_value=float(np.max(column)),
                )
            )
        if not stats:
            raise ValidationError("every feature column is constant; nothing to fit")
        fitted = cls(
            layout=layout,
            stats=tuple(stats),
            dropped_columns=tuple(dropped),
            standardize=bool(layout.config.standardize),
            missing_policy=missing_policy,
            impute_values=impute,
            rules=tuple(rule for rule in rules if rule.name not in set(dropped)),
        )
        return fitted, usable

    # -- prediction -------------------------------------------------------
    @classmethod
    def for_prediction(cls, model: "ModelVersionLike") -> "FittedPreprocessor":
        """Rebuild the transformation from the columns recorded on the model version.

        The recorded ``feature_stats`` are authoritative: decoding them by name replays
        exactly the design the coefficients were fitted on, even when that design was
        produced by another implementation (for example full one-hot coding).
        """

        specs = factor_specs(list(model.feature_schema))
        config = PreprocessingConfig(
            encoder=model.preprocessing_config.encoder,
            missing_policy=str(model.preprocessing_config.missing_policy),
            standardize=model.preprocessing_config.standardize,
            polynomial_degree=model.preprocessing_config.polynomial_degree,
            include_interactions=model.preprocessing_config.include_interactions,
            random_seed=model.preprocessing_config.random_seed,
        )
        layout = FeatureLayout.build(specs, config)
        stats = tuple(model.feature_stats)
        if not stats:
            raise ValidationError("model has no feature statistics to replay preprocessing")
        rules = build_rules(specs, [stat.column for stat in stats])
        return cls(
            layout=layout,
            stats=stats,
            dropped_columns=tuple(
                name for name in layout.column_names if name not in {rule.name for rule in rules}
            ),
            standardize=bool(config.standardize),
            missing_policy=str(config.missing_policy),
            impute_values={},
            rules=rules,
        )

    # -- encoding ---------------------------------------------------------
    def transform_one(
        self, factor_values: Mapping[str, Any], *, where: str = "input"
    ) -> np.ndarray:
        row = encode_row(self.specs, self.rules, factor_values)
        if row.missing:
            raise ValidationError(
                f"{where} is missing a value for factor(s): {', '.join(row.missing)}"
            )
        if row.invalid:
            message = "; ".join(row.invalid)
            if "not a known level" in message:
                raise OutOfDomainError(f"{where}: {message}")
            raise ValidationError(f"{where}: {message}")
        vector = np.asarray([row.values[rule.name] for rule in self.rules], dtype=float)
        return self._scaled(vector)

    def transform_rows(
        self, factor_values: Sequence[Mapping[str, Any]]
    ) -> np.ndarray:
        if not factor_values:
            return np.empty((0, len(self.stats)), dtype=float)
        encoded = [encode_row(self.specs, self.rules, values) for values in factor_values]
        for row in encoded:
            if row.invalid:
                raise ValidationError(
                    "training row is invalid: " + "; ".join(row.invalid)
                )
        matrix = np.empty((len(encoded), len(self.rules)), dtype=float)
        for row_index, row in enumerate(encoded):
            for column_index, rule in enumerate(self.rules):
                value = row.values.get(rule.name, math.nan)
                if math.isnan(value) and rule.name in self.impute_values:
                    value = self.impute_values[rule.name]
                matrix[row_index, column_index] = value
        if np.any(np.isnan(matrix)):
            raise ValidationError(
                "training rows contain a missing value that was not imputed"
            )
        return self._scaled_matrix(matrix)

    def _scaled(self, vector: np.ndarray) -> np.ndarray:
        if not self.standardize:
            return vector
        return (vector - self._means()) / self._stds()

    def _scaled_matrix(self, matrix: np.ndarray) -> np.ndarray:
        if not self.standardize:
            return matrix
        return (matrix - self._means()) / self._stds()

    def _means(self) -> np.ndarray:
        return np.asarray([stat.mean for stat in self.stats], dtype=float)

    def _stds(self) -> np.ndarray:
        return np.asarray(
            [stat.std if abs(stat.std) > ZERO_VARIANCE else 1.0 for stat in self.stats],
            dtype=float,
        )

    def observed_ranges(self) -> dict[str, tuple[float, float]]:
        ranges: dict[str, tuple[float, float]] = {}
        for stat in self.stats:
            if stat.min_value is None or stat.max_value is None:
                continue
            ranges[stat.column] = (stat.min_value, stat.max_value)
        return ranges


class ModelVersionLike:  # pragma: no cover - typing helper only
    feature_schema: list[FeatureSchemaEntry]
    feature_stats: list[FeatureStat]
    preprocessing_config: PreprocessingConfig


__all__ = [
    "KIND_CONTINUOUS",
    "KIND_POLYNOMIAL",
    "KIND_DUMMY",
    "KIND_ORDINAL",
    "KIND_INTERACTION",
    "FactorSpec",
    "factor_specs",
    "Column",
    "RawRow",
    "Rule",
    "build_rules",
    "encode_row",
    "FeatureLayout",
    "FittedPreprocessor",
]
