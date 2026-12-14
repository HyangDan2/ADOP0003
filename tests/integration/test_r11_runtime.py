"""R1.1 runtime evidence through the product app (WO-R11-0003).

Everything here runs ``create_app()`` on the real engines (SQLite, JSON model registry,
adaptive state document) with the R1.1 runtime coordinators installed:

* ``idempotency_key`` → one update job, across threads and restarts,
* crash recovery of an interrupted ``RUNNING`` job at startup,
* the single authoritative lifecycle and its registry mirror (adoption, single ACTIVE,
  pointer repair, one-commit pointer + prediction snapshot),
* concurrent predictions / updates in the supported single-process mode,
* the R1.0 → R1.1 model-registry document migration.
"""

from __future__ import annotations

import json
import shutil
import threading
from pathlib import Path

from backend.api.model_registry import JsonModelRepository
from backend.core.contracts.enums import ModelLifecycleStatus
from tests.integration.conftest import build_client
from tests.integration.test_gate_b_e2e import API, _adaptive_project, _run_job

KEY = "r11-idem-0001"


def _update_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "trigger_type": "manual",
        "strategy": "full_retrain",
        "auto_promote": False,
        "notes": "idempotent request",
        "idempotency_key": KEY,
    }
    payload.update(overrides)
    return payload


def _state_path(workspace: Path) -> Path:
    return workspace / "adaptive" / "state.json"


def _registry_path(workspace: Path) -> Path:
    return workspace / "models" / "registry.json"


def _promoted_project(client, *, notes: str = "bootstrap", auto_promote: bool = True):
    made = _adaptive_project(client)
    job_id, result = _run_job(client, made["project_id"], auto_promote=auto_promote, notes=notes)
    assert result["status"] == "SUCCEEDED"
    made["job_id"] = job_id
    made["model_id"] = result["candidate_model_id"]
    return made


def _promote(client, model_id: str, *, expected_active: str | None) -> dict:
    validated = client.post(f"{API}/models/{model_id}/validate")
    assert validated.status_code == 200, validated.text
    promoted = client.post(
        f"{API}/models/{model_id}/promote",
        json={"reason": "runtime test", "expected_active_model_version_id": expected_active},
    )
    assert promoted.status_code == 200, promoted.text
    return promoted.json()


