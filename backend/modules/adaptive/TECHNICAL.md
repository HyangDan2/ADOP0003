# WO-0003 — Adaptive Learning & Update Engine 기술 문서

- 범위: WO-0003 A01~A08 + Promotion/Rollback, R1.0 (beta 기준 커밋 `206c136`에서 분기)
- 위치: `backend/modules/adaptive/`
- 계약: `backend/core/contracts` (동결), `AdaptiveEngineProtocol` 12 메서드
- 의존: `DataEngineProtocol`(WO-0001), `RegressionEngineProtocol`(WO-0002) 주입. 다른 모듈·mock·API
  레이어를 import하지 않는다(`tests/modules/adaptive/test_protocol.py`가 검사).

## 1. 경계

| 하는 일 | 하지 않는 일 |
| --- | --- |
| 갱신 트리거·정책, 후보 학습 오케스트레이션 | 회귀 알고리즘 자체 구현 (WO-0002 호출) |
| 운영 모델 lifecycle(CANDIDATE/VALIDATED/ACTIVE/REJECTED/ARCHIVED) | 모델 아티팩트·계수 생성 (WO-0002 소유) |
| 승격 게이트(A05), 승인·반려·롤백 | 데이터 영속화·스냅샷 페이로드 (WO-0001 소유) |
| 전체 조합 재예측 결과(Prediction Snapshot) 보관 | 별도 데이터베이스 (금지, WO-0003 §5) |
| 가중치 진화·변경 영향 보고서 | UI·라우터 계약 변경 (동결) |

## 2. 파일 구성

| 파일 | 역할 |
| --- | --- |
| `engine.py` | `AdaptiveLearningEngine` — 프로토콜 12 메서드 + 증거 조회 + 자동 갱신 정책 |
| `workflow.py` | `UpdateOrchestrator` — 11단계 워크플로, 단계 로그·진행률·실패 처리 |
| `lifecycle.py` | `ModelLifecycleManager` — 상태 오버레이, A06 메타데이터, 계수 이력 |
| `gate.py` | `PromotionGate` — A05 7개 검사, `gate_error()` |
| `analysis.py` | 가중치 진화(A03), 변경 영향(A04), 동일 기준 비교, 조합 주효과(계약 DTO) |
| `records.py` | 계약에 없는 내부 값 객체(게이트 보고서·예측 스냅샷·영향 보고서·11단계 추적 등) |
| `state.py` | `AdaptiveState` + `StateRepository` (원자적 JSON 저장, 백업, 복구) |
| `config.py` | `PromotionPolicy`(A05 임계값), `AutoUpdatePolicy`(A01), `EngineSettings` |
| `benchmark.py` | A02 전략 벤치마크 (ADR 증거 전용, 제품 학습 경로 아님) |
| `strategies.py` | **R1.1** 스트리밍 전략(RLS·가중 SGD·windowed), 모델 기저 재구성, 드리프트 검출, 통제 정상/드리프트 비교, artifact 왕복으로 전략 후보 등록 |
| `ADR.md` | ADR-0003-01(R1.0 채택/제외) + R1.1 재검토 결과(§7) |
| `../../docs/adaptive/R11_ADAPTIVE_REPORT.md` | **R1.1** WO-R11-0001 산출물 보고서(벤치 수치·Gate A 대응·NOT RUN) |

## 3. 프로토콜 표면

동결된 12 메서드는 시그니처까지 일치한다(파라미터 이름·종류·동기 여부).

```
request_update(project_id, payload) -> UpdateJob
train_candidate(job_id) -> UpdateJob
compare_models(payload) -> ModelComparisonResult
analyze_weight_delta(payload) -> WeightDeltaReport
analyze_combination_impact(payload) -> CombinationImpactReport
validate_candidate(model_version_id) -> ModelVersion
promote_model(model_version_id, payload) -> ModelVersion
reject_model(model_version_id, payload) -> ModelVersion
rollback_model(project_id, payload) -> RollbackResult
get_update_history(project_id, *, limit=50, offset=0) -> UpdateJobList
get_job_status(job_id) -> UpdateJob
get_active_model(project_id) -> ModelVersion | None
```

