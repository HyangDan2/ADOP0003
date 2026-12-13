# tests/e2e — 통합 E2E (WO-0004 + 통합 단계)

브라우저 기반 E2E(Playwright 등)와 실 백엔드 통합 시나리오를 위한 자리입니다.

- 최소 시나리오: 프로젝트 생성 → 인자/응답 정의 → 배합 생성 → 측정 등록 → 스냅샷 →
  적합 → 예측 → 업데이트 작업 → 승격/롤백.
- 외부 네트워크 없이 실행되어야 합니다(로컬 서버만 사용).

## 현재 상태 (Gate B)

- API 수준 통합 E2E는 `tests/integration/test_gate_b_e2e.py`에 있습니다.
  `create_app()`을 실 엔진(SQLite·회귀·적응)으로 띄워 위 시나리오 전체를 HTTP로 실행합니다.
- 브라우저 E2E는 Gate B에서 수동/스크립트(Python Playwright, headless Chromium)로
  `uvicorn` + Vite dev server에 대해 7개 화면을 순회하고 콘솔/페이지 오류 0건을 확인했습니다.
  스크립트는 저장소에 커밋하지 않았습니다(폐쇄망 의존성 없이 재현하려면 별도 QA 발주 필요).
- `tests/contracts/test_api_contract.py`는 계약 와이어 검증(참조 mock)으로 계속 유지됩니다.
