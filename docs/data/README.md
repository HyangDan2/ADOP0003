# WO-0001 — Data Engine (Subagent A)

계약: [`../architecture/CONTRACT_LOCK.md`](../architecture/CONTRACT_LOCK.md) · API: `docs/architecture/API_SPEC.json`
Protocol: `DataEngineProtocol` (31 methods)

## 책임

프로젝트·인자·응답·배합·측정·스냅샷·가져오기/내보내기·검증의 **정본 저장소**를 구현합니다.

- 인자: categorical(levels) / continuous(range, discrete_values, unit)
- 응답: `continuous` / `bounded` / `percentage_0_100` / `sum_100_group`
- 배합: 안정 파생 ID, 제외 상태와 사유
- 측정: ACTUAL / PREDICTED / MISSING provenance 분리, repeats, timestamp, source_note
- 스냅샷: frozen, content_hash, counts, restore
- 검증: 범위·그룹 합·중복·미측정·제외 배합 규칙

## 하지 않는 것

- 모델 적합/예측(WO-0002), 승격/롤백(WO-0003), UI(WO-0004)
- PREDICTED 값을 ACTUAL로 변환하거나 학습 데이터에 섞는 것
- 스냅샷 수정

## 완료 기준

1. `DataEngineProtocol`의 31개 메서드가 시그니처 그대로 구현됨.
2. `tests/contracts/test_protocols.py`·`test_entities.py`·`test_measurement_provenance.py` 통과.
3. `samples/mock_fixtures/fixtures.json`을 그대로 로드해 `validate_dataset`이 `is_valid=true`.
4. CSV/JSON/XLSX round-trip에서 배합·측정 provenance가 보존됨.
5. 스냅샷 복원이 원본 counts와 hash를 재현함.

## 참고

- `docs/architecture/DATA_FORMAT.md` — 교환 형식
- `backend/api/mock/data_engine.py` — 동작 참조(mock, 제품 품질 아님)
- `samples/generate_fixtures.py` — 공통 데이터 생성기
