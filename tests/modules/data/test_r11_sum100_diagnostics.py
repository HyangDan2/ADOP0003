"""SUM_100_GROUP validation diagnostics (R1.1, WO-R11-0003 §1, Gate B §6 c).

R1.0 reported a group that summed to 100 ± 1e-6 as valid and anything else as an
error, with no numbers attached. R1.1 keeps that rule as the default (the real-world
tolerance is unconfirmed — Gate A §6.11) and adds two things:

* every group issue carries the total, the deviation, the tolerance and the per-response
  shares, so a reviewer can see *how far off* a group is without re-deriving it, and
* an operator-selectable advisory band (``AMRE_SUM_100_ADVISORY_TOLERANCE``) that
  reports deviations inside it as a WARNING (``sum_100_group_deviation``) instead of
  invalidating the dataset.

R1.0-valid datasets must produce exactly the same report as before, so the default path
is asserted first.
"""

from __future__ import annotations

from backend.core.contracts.dto import MeasurementCreate
from backend.modules.data.validation import SUM_TOLERANCE, sum_advisory_tolerance


def _measure(engine, project, design, values: dict[str, float], index: int = 0) -> None:
    for name, value in values.items():
        engine.register_measurement(
            design[index].combination_id,
            MeasurementCreate(response_id=project.responses[name].response_id, value=value),
        )


def _group_issues(report, code: str) -> list:
    return [issue for issue in report.issues if issue.code == code]


class TestDefaultRuleIsUnchanged:
    def test_an_exact_group_is_still_valid_and_has_no_group_issue(self, engine, project, design) -> None:
        _measure(engine, project, design, {"part_a": 60.0, "part_b": 40.0})
        report = engine.validate_dataset(project.project_id)
        assert report.is_valid is True
        assert report.error_count == 0
        assert not _group_issues(report, "sum_100_group_mismatch")
        assert not _group_issues(report, "sum_100_group_deviation")
        assert not _group_issues(report, "sum_100_group_incomplete")

    def test_a_mismatch_is_still_an_error_with_numbers_in_the_context(
        self, engine, project, design
    ) -> None:
        _measure(engine, project, design, {"part_a": 60.0, "part_b": 30.0})
        report = engine.validate_dataset(project.project_id)
        assert report.is_valid is False
        issues = _group_issues(report, "sum_100_group_mismatch")
        assert len(issues) == 1
        issue = issues[0]
        assert issue.severity.value == "error"
        assert issue.context["group_id"] == "composition"
        assert issue.context["total"] == 90.0
        assert issue.context["deviation"] == -10.0
        assert issue.context["tolerance"] == SUM_TOLERANCE
        assert issue.context["measured"] == 2 and issue.context["expected"] == 2
        assert issue.context["responses"] == {"part_a": 60.0, "part_b": 30.0}

    def test_an_incomplete_group_lists_what_is_missing(self, engine, project, design) -> None:
        _measure(engine, project, design, {"part_a": 60.0})
        report = engine.validate_dataset(project.project_id)
        issues = _group_issues(report, "sum_100_group_incomplete")
        assert issues and issues[0].severity.value == "info"
        assert issues[0].context["missing_responses"] == ["part_b"]
        assert issues[0].context["measured_responses"] == ["part_a"]
        assert report.is_valid is True

    def test_the_advisory_band_is_off_by_default(self, monkeypatch) -> None:
        monkeypatch.delenv("AMRE_SUM_100_ADVISORY_TOLERANCE", raising=False)
        assert sum_advisory_tolerance() == 0.0

    def test_a_group_with_a_single_member_is_not_constrained(self, engine, project) -> None:
        """One member cannot sum to 100 with a partner: R1.0 skipped it, and so does R1.1."""

        from backend.core.contracts.dto import ResponseCreate
        from backend.core.contracts.enums import ConstraintType

        engine.define_response(
            project.project_id,
            ResponseCreate(
                name="solo",
                constraint_type=ConstraintType.SUM_100_GROUP,
                group_id="lonely",
            ),
        )
        combination = engine.add_combination(project.project_id, project.values())
        solo = [r for r in engine.list_responses(project.project_id) if r.name == "solo"][0]
        engine.register_measurement(
            combination.combination_id,
            MeasurementCreate(response_id=solo.response_id, value=30.0),
        )
        report = engine.validate_dataset(project.project_id)
        assert not _group_issues(report, "sum_100_group_mismatch")
        assert not _group_issues(report, "sum_100_group_deviation")
        assert report.is_valid is True


class TestAdvisoryBand:
    def test_a_small_deviation_becomes_a_warning_inside_the_band(
        self, engine, project, design, monkeypatch: "object"
    ) -> None:
        monkeypatch.setenv("AMRE_SUM_100_ADVISORY_TOLERANCE", "0.5")  # type: ignore[attr-defined]
        _measure(engine, project, design, {"part_a": 60.0, "part_b": 39.9})
        report = engine.validate_dataset(project.project_id)
        assert report.is_valid is True
        assert report.error_count == 0
        warnings = _group_issues(report, "sum_100_group_deviation")
        assert len(warnings) == 1
        issue = warnings[0]
        assert issue.severity.value == "warning"
        assert abs(issue.context["deviation"] + 0.1) < 1e-9
        assert issue.context["advisory_tolerance"] == 0.5
        assert issue.context["total"] == 99.9

    def test_a_deviation_outside_the_band_stays_an_error(
        self, engine, project, design, monkeypatch: "object"
    ) -> None:
        monkeypatch.setenv("AMRE_SUM_100_ADVISORY_TOLERANCE", "0.5")  # type: ignore[attr-defined]
        _measure(engine, project, design, {"part_a": 60.0, "part_b": 30.0})
        report = engine.validate_dataset(project.project_id)
        assert report.is_valid is False
        assert len(_group_issues(report, "sum_100_group_mismatch")) == 1
        assert not _group_issues(report, "sum_100_group_deviation")

    def test_the_band_does_not_hide_a_missing_member(
        self, engine, project, design, monkeypatch: "object"
    ) -> None:
        monkeypatch.setenv("AMRE_SUM_100_ADVISORY_TOLERANCE", "5.0")  # type: ignore[attr-defined]
        _measure(engine, project, design, {"part_a": 60.0})
        report = engine.validate_dataset(project.project_id)
        assert report.is_valid is True
        assert _group_issues(report, "sum_100_group_incomplete")
        assert not _group_issues(report, "sum_100_group_deviation")

    def test_snapshot_validation_uses_the_same_diagnostics(
        self, engine, project, design, monkeypatch: "object"
    ) -> None:
        from backend.core.contracts.dto import SnapshotCreateRequest

        monkeypatch.setenv("AMRE_SUM_100_ADVISORY_TOLERANCE", "0.5")  # type: ignore[attr-defined]
        _measure(engine, project, design, {"part_a": 60.0, "part_b": 39.8})
        snapshot = engine.create_snapshot(
            project.project_id, SnapshotCreateRequest(label="advisory")
        )
        frozen = engine.validate_dataset(project.project_id, snapshot_id=snapshot.snapshot_id)
        assert _group_issues(frozen, "sum_100_group_deviation")