계약에 자리가 없는 증거는 **모듈 전용** 메서드로만 노출한다(새 와이어 필드 없음).

```
get_job_trace(job_id)                       11단계 추적
get_gate_report(model_version_id)           A05 검사별 actual/threshold/reason
get_update_impact(model_version_id)         A04 전체 보고서
get_weight_evolution(candidate, base)       A03 전체 보고서(계수 이력 포함)
get_prediction_snapshot(id) / get_active_prediction_snapshot(project_id)
get_change_history(project_id)
get_operational_metrics(project_id)         A08
get_auto_update_policy / set_auto_update_policy / evaluate_auto_update / apply_auto_update
benchmark_strategies(project_id)            A02
```

## 4. 11단계 워크플로

`UpdateOrchestrator.run()`이 WO-0003 §2의 순서를 그대로 실행한다. 계약의 `JobStep` enum은 8개로
고정되어 있으므로, 단계별 결과는 `JobStepLog.detail`에 담고 11단계 추적은 별도로 보존한다.

| # | 추적 단계 | 계약 `JobStep` 로그 | 핵심 결과(detail) |
| --- | --- | --- | --- |
| 1 | `register_actual_measurement` | `validate_input` | 데이터 fingerprint, 신규/수정/삭제 측정 수, 갱신 사유, 완전행·배합 수 |
| 2 | `dataset_snapshot` | `build_snapshot` | `snapshot_id`, `content_hash`, counts |
| 3 | `active_model_lookup` | (1번 로그에 포함) | 활성 모델 id/버전/상태, 초기 모델 여부 |
| 4 | `train_candidate` | `train_candidate` | 후보 id/버전, 알고리즘, 부모 모델, 전처리 설정, 학습 시간 |
| 5 | `compare_models` | `evaluate_candidate`, `compare_models` | 동일 스냅샷 재평가 지표, 승자, 가중치 진화 요약 |
| 6 | `quality_and_constraint_verification` | (7·9번 로그에 포함) | 계수 유한성·최대 크기, 데이터 충분성 수치, 응답 제약 정의 |
| 7 | `full_combination_reprediction` | `validate_candidate` | 예측 스냅샷 id, 예측/요청/실패 조합 수, 제약 위반·범위 밖 조합 |
| 8 | `impact_analysis` | `validate_candidate`, `promote` | 영향 조합 수, 최대 변화, 잔차 개선, 범위 밖 |
| 9 | `promotion_decision` | `validate_candidate` | 게이트 보고서(7검사), 판정(승격/보류/검증만) |
| 10 | `atomic_activation` | `promote` | 활성 모델, 이전 모델, 예측 스냅샷 id, 지표 차이 |
| 11 | `change_history` | `finalize` | 판정, 소요 시간, 이력 기록 |

- 진행률: 1 → 10 → 20 → 30 → 55 → 70 → 78 → 86 → 92 → 97 → 100.
- 실패 시: 실패 단계 `failed`, 남은 단계 `skipped`, `finalize` 로그 `FAILED`, `UpdateJob.status
  = FAILED` + `error(code, message, detail)`.
- **상태 변경은 10단계의 단일 커밋에서만 일어난다.** 그 전에 실패하면 활성 모델·예측 세트는
  전혀 바뀌지 않는다(부분 업데이트 차단).

## 5. 상태와 원자성 (A07)

- `AdaptiveState` 한 문서에 jobs, 모델 레코드, 활성 모델 포인터, 예측 스냅샷, 활성 예측 포인터,
  게이트 보고서, 영향 보고서, 변경 이력, 멱등 원장, 데이터 fingerprint, 11단계 추적, 지표,
  자동 갱신 정책을 담는다.
- `StateRepository.save()`는 `temp 파일 → fsync → os.replace`로 교체한다. 이전 문서는 `.bak`으로
  남기고, 손상된 문서는 `.corrupt-<시각>`으로 격리한 뒤 백업을 읽는다.
- 승격/롤백은 포인터·상태·예측 스냅샷을 **한 번의 저장**으로 함께 기록하므로, "운영 모델과 예측
  데이터가 같은 버전"이라는 A06 불변식이 깨지는 창이 없다.
