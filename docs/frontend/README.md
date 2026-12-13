# WO-0004 — Frontend (Subagent D)

계약: [`../architecture/CONTRACT_LOCK.md`](../architecture/CONTRACT_LOCK.md)
OpenAPI: [`../architecture/API_SPEC.json`](../architecture/API_SPEC.json)

## 현재 상태 (R1.0 · WO-0004 완료)

`frontend/`는 **Manufacturing AX Workbench**입니다. 계약 타입, 전 operation API 클라이언트,
7개 화면(개요·인자/응답·배합 워크시트·모델 스튜디오·적응 갱신·영향 분석·이력/설정)을 제공하며
fixture/mock 모드는 없습니다. 모든 화면은 `/api/v1`의 실 백엔드만 읽고 씁니다.

```
frontend/src/
  api/types.ts      # R1.0 와이어 타입 + enum (OpenAPI와 테스트로 동기화, 동결)
  api/wire.ts       # 요청/응답 타입 (문서화된 계약 미러)
  api/client.ts     # fetch 래퍼, ErrorResponse → ApiError (실 API 전용)
  api/loaders.ts    # 화면별 데이터 로딩 조합
  screens/          # 7개 워크스페이스 화면
  components/       # UI, 차트, 피드백(토스트/확인)
  lib/              # 워크시트, CSV/XLSX, 포맷, 설정
  styles/           # 시스템 폰트 토큰, 라이트/다크
frontend/docs/      # WO-0004 완료·매핑·기술 문서, 스크린샷
```

## 개발 방법

```bash
cd frontend
npm ci
npm run test
npm run build
# 백엔드(실 엔진)와 함께 — 별도 터미널에서 bash scripts/dev_backend.sh
npm run dev            # http://127.0.0.1:5175, /api → 127.0.0.1:8000
```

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
