# samples/mock_fixtures — ADOP0003 공통 Synthetic Material Ratio Fixture

네 에이전트(WO-0001~0004)가 같은 데이터로 개발·검증하기 위한 고정 픽스처입니다.
`python3 samples/generate_fixtures.py`로 언제든 동일하게 재생성됩니다.

## 구성

| 파일 | 내용 |
| --- | --- |
| `fixtures.json` | 프로젝트·인자 5·응답 7·배합 24·측정 168+4·스냅샷 1·모델 2·예측 2·업데이트 작업 3 |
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
- 모델 `v1`(ACTIVE, OLS) / `v2`(CANDIDATE, polynomial degree 2), 스냅샷 `snp_...0001`
- 예측 `prd_...0001`(정상) / `prd_...0002`(설계 영역 밖 경고 포함)

## 주의

- 이 픽스처는 **계약 검증용**이며 실제 공정 데이터가 아닙니다.
- PREDICTED 측정은 모델 평가·적합에 사용되지 않습니다.
- 파일을 수정하지 말고 생성기를 고친 뒤 재생성하세요.