# ---------------------------------------------------------------------------
# idempotency_key
# ---------------------------------------------------------------------------
class TestIdempotentUpdateRequests:
    def test_the_same_key_returns_the_same_job(self, api) -> None:
        client, app = api
        made = _adaptive_project(client)

        first = client.post(f"{API}/projects/{made['project_id']}/update-jobs", json=_update_payload())
        assert first.status_code == 201, first.text
        job = first.json()
        assert job["idempotency_key"] == KEY
        assert "X-Idempotent-Replay" not in first.headers

        replay = client.post(f"{API}/projects/{made['project_id']}/update-jobs", json=_update_payload())
        assert replay.status_code == 201, replay.text
        assert replay.json()["job_id"] == job["job_id"]
        assert replay.headers.get("X-Idempotent-Replay") == "true"

        history = client.get(f"{API}/projects/{made['project_id']}/update-jobs").json()
        assert history["total"] == 1
        record = app.state.idempotency.store.get(KEY)
        assert record is not None and record.job_id == job["job_id"] and record.state == "BOUND"

    def test_the_key_survives_a_restart(self, workspace: Path) -> None:
        first, first_app = build_client(seed=True)
        try:
            made = _adaptive_project(first)
            created = first.post(
                f"{API}/projects/{made['project_id']}/update-jobs", json=_update_payload()
            )
            assert created.status_code == 201, created.text
            job_id = created.json()["job_id"]
        finally:
            first_app.state.engines.close()

        second, second_app = build_client(seed=True)
        try:
            replay = second.post(
                f"{API}/projects/{made['project_id']}/update-jobs", json=_update_payload()
            )
            assert replay.status_code == 201, replay.text
            assert replay.json()["job_id"] == job_id
            assert replay.headers.get("X-Idempotent-Replay") == "true"
            assert second.get(f"{API}/projects/{made['project_id']}/update-jobs").json()["total"] == 1
        finally:
            second_app.state.engines.close()

    def test_reusing_a_key_for_a_different_body_is_a_conflict(self, api) -> None:
        client, _app = api
        made = _adaptive_project(client)
        assert (
            client.post(
                f"{API}/projects/{made['project_id']}/update-jobs", json=_update_payload()
            ).status_code
            == 201
        )
        conflicting = client.post(
            f"{API}/projects/{made['project_id']}/update-jobs",
            json=_update_payload(notes="a different request"),
        )
        assert conflicting.status_code == 409, conflicting.text
        body = conflicting.json()
        assert body["code"] == "CONFLICT"
        assert any("idempotency_key" in (detail.get("field") or "") for detail in body["details"])

    def test_a_key_is_bound_to_one_project(self, api) -> None:
        client, _app = api
        made = _adaptive_project(client)
        other = _adaptive_project(client)
        assert (
            client.post(
                f"{API}/projects/{made['project_id']}/update-jobs", json=_update_payload()
            ).status_code
            == 201
        )
        crossed = client.post(
            f"{API}/projects/{other['project_id']}/update-jobs", json=_update_payload()
        )
        assert crossed.status_code == 409, crossed.text

    def test_concurrent_requests_with_one_key_create_one_job(self, api) -> None:
        client, _app = api
        made = _adaptive_project(client)
        results: list[tuple[int, str]] = []
        lock = threading.Lock()

        def worker() -> None:
            response = client.post(
                f"{API}/projects/{made['project_id']}/update-jobs", json=_update_payload()
            )
            with lock:
                results.append((response.status_code, response.json().get("job_id", "")))

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert [status for status, _ in results] == [201] * 6, results
        assert len({job_id for _status, job_id in results}) == 1
        history = client.get(f"{API}/projects/{made['project_id']}/update-jobs").json()
        assert history["total"] == 1

    def test_request_parameters_are_recorded_on_the_job(self, api) -> None:
        client, _app = api
        made = _adaptive_project(client)
        # A strategy only accepts the parameters it actually applies (WO-R11-0001
        # rejects a foreign parameter instead of silently ignoring it), so this asks
        # for the two strategies whose parameters it then checks.
        created = client.post(
            f"{API}/projects/{made['project_id']}/update-jobs",
            json=_update_payload(
                strategy="forgetting_sgd", forgetting_factor=0.99, learning_rate=0.01
            ),
        )
        assert created.status_code == 201, created.text
        job = created.json()
        assert job["forgetting_factor"] == 0.99
        assert job["learning_rate"] == 0.01
        assert job["window_size"] is None
        fetched = client.get(f"{API}/update-jobs/{job['job_id']}").json()
        assert fetched["idempotency_key"] == KEY
        assert fetched["forgetting_factor"] == 0.99

    def test_window_parameter_is_recorded_for_the_windowed_strategy(self, api) -> None:
        client, _app = api
        made = _adaptive_project(client)
        created = client.post(
            f"{API}/projects/{made['project_id']}/update-jobs",
            json=_update_payload(strategy="windowed", window_size=12),
        )
        assert created.status_code == 201, created.text
        job = created.json()
        assert job["window_size"] == 12
        assert job["forgetting_factor"] is None
        assert job["learning_rate"] is None

    def test_a_parameter_of_another_strategy_is_rejected(self, api) -> None:
        client, _app = api
        made = _adaptive_project(client)
        rejected = client.post(
            f"{API}/projects/{made['project_id']}/update-jobs",
            json=_update_payload(forgetting_factor=0.99),
        )
        assert rejected.status_code == 422
        assert rejected.json()["code"] == "VALIDATION_ERROR"

    def test_a_request_without_a_key_keeps_the_r1_0_behaviour(self, api) -> None:
        client, _app = api
        made = _adaptive_project(client)
        payload = {"trigger_type": "manual", "strategy": "full_retrain", "notes": "no key"}
        first = client.post(f"{API}/projects/{made['project_id']}/update-jobs", json=payload)
        second = client.post(f"{API}/projects/{made['project_id']}/update-jobs", json=payload)
        assert first.status_code == second.status_code == 201
        # The engine's own content dedupe still answers a running duplicate with the
        # same job, but no idempotency header is produced (no key was supplied).
        assert first.json()["idempotency_key"] is None
        assert "X-Idempotent-Replay" not in second.headers


