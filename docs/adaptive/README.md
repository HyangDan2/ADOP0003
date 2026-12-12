# WO-0003 — Adaptive Engine (Subagent C)

계약: [`../architecture/CONTRACT_LOCK.md`](../architecture/CONTRACT_LOCK.md)
Protocol: `AdaptiveEngineProtocol` (12 methods)

## 책임

업데이트 요청을 작업으로 만들고, 후보 모델을 학습·비교·검증한 뒤 승격/거절/롤백합니다.

- `request_update(project_id, UpdateRequest)` → `UpdateJob(QUEUED)`
- `train_candidate(job_id)` → 단계 로그가 있는 `UpdateJob`
- `compare_models` → 지표별 순위·승자·delta
- `analyze_weight_delta` → 계수 변화 L1/L2/최대 변화
- `analyze_combination_impact` → 인자/레벨별 예측 효과
- `validate_candidate` → CANDIDATE → VALIDATED
- `promote_model` / `reject_model` / `rollback_model`
- `get_update_history`, `get_job_status`, `get_active_model`

## 수명주기 (동결)

```
CANDIDATE → VALIDATED → ACTIVE → ARCHIVED
CANDIDATE/VALIDATED → REJECTED
ARCHIVED → ACTIVE (롤백만)
```

- 프로젝트당 ACTIVE 1개. 승격 시 기존 ACTIVE는 ARCHIVED.
- `expected_active_model_version_id` 불일치 시 409 `CONFLICT`.
- 끝난 job을 다시 학습하면 409 `INVALID_STATE_TRANSITION`.
- 작업 단계는 `JobStep` Enum 값으로 고정.

## 완료 기준

1. 12개 Protocol 메서드 구현, `tests/contracts/test_protocols.py` 통과.
2. `UpdateJob`의 QUEUED→RUNNING→SUCCEEDED/FAILED 전이와 `progress`, `steps`, `error` 일관성.
3. FIT/CANDIDATE 생성 후 자동 승격(`auto_promote=true`)과 수동 승격 모두 동작.
4. 롤백 후 active model과 archived 목록이 정확.
5. 동시 승격 경합에서 expected active 검증이 409를 반환.

## 참고

- `backend/api/mock/adaptive_engine.py` — mock 참조 구현
- `docs/architecture/ARCHITECTURE.md` §6, §7