- 재시작 복구: 로드 시 `RUNNING` 작업을 `FAILED`(`code=INTERRUPTED`)로 확정하고, 남아 있던 단계는
  실패/스킵으로 마감한다. `QUEUED` 작업은 그대로 남아 `train_candidate`로 재개할 수 있다.
- 동시성: 프로세스 내 `RLock` + 프로젝트별 실행 표시. 같은 프로젝트의 두 번째 작업은
  `CONFLICT`(409). 다중 프로세스가 필요하면 `state.py`만 교체하면 된다(Protocol 동기 유지).

## 6. 모델 lifecycle (A06) — 통합 시 주의

WO-0002는 모델 아티팩트와 레지스트리를 소유하고, WO-0003은 운영 lifecycle을 소유한다. 그 결과:

- `regression.fit_model`이 돌려주는 `ModelVersion.status`는 항상 `CANDIDATE`다.
- WO-0003은 `ModelRecord`에 권위 있는 상태를 두고, 모델 버전을 반환할 때 **오버레이**한다
  (`status`, `promotion_decision`). 그래서 `promote_model`이 돌려주는 모델은 `ACTIVE`지만,
  WO-0002 쪽 객체는 여전히 `CANDIDATE`다.
- **따라서 lifecycle 조회는 반드시 `AdaptiveLearningEngine.get_active_model(project_id)`를 쓴다.**
  `regression.list_models(status=ACTIVE)`는 WO-0003이 승격한 모델을 보여주지 않는다.
- 근본 해결은 WO-0002 계약에 상태 setter를 추가하는 것이며, 이는 동결 계약 개정 사항이라
  Lead Engineer가 PO 판단을 받아야 한다(`CONTRACT_LOCK.md` §6). 그때까지는 오버레이 방식이
  계약을 건드리지 않는 유일한 방법이다.
- 프로젝트 최초 호출 시 WO-0002 레지스트리에서 `ACTIVE` 모델을 찾아 포인터를 시드한다(픽스처의
  `v1` 같은 기존 운영 모델과 자연스럽게 이어진다).

## 7. 승격 게이트 (A05)

`PromotionPolicy`(설정 JSON 가능)로 임계값을 관리하고, 검사마다 `actual`/`threshold`/`reason`을
남긴다. `blocking=False`는 "비교 대상이 없어 판정 불가"를 PASS로 위장하지 않기 위한 표시다.

| 검사 | 내용 | 기본 임계값 |
| --- | --- | --- |
| `training_success` | 모든 응답의 계수·절편·평가 존재 | — |
| `validation_performance` | 같은 스냅샷에서 재평가한 지표 비교(초기 모델은 비차단) | 후보가 기준보다 5% 이상 나쁘면 실패 (`max_metric_degradation_ratio`), `min_r2` 선택 |
| `numerical_stability` | 유한 계수, 최대 크기, 표준화 계수 퍼짐(조건 프록시), 유한 RMSE. **전략 후보**는 추가로 발산 여부·식별 부분공간 조건수·기준선 대비 정확도 비율·드리프트 판정을 검사(정상 0.5%, 드리프트 5%) | `1e6`, `1e8`, 0.005 / 0.05 |
| `response_constraints` | 재예측 값 자체를 응답 스키마 `min/max`·`sum_100_group`으로 **재계산** 검증 | 위반률 0% |
| `excessive_prediction_shift` | 기준 모델 대비 조합별 상대 변화율·변화 조합 비율 | 25%, 50% (초기 모델 비차단) |
| `data_sufficiency` | 완전행·포함 배합·응답별 실측 수 | 8 / 4 / 4 |
| `full_reprediction` | 유효 조합 전부 예측 성공 | 실패 0 |

- `Response Constraint`는 회귀 엔진이 보고한 위반 목록을 믿지 않고 예측값에서 다시 계산한다
  (방어적 이중 검사).
- 게이트 실패 시 작업은 `SUCCEEDED`로 끝나되 후보는 `CANDIDATE`로 남고 `PromotionDecision(HELD)`가
  기록된다(활성 모델 유지). `validate_candidate`는 실패 시 `CONSTRAINT_VIOLATION`(422) 또는
  `INSUFFICIENT_DATA`(422)를 던지고 상태를 바꾸지 않는다.