# ---------------------------------------------------------------------------
# crash recovery
# ---------------------------------------------------------------------------
class TestCrashRecovery:
    def test_an_interrupted_running_job_is_failed_on_startup(self, workspace: Path) -> None:
        first, first_app = build_client(seed=True)
        try:
            made = _adaptive_project(first)
            created = first.post(
                f"{API}/projects/{made['project_id']}/update-jobs",
                json={"trigger_type": "manual", "strategy": "full_retrain", "notes": "crash"},
            )
            assert created.status_code == 201
            job_id = created.json()["job_id"]
        finally:
            first_app.state.engines.close()

        # Simulate a process that died while the job was RUNNING: the state document is
        # the only witness, and it still says RUNNING.
        path = _state_path(workspace)
        document = json.loads(path.read_text(encoding="utf-8"))
        document["jobs"][job_id]["status"] = "RUNNING"
        document["jobs"][job_id]["started_at"] = document["jobs"][job_id]["requested_at"]
        document["jobs"][job_id]["progress"] = 1.0
        document["running"] = {made["project_id"]: job_id}
        path.write_text(json.dumps(document), encoding="utf-8")

        second, second_app = build_client(seed=True)
        try:
            recovered = second.get(f"{API}/update-jobs/{job_id}").json()
            assert recovered["status"] == "FAILED"
            assert recovered["error"]["code"] == "INTERRUPTED"
            assert recovered["finished_at"] is not None
            runtime = second_app.state.engines.runtime_status()
            assert job_id in runtime["recovered_jobs"]
            # No model was activated and no snapshot pointer appeared: the crash left
            # the operating state untouched.
            assert runtime["active_models"].get(made["project_id"]) in (None, "")
            assert second.get(f"{API}/projects/{made['project_id']}/detail").json()[
                "active_model_version_id"
            ] is None
        finally:
            second_app.state.engines.close()

    def test_a_stale_idempotency_reservation_is_purged_on_startup(self, workspace: Path) -> None:
        first, first_app = build_client(seed=True)
        try:
            made = _adaptive_project(first)
            store = first_app.state.idempotency.store
            record, owned = store.reserve(
                "crash-before-bind", project_id=made["project_id"], request_digest="d"
            )
            assert owned is True and record.job_id is None
        finally:
            first_app.state.engines.close()

        second, second_app = build_client(seed=True)
        try:
            assert second_app.state.engines.recovery["purged_idempotency_reservations"] == 1
            assert second_app.state.idempotency.store.get("crash-before-bind") is None
            reusable = second.post(
                f"{API}/projects/{made['project_id']}/update-jobs",
                json=_update_payload(idempotency_key="crash-before-bind"),
            )
            assert reusable.status_code == 201, reusable.text
        finally:
            second_app.state.engines.close()


