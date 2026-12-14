# tests/contracts — 계약 검증 (동결 증빙)

| 파일 | 검증 |
| --- | --- |
| `test_entities.py` | Project/Factor/Response/Combination 형태·제약·안정 ID |
| `test_measurement_provenance.py` | ACTUAL/PREDICTED/MISSING 분리와 discriminated union |
| `test_model_lifecycle.py` | 상태 전이, 스냅샷 frozen, UpdateJob 일관성 |
| `test_protocols.py` | Protocol ↔ mock 시그니처 완전 일치, 라우터 의존 규칙 |
| `test_openapi.py` | OpenAPI 3.1.0, 57 operation, 에러 봉투, 외부 URL 금지, 최신성 |
| `test_fixtures.py` | 공통 픽스처 유효성, hash 재계산, seed/restore |
| `test_api_contract.py` | HTTP 블랙박스 계약(에러·provenance·dataset·모델·적응) |
| `test_manifest.py` | CONTRACT_MANIFEST 최신성 |
| `test_model_scope.py` | 모델 범위(허용 4종·비지원 4종 422), 다항/교호작용 특성 설정과 모델 기록·예측 재현, 1차/2차 비교 기록 규칙 |
| `test_r11_additions.py` | R1.1 가산 리비전(`huber`, `rls`/`forgetting_sgd`, 전략 파라미터, 예측/신뢰구간·제약·진단·raw terms), R1.0 payload 하위호환, 3·4차 422 |

```bash
python3 -m pytest tests/contracts -q
```