- `force=true` 승격은 게이트를 우회하지만, 보고서에 `forced=true`와 실패 검사가 그대로 남고
  결정 사유에 `[forced: …]`가 붙는다. PASS로 기록되지 않는다.
- 게이트 보고서는 (후보, 기준 모델, 데이터 fingerprint, 정책 digest, forced)가 같으면 재사용한다.
  데이터가 바뀌면 fingerprint가 달라져 자동으로 다시 계산한다.

## 8. 분석 보고서 (A03/A04)

계약 DTO(`WeightDeltaReport`, `CombinationImpactReport`)는 필드가 동결되어 있어 A03/A04의 모든
정보를 담을 수 없다. 그래서 두 층으로 나눴다.

- 계약 DTO: 호출자가 기대하는 요약(계수 delta, l1/l2/max, 주효과 목록). `l1/l2/max`는 상위 `top_n`
  절단이 아니라 **비교한 전체 항** 기준이다.
- 내부 보고서: `WeightEvolutionReport`(절편 delta, 인자별 영향도, 계수 이력, 비교 불가 사유),
  `UpdateImpactReport`(이전/이후 예측, 절대·상대 delta, 실제값, 이전/이후 잔차, 영향 조합 수,
  최대 변화 조합, 제약 위반, 범위 밖 조합, 잔차 개선). 작업 단계의 `detail`과 증거 조회로 노출.

지켜지는 규칙:

- 모든 수치는 학습된 모델의 계수·예측에서 계산한다. 조합 간 연관계수 같은 상수는 없다.
- 예측값과 실측값은 필드로 분리한다. 실측이 없으면 `actual_value`·잔차는 `null`이다.
- 스키마(레벨·열)나 전처리(표준화·차수·교호작용·결측 정책·인코더)가 바뀌면 계수 비교 불가로
  표시하고 사유를 나열한다.

## 9. 자동 갱신 정책 (A01)

`AutoUpdatePolicy`는 프로젝트별로 `enabled`(활성/비활성), 트리거, 전략, 최소 신규 실측 수,
최대 경과 시간, 성능 저하 비율, 자동 승격 여부를 가진다. 엔진은 스케줄러를 돌리지 않고
평가(`evaluate_auto_update`)와 실행 훅(`apply_auto_update`)을 제공한다.

- 비활성이면 항상 `should_update=false`(꺼짐 스위치).
- 활성 모델이 없고 기준 fingerprint도 없으면 "부트스트랩" 1회.
- 신규 실측 ≥ 임계값 → `data_threshold`.
- 현재 데이터에서 활성 모델 오차가 자기 스냅샷 오차보다 임계 비율 이상 악화 → `performance_degradation`
  (현재 데이터 평가를 위해 probe 스냅샷 1개를 만든다. 이 규칙을 설정한 경우에만).
- 마지막 갱신 후 경과 시간 초과 → `scheduled`.
- 자동 실행도 동일 이벤트 멱등 규칙을 따른다(같은 fingerprint면 기존 작업 반환).

## 10. 중복 실행 방지 (A01)

요청 fingerprint = (프로젝트, 트리거, 전략, 기준 모델, auto_promote, notes, **데이터 fingerprint**).

- 대기/실행 중인 동일 요청은 기존 작업을 그대로 반환한다.
- 완료된 동일 요청도 `dedupe_window_seconds`(기본 300초) 안이면 기존 작업을 반환한다(더블 서브밋
  방지). 창이 지나면 의도적 재실행으로 본다. `0`이면 완료 작업 중복 제거를 끈다.
- 실패/취소 작업은 중복으로 보지 않아 즉시 재시도할 수 있다.
- 학습은 상태 기계(`QUEUED`만 학습 가능)와 프로젝트 실행 표시로 이중 방어한다.

## 11. 오류 코드

계약의 `ErrorCode`만 사용한다(새 코드 없음).

