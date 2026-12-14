# samples/mock_fixtures — ADOP0003 공통 Synthetic Material Ratio Fixture

네 에이전트(WO-0001~0004)가 같은 데이터로 개발·검증하기 위한 고정 픽스처입니다.
`python3 samples/generate_fixtures.py`로 언제든 동일하게 재생성됩니다.

## 구성

| 파일 | 내용 |
| --- | --- |
| `fixtures.json` | 프로젝트·인자 5·응답 7·배합 24·측정 168+4·스냅샷 1·모델 2·예측 2·업데이트 작업 3 |
| `r11_fixtures.json` | R1.1 가산 계약 형상 1벌 — `rls`/`forgetting_sgd` 작업과 전략 파라미터, 예측·신뢰구간과 `interval_level`, `constraint_applied`·합 100 그룹, `training_diagnostics`·`update_strategy`·`raw_terms`, 조정 R²·제약 위반율(구간 커버리지는 미측정 `null`). `synthetic: true`이며 엔진 증거가 아니다. `huber`는 모델 레코드를 꾸미지 않고 계약 enum/DTO 테스트로만 검증한다 |
| `dataset.csv` | ACTUAL/MISSING 와이드 데이터셋 (UTF-8, `__type`/`__note` 컬럼 포함) |
| `dataset.json` | 예측 포함 JSON Export 결과 |
| `index.json` | 엔드포인트 → 픽스처 키 매핑 |
| `README.md` | 이 문서 |

## 데이터 의미

- 인자: `resin_ratio`(30~60 wt%), `additive_ratio`(0.5~3.0 phr), `cure_temp`(90~150 °C), `substrate`(PET/PC/GLASS), `additive_type`(STD/LOW_HALO/HIGH_FLOW)
- 응답: `viscosity`, `adhesion`(0~5), `haze`(0~100), `cure_conversion`(0~100), `organic_phase`+`inorganic_phase`(`cured_composition` 합 100), `cost_index`
- 배합 24개 중 1개는 `excluded`(설비 점검), 2개는 전 항목 `MISSING`
- 4개 배합은 `repeats` 3회 측정, `value`는 반복 평균
- 2개 배합·2개 응답에 `PREDICTED` 측정이 함께 존재 — **ACTUAL과 절대 혼입되지 않음**
- 모델 `v1`(ACTIVE, OLS, 1차항) / `v2`(CANDIDATE, OLS + 2차항), 스냅샷 `snp_...0001`
- 예측 `prd_...0001`(정상) / `prd_...0002`(설계 영역 밖 경고 포함)

## 주의

- 이 픽스처는 **계약 검증용**이며 실제 공정 데이터가 아닙니다.
- PREDICTED 측정은 모델 평가·적합에 사용되지 않습니다.
- `r11_fixtures.json`은 R1.1 가산 계약(구간·진단·전략 파라미터)의 **형상**만 고정합니다. 수치는
  생성기 `derivation` 규칙으로 계산한 예시이며, 실제 엔진의 정확도·구간 보장 증거로 쓰지 않습니다.
- 파일을 수정하지 말고 생성기를 고쳐 재생성하세요. 생성기는 타임스탬프까지 고정하므로
  같은 입력이면 바이트 동일하게 재생성됩니다.