# ---------------------------------------------------------------------------
# lifecycle ↔ registry
# ---------------------------------------------------------------------------
class TestLifecycleRegistrySync:
    def test_promotion_is_mirrored_into_the_registry(self, api, workspace: Path) -> None:
        client, app = api
        made = _promoted_project(client)
        model_id = made["model_id"]

        document = json.loads(_registry_path(workspace).read_text(encoding="utf-8"))
        stored = {item["model_version_id"]: item for item in document["models"]}
        assert stored[model_id]["status"] == "ACTIVE"
        assert document["contract_revision"] == "R1.1"
        # WO-0002's own listing now agrees with the lifecycle (R1.0 answered CANDIDATE).
        page = app.state.engines.regression.list_models(
            made["project_id"], status=ModelLifecycleStatus.ACTIVE
        )
        assert [item.model_version_id for item in page.items] == [model_id]
        assert client.get(f"{API}/models/{model_id}").json()["status"] == "ACTIVE"
        # The pointer journal carries the operating pointers outside the state file.
        journal = app.state.lifecycle_sync.journal_snapshot()
        assert journal[made["project_id"]]["active_model_version_id"] == model_id
        assert journal[made["project_id"]]["prediction_snapshot_id"]

    def test_a_restart_never_changes_the_authoritative_status(self, workspace: Path) -> None:
        first, first_app = build_client(seed=True)
        try:
            made = _promoted_project(first, notes="restart status")
        finally:
            first_app.state.engines.close()

        second, second_app = build_client(seed=True)
        try:
            runtime = second_app.state.engines.runtime_status()
            assert runtime["active_models"][made["project_id"]] == made["model_id"]
            assert second.get(f"{API}/models/{made['model_id']}").json()["status"] == "ACTIVE"
            # A clean restart reconciles nothing: the two stores already agree.
            reconciliation = runtime["recovery"]["lifecycle_reconciliation"]
            assert reconciliation["changed"] is False
            assert reconciliation["archived"] == [] and reconciliation["adopted"] == []
        finally:
            second_app.state.engines.close()

    def test_registry_evidence_is_adopted_when_the_state_file_is_lost(
        self, workspace: Path
    ) -> None:
        first, first_app = build_client(seed=True)
        try:
            made = _promoted_project(first, notes="lost state")
            record = first_app.state.adaptive.lifecycle.record(made["model_id"])
            assert record is not None
            snapshot_id = record.prediction_snapshot_id
            assert snapshot_id
        finally:
            first_app.state.engines.close()

        state_dir = _state_path(workspace).parent
        shutil.move(str(state_dir), str(state_dir) + "-lost")

        second, second_app = build_client(seed=True)
        try:
            runtime = second_app.state.engines.runtime_status()
            reconciliation = runtime["recovery"]["lifecycle_reconciliation"]
            assert made["model_id"] in reconciliation["adopted"]
            assert runtime["active_models"][made["project_id"]] == made["model_id"]
            assert runtime["active_prediction_snapshots"][made["project_id"]] == snapshot_id
            assert second.get(f"{API}/models/{made['model_id']}").json()["status"] == "ACTIVE"
        finally:
            second_app.state.engines.close()

    def test_two_active_records_are_reduced_to_one(self, workspace: Path) -> None:
        first, first_app = build_client(seed=True)
        try:
            made = _promoted_project(first, notes="first model")
            job_id, result = _run_job(
                first, made["project_id"], auto_promote=False, notes="second model"
            )
            assert result["status"] == "SUCCEEDED"
            second_model = result["candidate_model_id"]
            _promote(first, second_model, expected_active=made["model_id"])
        finally:
            first_app.state.engines.close()

        # A crash that wrote both records as ACTIVE must not survive a restart.
        path = _state_path(workspace)
        document = json.loads(path.read_text(encoding="utf-8"))
        document["models"][made["model_id"]]["status"] = "ACTIVE"
        path.write_text(json.dumps(document), encoding="utf-8")

        second, second_app = build_client(seed=True)
        try:
            runtime = second_app.state.engines.runtime_status()
            assert runtime["active_models"][made["project_id"]] == second_model
            assert second.get(f"{API}/models/{made['model_id']}").json()["status"] == "ARCHIVED"
            assert second.get(f"{API}/models/{second_model}").json()["status"] == "ACTIVE"
            active = second.get(f"{API}/projects/{made['project_id']}/models?status=ACTIVE").json()
            assert [item["model_version_id"] for item in active["items"]] == [second_model]
            reconciliation = runtime["recovery"]["lifecycle_reconciliation"]
            assert made["model_id"] in reconciliation["archived"]
        finally:
            second_app.state.engines.close()

    def test_a_pointer_to_a_missing_model_is_repaired(self, workspace: Path) -> None:
        first, first_app = build_client(seed=True)
        try:
            made = _promoted_project(first, notes="pointer repair")
        finally:
            first_app.state.engines.close()

        path = _state_path(workspace)
        document = json.loads(path.read_text(encoding="utf-8"))
        document["active"][made["project_id"]] = "mdl_00000000000000000000"
        path.write_text(json.dumps(document), encoding="utf-8")

        second, second_app = build_client(seed=True)
        try:
            runtime = second_app.state.engines.runtime_status()
            reconciliation = runtime["recovery"]["lifecycle_reconciliation"]
            assert reconciliation["dropped_pointers"]
            # The surviving ACTIVE record is the truth: the pointer comes back to it.
            assert runtime["active_models"][made["project_id"]] == made["model_id"]
        finally:
            second_app.state.engines.close()

    def test_rollback_moves_pointer_and_prediction_snapshot_in_one_commit(self, api) -> None:
        client, app = api
        made = _promoted_project(client, notes="rollback base")
        base_model = made["model_id"]
        job_id, result = _run_job(client, made["project_id"], auto_promote=False, notes="rollback next")
        assert result["status"] == "SUCCEEDED"
        candidate = result["candidate_model_id"]
        _promote(client, candidate, expected_active=base_model)

        rollback = client.post(
            f"{API}/projects/{made['project_id']}/models/rollback",
            json={"target_model_version_id": base_model, "reason": "runtime rollback"},
        )
        assert rollback.status_code == 200, rollback.text

        state = app.state.adaptive.state
        assert state.active[made["project_id"]] == base_model
        record = app.state.adaptive.lifecycle.record(base_model)
        assert record.status == ModelLifecycleStatus.ACTIVE.value
        assert state.active_prediction_snapshot[made["project_id"]] == record.prediction_snapshot_id
        # Both stores agree, and the archived model cannot claim ACTIVE.
        assert client.get(f"{API}/models/{base_model}").json()["status"] == "ACTIVE"
        assert client.get(f"{API}/models/{candidate}").json()["status"] == "ARCHIVED"
        active = client.get(f"{API}/projects/{made['project_id']}/models?status=ACTIVE").json()
        assert [item["model_version_id"] for item in active["items"]] == [base_model]