| 상황 | 코드 | HTTP |
| --- | --- | --- |
| 미지원 전략, 다른 프로젝트 모델, 요청 형식 | `VALIDATION_ERROR` | 422 |
| 없는 작업/모델/프로젝트 | `NOT_FOUND` | 404 |
| 학습 데이터 부족, 게이트 데이터 부족 | `INSUFFICIENT_DATA` | 422 |
| 게이트 실패(성능·안정성·제약·변화량·재예측) | `CONSTRAINT_VIOLATION` | 422 |
| 상태 전이 위반(이미 완료된 작업 학습 등) | `INVALID_STATE_TRANSITION` | 409 |
| 동시 작업 충돌, 오래된 후보, 기대 활성 모델 불일치 | `CONFLICT` | 409 |
| 계수 없음 | `ARTIFACT_UNAVAILABLE` | 409 |

## 12. 설정 예시

```json
{
  "metric": "rmse",
  "max_metric_degradation_ratio": 0.05,
  "max_coefficient_magnitude": 1000000.0,
  "max_condition_proxy": 100000000.0,
  "max_constraint_violation_rate": 0.0,
  "max_prediction_shift_ratio": 0.25,
  "max_shifted_combination_rate": 0.5,
  "min_complete_rows": 8,
  "min_included_combinations": 4,
  "min_actual_measurements_per_response": 4,
  "require_full_reprediction": true,
  "impact_absolute_tolerance": 1e-06,
  "impact_top_rows": 20
}
```

```python
engine = AdaptiveLearningEngine(
    data, regression,                      # WO-0001, WO-0002 구현
    state_path="var/adaptive/state.json",  # 재시작 복구
    policy=PromotionPolicy.from_file("policy.json"),
)
```

임계값은 **합성 데이터 기준 출발점**이며 현업 기준으로 확정된 값이 아니다(PO가 현업 비율·판정
임계값을 확정하지 않았다). 배포 시 현장 정책 문서를 `PromotionPolicy.from_file`로 주입해야 한다.

## 13. 알려진 한계 / 통합 체크리스트 (Lead Engineer)

0. **실 엔진 배선(검증 완료)**: WO-0001 `SqliteDataEngine` + WO-0002 `RegressionEngine`로 실제
   워크플로를 실행해 검증했다. 스냅샷 페이로드는 프로토콜 표면에 없으므로 `snapshot_reader`를
   반드시 넘겨야 한다(빠뜨리면 후보 학습이 `ARTIFACT_UNAVAILABLE`로 실패한다).

   ```python
   from backend.modules.data import Database, SqliteDataEngine
   from backend.modules.regression import RegressionEngine

   data = SqliteDataEngine(Database("var/amre.sqlite"))
   regression = RegressionEngine(data, snapshot_reader=data.get_snapshot_payload)
   adaptive = AdaptiveLearningEngine(data, regression, state_path="var/adaptive/state.json")
   ```

   실측(샘플 프로젝트 108배합/638실측): 1회차 초기 모델 승격 → 6건 실측 수정(+5%) 후 2회차에서
   후보 RMSE 0.54864 < 기존 0.55149, 게이트 7검사 통과, 106/106 재예측, 영향 106조합(최대
   +0.2985, 0.78%), 가중치 l1 0.1866, 롤백으로 기존 모델·예측 스냅샷 복원, 실측 664건 보존.
1. **lifecycle 오버레이**: WO-0002 레지스트리에는 상태 setter가 없다. `get_active_model`을 통해서만
   승격 결과가 보인다(§6). 계약 개정 없이 완전히 합치려면 WO-0002가 `promote`/`archive` 훅을
   제공해야 한다.
2. **모델 레지스트리 지속성**: WO-0002의 `InMemoryModelRepository`는 프로세스 로컬이다. 프로세스를
   재시작하면 모델 버전이 사라지므로, 이 엔진은 가리키는 모델이 없으면 활성 포인터를 비우고
   `None`을 돌려준다(거짓 상태를 유지하지 않는다). 프로세스 재시작 복구를 실제로 쓰려면
   `RegressionEngine(..., repository=<durable ModelRepository>)`로 지속 저장소를 주입해야 한다.
   이 엔진 자체의 상태(작업·lifecycle·예측 스냅샷·이력)는 파일로 복구된다.
