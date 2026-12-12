# WO-0004 — Frontend (Subagent D)

계약: [`../architecture/CONTRACT_LOCK.md`](../architecture/CONTRACT_LOCK.md)
OpenAPI: [`../architecture/API_SPEC.json`](../architecture/API_SPEC.json)

## 현재 상태 (R1.0)

`frontend/`는 **계약 소비 골격**입니다. 제품 UI가 아니라, 계약 타입과 fixture 모드,
API 클라이언트, 4개 섹션 자리(개요·데이터·회귀·적응)를 제공합니다.

```
frontend/src/
  api/types.ts      # R1.0 와이어 타입 + enum (OpenAPI와 테스트로 동기화)
  api/client.ts     # fetch 래퍼, ErrorResponse → ApiError, fixture 모드 분기
  api/fixtures.ts   # samples/mock_fixtures 기반 오프라인 데이터 소스
  screens/          # 개요 / 데이터 / 회귀 / 적응 (자리)
  styles/           # 시스템 폰트 토큰, 라이트/다크
tests/contract.test.ts # enum 동등성, operation 수, 외부 리소스 금지
```

## 개발 방법

```bash
cd frontend
npm ci
npm run test
# 백엔드와 함께
npm run dev            # http://127.0.0.1:5175, /api → 127.0.0.1:8000
# 백엔드 없이 픽스처로
VITE_USE_FIXTURES=true npm run dev
```

`predev`/`prebuild`가 `samples/mock_fixtures`를 `public/fixtures`로 복사합니다.
복사본은 커밋하지 않습니다.

## 동결 규칙

1. `types.ts`의 enum/필드 이름을 바꾸지 않습니다. UI 전용 타입은 별도 파일에 추가합니다.
2. 오류는 `ApiError`의 `code`(ErrorCode)로 분기합니다. HTTP status 문자열 비교 금지.
3. PREDICTED와 ACTUAL을 같은 배지/색/열로 표현하지 않습니다. provenance는 항상 노출합니다.
4. 외부 폰트·CDN·이미지 호스트를 쓰지 않습니다(CSP `default-src 'self'`).
5. API 타입을 손으로 바꾸기 전에 OpenAPI를 재생성하고 계약 변경 절차를 따릅니다.

## 완료 기준 (WO-0004 자체)

1. `npm run build` (tsc + vite) 통과.
2. `npm run test`의 계약 테스트 통과.
3. 45개 path / 57 operations에 대한 화면·훅 매핑표 제출.
4. 표·폼·에러·빈 상태·로딩 상태가 계약 타입만으로 구현됨.
5. 모바일 390px과 데스크톱 1440px에서 레이아웃 검증.

## 참고

- `docs/architecture/DATA_FORMAT.md` — import/export UI
- `docs/collaboration/pickle/` — WO-0004 관련 메시지는 Pickle 송신함에 등록합니다(프로토콜 v1.0)