# ---------------------------------------------------------------------------
# concurrency in the supported mode
# ---------------------------------------------------------------------------
class TestConcurrency:
    def test_twenty_concurrent_predictions_succeed(self, api) -> None:
        client, _app = api
        made = _promoted_project(client)
        combinations = client.get(
            f"{API}/projects/{made['project_id']}/combinations?limit=5"
        ).json()["items"]
        combination_id = combinations[0]["combination_id"]
        statuses: list[int] = []
        lock = threading.Lock()

        def worker() -> None:
            response = client.post(
                f"{API}/models/{made['model_id']}/predict",
                json={"combination_id": combination_id},
            )
            with lock:
                statuses.append(response.status_code)

        threads = [threading.Thread(target=worker) for _ in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert statuses == [201] * 20, statuses

    def test_concurrent_update_trains_leave_one_active_model(self, api) -> None:
        client, app = api
        made = _promoted_project(client, notes="concurrency base")
        jobs: list[str] = []
        for index in range(4):
            created = client.post(
                f"{API}/projects/{made['project_id']}/update-jobs",
                json={
                    "trigger_type": "manual",
                    "strategy": "full_retrain",
                    "notes": f"concurrent {index}",
                },
            )
            assert created.status_code == 201, created.text
            jobs.append(created.json()["job_id"])

        statuses: list[int] = []
        lock = threading.Lock()

        def train(job_id: str) -> None:
            response = client.post(f"{API}/update-jobs/{job_id}/train")
            with lock:
                statuses.append(response.status_code)

        threads = [threading.Thread(target=train, args=(job_id,)) for job_id in jobs]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        # Supported mode: writes serialise (one 200, the rest either serialised or a
        # clear 409) — never a 500 and never two ACTIVE models.
        assert set(statuses) <= {200, 409}, statuses
        assert app.state.engines.regression.list_models(
            made["project_id"], status=ModelLifecycleStatus.ACTIVE
        ).total == 1
        active = client.get(f"{API}/projects/{made['project_id']}/models?status=ACTIVE").json()
        assert active["total"] == 1
        runtime = app.state.engines.runtime_status()
        assert runtime["deployment"]["mode"] == "single-process"
        assert runtime["deployment"]["guarded"] is True


# ---------------------------------------------------------------------------
# R1.0 → R1.1 registry document migration
# ---------------------------------------------------------------------------
def _r1_0_model_document() -> dict:
    """A real R1.0 model record: the shared fixture with the R1.1 keys removed."""

    fixtures = Path(__file__).resolve().parents[2] / "samples" / "mock_fixtures" / "fixtures.json"
    document = json.loads(fixtures.read_text(encoding="utf-8"))["models"][0]
    for key in ("training_diagnostics", "update_strategy"):
        document.pop(key, None)
    coefficients = document.get("coefficients")
    if isinstance(coefficients, dict):
        coefficients.pop("raw_terms", None)
    metrics = document.get("evaluation_metrics")
    if isinstance(metrics, dict):
        for key in (
            "adjusted_r2_macro",
            "constraint_violation_rate",
            "interval_coverage",
        ):
            metrics.pop(key, None)
    return document


class TestRegistryDocumentMigration:
    def test_an_r1_0_document_is_migrated_with_a_backup(self, tmp_path: Path) -> None:
        path = tmp_path / "registry.json"
        path.write_text(
            json.dumps({"version": 1, "models": [_r1_0_model_document()]}), encoding="utf-8"
        )

        repository = JsonModelRepository(path)
        assert repository.migration is not None
        assert repository.migration["from"] == 1
        assert repository.migration["to"] == 2
        assert repository.migration["result"] == "migrated"
        backup = Path(repository.migration["backup"])
        assert backup.is_file()
        assert json.loads(backup.read_text(encoding="utf-8"))["version"] == 1

        document = json.loads(path.read_text(encoding="utf-8"))
        assert document["version"] == 2
        assert document["contract_revision"] == "R1.1"
        assert document["contract_version"] == "R1.0"
        model = repository.get(_r1_0_model_document()["model_version_id"])
        assert model is not None
        # The record keeps the status it was written with; nothing is invented.
        assert model.status is ModelLifecycleStatus.ACTIVE
        # R1.1 optional keys parse as None on an R1.0 record.
        assert model.training_diagnostics is None and model.update_strategy is None

        again = JsonModelRepository(path)
        assert again.migration is None
        assert again.count() == 1

    def test_a_document_without_a_version_key_is_treated_as_r1_0(self, tmp_path: Path) -> None:
        path = tmp_path / "registry.json"
        path.write_text(json.dumps({"models": [_r1_0_model_document()]}), encoding="utf-8")
        repository = JsonModelRepository(path)
        assert repository.migration is not None and repository.migration["from"] == 1
        assert json.loads(path.read_text(encoding="utf-8"))["version"] == 2

    def test_a_corrupt_document_is_quarantined_not_lost(self, tmp_path: Path) -> None:
        path = tmp_path / "registry.json"
        path.write_text("{not json", encoding="utf-8")
        repository = JsonModelRepository(path)
        assert repository.count() == 0
        assert repository.migration["result"] == "corrupt-document-quarantined"
        quarantined = list(tmp_path.glob("registry.corrupt-*.json"))
        assert quarantined and quarantined[0].read_text(encoding="utf-8") == "{not json"
