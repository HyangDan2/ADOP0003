# Error Codes — R1.0

모든 오류 응답은 다음 형태입니다.

```json
{
  "code": "CONFLICT",
  "message": "사람이 읽을 수 있는 설명",
  "details": [{"field": "combination_id", "reason": "이미 ACTUAL 측정이 있습니다"}],
  "request_id": "req_ab12cd34ef56",
  "timestamp": "2026-12-12T13:00:00Z",
  "contract_version": "R1.0"
}
```

`code`는 계약입니다. 문자열을 새로 만들지 말고 아래 표에 추가한 뒤 R1.x로 개정합니다.

| Code | HTTP | 의미 | 대표 상황 |
| --- | --- | --- | --- |
| `VALIDATION_ERROR` | 422 | 요청이 스키마/도메인 규칙을 위반 | 필수 필드 누락, 알 수 없는 필드, 잘못된 값 |
| `NOT_FOUND` | 404 | 리소스 없음 | project/factor/model/job/snapshot ID 미존재, 없는 경로 |
| `CONFLICT` | 409 | 현재 상태와 충돌 | 중복 factor 이름, ACTUAL 중복 등록, 레벨 삭제 불가 |
| `IMMUTABLE_RESOURCE` | 409 | 불변 리소스 수정 시도 | 스냅샷/예측 기록 변경 |
| `CONSTRAINT_VIOLATION` | 422 | 응답 제약 위반 | bounded/percent/sum_100 위반 |
| `VALUE_TYPE_MIXING` | 422 | provenance 혼입 시도 | ACTUAL에 model_version_id, PREDICTED에 repeats |
| `INVALID_STATE_TRANSITION` | 409 | 모델/작업 상태 전이 불가 | CANDIDATE→ACTIVE 직접 승격, 끝난 job 재학습 |
| `OUT_OF_DOMAIN` | 422 | 모델이 표현할 수 없는 입력 | 학습에 없던 categorical level |
| `MODEL_NOT_ACTIVE` | 409 | 예측 불가 모델 | REJECTED/ARCHIVED 모델로 예측 |
| `SNAPSHOT_MISMATCH` | 409 | 스냅샷과 현재 데이터 불일치 | 복원 대상 hash 불일치(실 구현) |
| `INSUFFICIENT_DATA` | 422 | 학습/평가에 데이터 부족 | 완전한 ACTUAL 행 부족 |
| `IMPORT_FORMAT_ERROR` | 422 | 가져오기 형식 오류 | 잘못된 base64, 헤더 없음, 파싱 실패 |
| `ARTIFACT_UNAVAILABLE` | 409 | 아티팩트/계수 없음 | 계수가 없는 모델의 계수 조회 |
| `PAYLOAD_TOO_LARGE` | 413 | 본문 초과 | dataset import 20 MiB 초과 |
| `INTERNAL_ERROR` | 500 | 예기치 않은 오류 | 버그. `request_id`로 로그 추적 |

## 규칙

- 4xx는 재시도로 해결될 수 있는 경우와 아닌 경우를 `code`로 구분합니다. `CONFLICT`는 상태를
  새로 읽은 뒤 재시도, `VALIDATION_ERROR`는 요청 수정이 필요합니다.
- `details`는 필드 단위 사유를 담고, 없으면 빈 배열입니다.
- `X-Request-ID` 헤더와 `request_id`는 동일합니다. 클라이언트가 보낸 값을 그대로 돌려줍니다.