3. **학습은 동기**: `train_candidate`가 끝까지 돌고 반환한다(계약·mock과 동일). 워커 큐로 바꾸려면
   같은 메서드 안에서 큐에 넣고 `get_job_status`로 폴링하면 된다. 계약 변경 불필요.
4. **`incremental`/`windowed`**: 422로 거부한다(ADR-0003-01). UI에서 선택지를 숨기거나 사유를
   표시해야 한다. `challenger`는 허용된다.
5. **스냅샷 비용**: 각 작업과 자동 갱신의 성능 저하 규칙이 WO-0001에 스냅샷을 만든다. 스냅샷
   정리 정책은 WO-0001 소유다.
6. **fingerprint 비용**: 요청마다 전체 배합·실측을 훑어 digest를 만든다. 대규모 배합(수천)에서는
   조회 비용이 커진다. 캐시 키 후보: (측정 수, 최신 timestamp).
7. **게이트 임계값**: 기본값은 합성 데이터에서 온 것이며 현업 기준이 아니다(§12).
8. **2차항·교호작용**: A02/ADR은 1차 기본을 전제로 벤치마크했다. 후보 학습은 기준 모델의
   전처리 설정을 그대로 물려받아 계수 비교 가능성을 유지한다. 1차/2차 비교 자체는 WO-0002
   소유(`DegreeComparison`)이며 이 엔진이 만들지 않는다. WO-0002가 2차를 채택한 모델을 기준으로
   주면 그 설정이 후보에도 이어진다.
9. **다중 프로세스**: 저장소가 프로세스 로컬 JSON이다. 다중 프로세스 배포 시 `state.py`만 교체.
10. **holdout에만 들어간 실측 수정**: 한 배합의 실측만 바꾸고 그 배합이 학습/검증 분할의 검증
    쪽에 떨어지면 계수는 변하지 않는다(정상 동작). 변경 영향 보고서가 0으로 나오면 이것을 먼저
    확인해야 한다 — 데이터·모델이 실제로 안 바뀐 것이지 계산 오류가 아니다.

## 14. 테스트

```
python3 -m pytest tests/modules/adaptive -q     # 133 passed
python3 -m pytest tests/contracts -q            # 153 passed (계약 회귀 없음)
python3 scripts/contract_manifest.py --check    # 계약 파일 무변경 확인
```

| 파일 | 검증 |
| --- | --- |
| `test_protocol.py` | 프로토콜 시그니처 일치, 모듈 경계(다른 모듈·mock·네트워크 금지) |
| `test_config.py` | 정책·설정 검증, JSON 왕복, digest, 페이지 상한 |
| `test_state.py` | 원자 저장, 백업 복구, 손상 격리, 메모리 모드, 정리(prune) |
| `test_request_update.py` | 트리거 5종, 멱등(대기/완료/재시도), 신규·수정·삭제 감지, 동시 실행 충돌 |
| `test_workflow.py` | 11단계 추적, 계약 단계 순서, 상세 결과, 실패 3종, 보류, 초기 모델 |
| `test_gate.py` | 7검사별 차단, 초기 모델 비차단, force 기록, 오류 코드, 보고서 왕복 |
| `test_lifecycle.py` | 검증·승격·반려·롤백, 오래된 후보, 기대 모델 불일치, 모델·예측 일관성 |
| `test_weight_evolution.py` | 계수 delta 수치 검증, 절편, 인자 영향도, 비교 불가 표시, 이력 |
| `test_impact.py` | 이전/이후 예측·delta·잔차 재계산, 실측 분리, 영향 수·최대 변화, 범위 밖 |
| `test_analysis_contract.py` | 동일 기준 비교, 주효과·범위 스윕 독립 재계산 |
| `test_recovery.py` | 재시작, 중단 작업 복구, 대기 작업 재개, 손상 문서 |
| `test_benchmark_and_metrics.py` | RLS≡OLS, SGD 순서 의존, 결정성, A08 지표 |
| `test_auto_update.py` | 정책 활성/비활성, 데이터·스케줄·성능 트리거, 상태 왕복 |
