# Dataset Exchange Format — R1.0

데이터 가져오기/내보내기는 **와이드 테이블** 하나를 기준으로 합니다. CSV·XLSX·JSON 모두 같은
논리 구조를 사용하며, `POST /projects/{id}/dataset/export` 결과를 그대로 다시 import해도
같은 배합·측정이 재현됩니다.

## 1. 와이드 테이블 컬럼

| 컬럼 | 필수 | 의미 |
| --- | --- | --- |
| `combination_id` | 아니오 | 있으면 그 ID를 사용, 없으면 인자값으로 파생 |
| `exclusion_status` | 아니오 | `included` / `excluded` (기본 included) |
| `exclusion_reason` | 조건부 | excluded일 때 사유 |
| `<factor.name>` | 예 | 인자 이름. categorical은 **label** 또는 `level_id` 허용 |
| `<response.name>` | 아니오 | 응답 값. 빈 값이면 MISSING |
| `<response.name>__type` | 아니오 | `ACTUAL` / `PREDICTED` / `MISSING` (기본: 값이 있으면 ACTUAL) |
| `<response.name>__model` | 조건부 | `__type=PREDICTED`일 때 필수인 `model_version_id` |
| `<response.name>__note` | 아니오 | `source_note` (최대 200자) |

예시:

```csv
combination_id,exclusion_status,exclusion_reason,resin_ratio,additive_ratio,cure_temp,substrate,additive_type,viscosity,viscosity__type,viscosity__model,viscosity__note,adhesion,adhesion__type,...
cmb_02d2...,included,,45,1.75,120,PET,STD,982.4,ACTUAL,,2026-12 배치,3.12,ACTUAL,...
```

## 2. JSON

두 형태를 허용합니다.

### (a) rows 형식 — 내보내기 결과

```json
{
  "schema_version": "1.0.0",
  "contract_version": "R1.0",
  "project": { "...": "..." },
  "factors": [ "..." ],
  "responses": [ "..." ],
  "rows": [
    {
      "combination_id": "cmb_...",
      "exclusion_status": "included",
      "resin_ratio": 45,
      "viscosity": 982.4,
      "viscosity__type": "ACTUAL"
    }
  ]
}
```

### (b) combinations 형식 — 사람이 쓰기 쉬운 형식

```json
{
  "combinations": [
    {
      "factor_values": {"resin_ratio": 45, "substrate": "PET"},
      "measurements": [
        {"response": "viscosity", "value_type": "ACTUAL", "value": 982.4, "source_note": "batch A"}
      ]
    }
  ]
}
```

`factor_values` 키는 인자 **name**입니다. categorical 값은 label 또는 `level_id`.

## 3. 가져오기 규칙

- 요청 본문은 `data_base64` (최대 20 MiB decoded). `format`은 `csv` / `xlsx` / `json`.
- `dry_run=true`면 아무것도 저장하지 않고 예상 건수와 현재 데이터 검증 결과만 반환합니다.
- `column_mapping`으로 외부 컬럼명을 계약 이름으로 매핑할 수 있습니다: `{"Resin %": "resin_ratio"}`.
- factor 값이 없거나 범위를 벗어나면 그 **행**을 건너뛰고 `validation.issues`에 남깁니다.
- ACTUAL이 이미 있는 (배합, 응답)은 건너뛰고 `skipped_rows`에 계산합니다.
- 값이 비어 있으면 `MISSING`으로 기록합니다(경고 issue).
- `PREDICTED` 행은 `__model`이 없으면 저장하지 않고 INFO issue를 남깁니다.
- `create_snapshot=true`(기본)면 import 후 스냅샷을 만듭니다.

## 4. 내보내기 규칙

- `format`: `csv` | `xlsx` | `json`
- `include_predicted`(기본 false): PREDICTED 측정 포함 여부
- `include_excluded`(기본 false): 제외 배합 포함 여부
- 결과: `{filename, content_base64, sha256, row_count, exported_at}`
- `sha256`은 **실제 파일 바이트**의 해시입니다.
- CSV는 UTF-8(BOM 없음), 헤더는 위 컬럼 순서를 따릅니다.

## 5. 제약과 검증

- `percentage_0_100` 응답은 0~100 밖의 값이 ERROR.
- `bounded` 응답은 min/max 밖의 값이 ERROR.
- `sum_100_group` 응답은 같은 `group_id`의 ACTUAL이 모두 있을 때 합이 100(±1e-6)이어야 하며,
  아니면 ERROR. 일부만 있으면 INFO.
- 제외 배합에 ACTUAL이 있으면 WARNING(적합에는 사용되지 않음).
- 모든 응답이 MISSING인 배합은 INFO.
- `is_valid = (error_count == 0)`.

## 6. 스냅샷과의 관계

스냅샷 payload는 이 와이드 구조가 아니라 canonical JSON
(`project/factors/responses/combinations/measurements`)이며 `content_hash`로 증명됩니다.
CSV/JSON 내보내기는 스냅샷이 아니므로, 재현이 필요하면 스냅샷 ID를 함께 보관하세요.
