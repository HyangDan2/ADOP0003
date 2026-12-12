"""Service protocols: the only allowed seams between the three engines and the API.

`WO-0001` owns ``DataEngineProtocol``, `WO-0002` owns ``RegressionEngineProtocol``,
`WO-0003` owns ``AdaptiveEngineProtocol``. Implementations may live anywhere under
``backend/modules`` as long as they satisfy these signatures exactly; the API layer
never imports a concrete class from a module.

All methods are synchronous and side-effect free unless their docstring says
otherwise. Long-running training belongs to ``AdaptiveEngineProtocol`` jobs; the
API returns a job and the caller polls ``get_job_status``.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .dto import (
    BatchPredictRequest,
    BatchPredictionResult,
    CombinationBulkResult,
    CombinationBulkUpdate,
    CombinationGenerateRequest,
    CombinationGenerateResult,
    CombinationImpactReport,
    CombinationImpactRequest,
    CombinationQuery,
    CombinationUpdate,
    DatasetExportRequest,
    DatasetExportResult,
    DatasetImportRequest,
    DatasetImportResult,
    DatasetValidationReport,
    EvaluateModelRequest,
    EvaluationReport,
    FactorCreate,
    FactorUpdate,
    FeatureImportanceReport,
    FitModelRequest,
    MeasurementBulkCreate,
    MeasurementBulkResult,
    MeasurementCreate,
    MeasurementQuery,
    MeasurementUpdate,
    ModelArtifact,
    ModelComparisonRequest,
    ModelComparisonResult,
    ModelDeserializeRequest,
    Page,
    PredictRequest,
    PredictionValidationResult,
    ProjectCreate,
    ProjectDetail,
    ProjectSummary,
    ProjectUpdate,
    PromoteModelRequest,
    RejectModelRequest,
    ResponseCreate,
    ResponseUpdate,
    RollbackModelRequest,
    RollbackResult,
    SnapshotCreateRequest,
    SnapshotRestoreRequest,
    SnapshotRestoreResult,
    UpdateJobList,
    UpdateRequest,
    WeightDeltaReport,
    WeightDeltaRequest,
)
from .entities import (
    Combination,
    DatasetSnapshot,
    Factor,
    Measurement,
    ModelCoefficients,
    ModelVersion,
    PredictionRecord,
    Project,
    Response,
    UpdateJob,
)
from .enums import ImportanceMethod, ModelLifecycleStatus


@runtime_checkable
class DataEngineProtocol(Protocol):
    """WO-0001 — canonical dataset of projects, schema, designs and measurements."""

    # -- projects ---------------------------------------------------------
    def create_project(self, payload: ProjectCreate) -> Project: ...

    def get_project(self, project_id: str) -> Project: ...

    def get_project_detail(self, project_id: str) -> ProjectDetail: ...

    def list_projects(
        self, *, limit: int = 50, offset: int = 0, include_archived: bool = False
    ) -> Page[ProjectSummary]: ...

    def update_project(self, project_id: str, payload: ProjectUpdate) -> Project: ...

    def delete_project(self, project_id: str) -> None: ...

    # -- schema -----------------------------------------------------------
    def define_factor(self, project_id: str, payload: FactorCreate) -> Factor: ...

    def update_factor(self, factor_id: str, payload: FactorUpdate) -> Factor: ...

    def delete_factor(self, factor_id: str) -> None: ...

    def list_factors(self, project_id: str) -> list[Factor]: ...

    def define_response(self, project_id: str, payload: ResponseCreate) -> Response: ...

    def update_response(self, response_id: str, payload: ResponseUpdate) -> Response: ...

    def delete_response(self, response_id: str) -> None: ...

    def list_responses(self, project_id: str) -> list[Response]: ...

    # -- design -----------------------------------------------------------
    def generate_combinations(
        self, project_id: str, payload: CombinationGenerateRequest
    ) -> CombinationGenerateResult: ...

    def query_combinations(self, project_id: str, query: CombinationQuery) -> Page[Combination]: ...

    def get_combination(self, combination_id: str) -> Combination: ...

    def update_combination(self, combination_id: str, payload: CombinationUpdate) -> Combination: ...

    def bulk_update_combinations(self, payload: CombinationBulkUpdate) -> CombinationBulkResult: ...

    def delete_combination(self, combination_id: str) -> None: ...

    # -- measurements -----------------------------------------------------
    def register_measurement(self, combination_id: str, payload: MeasurementCreate) -> Measurement: ...

    def register_measurements(
        self, project_id: str, payload: MeasurementBulkCreate
    ) -> MeasurementBulkResult: ...

    def update_measurement(self, measurement_id: str, payload: MeasurementUpdate) -> Measurement: ...

    def delete_measurement(self, measurement_id: str) -> None: ...

    def query_measurements(self, project_id: str, query: MeasurementQuery) -> Page[Measurement]: ...

    # -- dataset transfer / snapshots -------------------------------------
    def import_dataset(self, project_id: str, payload: DatasetImportRequest) -> DatasetImportResult: ...

    def export_dataset(self, project_id: str, payload: DatasetExportRequest) -> DatasetExportResult: ...

    def validate_dataset(
        self, project_id: str, *, snapshot_id: str | None = None
    ) -> DatasetValidationReport: ...

    def create_snapshot(self, project_id: str, payload: SnapshotCreateRequest) -> DatasetSnapshot: ...

    def get_snapshot(self, snapshot_id: str) -> DatasetSnapshot: ...

    def list_snapshots(
        self, project_id: str, *, limit: int = 50, offset: int = 0
    ) -> Page[DatasetSnapshot]: ...

    def restore_snapshot(
        self, snapshot_id: str, payload: SnapshotRestoreRequest
    ) -> SnapshotRestoreResult: ...


@runtime_checkable
class RegressionEngineProtocol(Protocol):
    """WO-0002 — fitting, prediction, evaluation and model artifacts."""

    def fit_model(self, project_id: str, payload: FitModelRequest) -> ModelVersion: ...

    def get_model(self, model_version_id: str) -> ModelVersion: ...

    def list_models(
        self,
        project_id: str,
        *,
        status: ModelLifecycleStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[ModelVersion]: ...

    def predict(self, model_version_id: str, payload: PredictRequest) -> PredictionRecord: ...

    def get_prediction(self, prediction_id: str) -> PredictionRecord: ...

    def batch_predict(
        self, model_version_id: str, payload: BatchPredictRequest
    ) -> BatchPredictionResult: ...

    def evaluate_model(
        self, model_version_id: str, payload: EvaluateModelRequest
    ) -> EvaluationReport: ...

    def get_coefficients(self, model_version_id: str) -> ModelCoefficients: ...

    def get_feature_importance(
        self, model_version_id: str, method: ImportanceMethod = ImportanceMethod.COEFFICIENT
    ) -> FeatureImportanceReport: ...

    def validate_prediction(self, prediction_id: str) -> PredictionValidationResult: ...

    def serialize_model(self, model_version_id: str) -> ModelArtifact: ...

    def deserialize_model(self, payload: ModelDeserializeRequest) -> ModelVersion: ...


@runtime_checkable
class AdaptiveEngineProtocol(Protocol):
    """WO-0003 — update jobs, candidate validation, promotion and rollback."""

    def request_update(self, project_id: str, payload: UpdateRequest) -> UpdateJob: ...

    def train_candidate(self, job_id: str) -> UpdateJob: ...

    def compare_models(self, payload: ModelComparisonRequest) -> ModelComparisonResult: ...

    def analyze_weight_delta(self, payload: WeightDeltaRequest) -> WeightDeltaReport: ...

    def analyze_combination_impact(
        self, payload: CombinationImpactRequest
    ) -> CombinationImpactReport: ...

    def validate_candidate(self, model_version_id: str) -> ModelVersion: ...

    def promote_model(self, model_version_id: str, payload: PromoteModelRequest) -> ModelVersion: ...

    def reject_model(self, model_version_id: str, payload: RejectModelRequest) -> ModelVersion: ...

    def rollback_model(self, project_id: str, payload: RollbackModelRequest) -> RollbackResult: ...

    def get_update_history(
        self,
        project_id: str,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> UpdateJobList: ...

    def get_job_status(self, job_id: str) -> UpdateJob: ...

    def get_active_model(self, project_id: str) -> ModelVersion | None: ...


__all__ = [
    "DataEngineProtocol",
    "RegressionEngineProtocol",
    "AdaptiveEngineProtocol",
]
