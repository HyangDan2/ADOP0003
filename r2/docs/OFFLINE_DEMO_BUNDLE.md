# WO-R2-B01-0004 — 합성(데모) 모드 · Linux 폐쇄망 번들

이 문서는 R2 B0.1의 **실DB 기반 합성 모드**와 **Linux 오프라인 번들** 경로를 정리합니다.
구현은 `r2/backend/mock/**`(demo DB·demo mode)와 `scripts/r2/**`(패키징·검증·실행 엔트리포인트)에 있고,
운영 가격 엔진(`r2/backend/service/pricing.py`·`costing.py`)과 프론트엔드 컴포넌트는 건드리지 않았습니다.

## 1. 데이터 경로 분리

| 구분 | 경로 (기본값) | 소유/용도 |
|---|---|---|
| 데이터 루트 | `R2_DATA_HOME` = `<repo or package>/var/r2` | 이 워크스트림이 정하는 기준 경로 |
| **운영 DB** | `<root>/amre.sqlite3` | WO-R2-B01-0001/0002의 영속화 대상. **데모 모드는 열지도 만들지도 않음** |
| **데모(합성) DB** | `<root>/demo/demo.sqlite3` | 합성 fixture 전용. 같은 디렉터리를 공유하지 않음 |
| 서빙 데이터 | `<root>/demo/dataset_from_db.json` | 데모 DB에서 **읽어 되돌린** 데이터셋(API가 제공) |
| 데모 상태 | `<root>/demo/demo_mode.json` | 마지막 준비 결과(경로·해시·건수·load action) |

`assert_demo_target()`은 ① 운영 DB 경로 ② `demo/` 밖의 경로 ③ 운영 DB 파일명 재사용을 모두 거부합니다.
이미 `origin <> 'sample'`인 행이 있는 DB에는 합성 데이터를 덮어쓰지 않습니다(운영 데이터 보호).

## 2. 데모 DB (실DB 기반 합성 모드)

- 스키마 `r2-demo-db-1`: `parts` · `spec_definitions` · `price_observations` · `observation_specs`
  · `product_models` · `bom_lines` · `bom_line_specs` · `scenarios` · `scenario_rows`
  · `scenario_row_specs` · `dataset_meta` · `demo_load_log` + 뷰 2개
  (`v_active_observations`, `v_part_price_summary`). 가격·사양·BOM·시나리오가 실제 테이블이고,
  JSON blob 하나를 넣는 방식이 아닙니다.
- 사양 값은 `value_type`(`int`/`float`/`text`)과 함께 저장해, 되돌릴 때 원본 JSON의 숫자형이 그대로 보존됩니다.
- 적재는 `BEGIN IMMEDIATE` 단일 트랜잭션, 재적재는 idempotent(중복 0), 모든 적재/초기화는 `demo_load_log`에 기록됩니다.
- **검증(verify)**: 건수(100/1,224/1,221/8/46/3), 외래키, 사양 키 선언 일치, 통화 형식, 개정 체인,
  `origin='sample'` 여부, 그리고 **DB → JSON 왕복이 커밋된 fixture와 바이트 동일**한지까지 확인합니다.

```bash
python3 scripts/r2/demo_control.py paths            # 두 DB 경로 확인
python3 scripts/r2/demo_control.py init   --home var/r2
python3 scripts/r2/demo_control.py verify --home var/r2
python3 scripts/r2/demo_control.py reset  --home var/r2   # 샘플 초기화
```

## 3. 데모 모드 실행

`r2/backend/mock/demo_mode.py`가 데모 DB를 준비(없으면 init, 있으면 재사용, `--demo-reset`이면 reset)하고,
DB에서 읽어 낸 스냅샷을 데이터 소스로 API를 만듭니다. 계산은 실제 엔진이 수행하며 가짜 응답 경로는 없습니다.

```bash
python3 scripts/r2/run_offline.py --web-dir r2/frontend/dist            # 개발 트리에서 실행
python3 scripts/r2/run_offline.py --demo-reset --prepare-only          # 데모 DB만 준비하고 종료
```

B0.1 참조 서비스는 계산 상태를 메모리에 두므로, 기동 중 입력한 가격 갱신은 재기동 시 합성 초기 상태로 돌아갑니다
(영속화·복원 유지는 WO-R2-B01-0001/0002 범위).

## 4. Linux 폐쇄망 번들

R-07의 **방법**만 사용하고 스크립트는 R2 전용으로 새로 작성했습니다(R1.x 파일 0줄 수정).

```bash
# 1) 런타임 wheelhouse (pip download, 빌드 호스트에서 1회)
pip download --only-binary=:all: -d var/r2/wheels -r r2/requirements-r2.lock.txt
# 2) 프론트엔드 번들
cd r2/frontend && ln -sfn ../../frontend/node_modules node_modules && npm run build && cd ../..
# 3) 번들 빌드 (커밋 고정)
python3 scripts/r2/build_offline_bundle.py --sha HEAD \
    --wheels var/r2/wheels --requirements r2/requirements-r2.lock.txt \
    --web-dist r2/frontend/dist --outdir var/r2/dist
# 4) 폐쇄망 검증
python3 scripts/r2/verify_offline_bundle.py \
    --archive var/r2/dist/adop0003-r2-b01-<sha7>-linux-x86_64-py312.tar.gz \
    --evidence var/r2/evidence/verify
```

번들 구성: `app/r2/` · `app/scripts/r2/` · `app/tests/r2/`(고정 커밋 그대로) · `web/` · `wheels/` ·
`requirements.lock.txt` · `run.py` · `install.sh` · `start.sh` · `README-OFFLINE.md` · `rc/` ·
`RC_INFO.json` · `MANIFEST.md` · `SHA256SUMS.txt`.
R1.x 트리(`backend/`, `frontend/`, `tests/modules`, `release/`, `samples/`, 루트 `docs/`)는
의도적으로 제외하며, 섞여 들어오면 빌드가 실패합니다.

`verify_offline_bundle.py`가 기록하는 항목: `SHA256SUMS` 검증 → `PIP_NO_INDEX`·죽은 프록시·`rc/netguard`
(enforce) 상태 설치 → 기동·헬스 → 데모 데이터(origin/건수)·데모 DB 실제 행 수 → 4개 메뉴/대시보드/부품 100/제품 8/시나리오 3 →
샘플 시나리오로 가격 갱신(관련 모델만 변동, 무관 모델 불변) → 복원 → 동일 오리진 UI → 프로세스 소켓 감사(비루프백 0)
→ `demo_db reset` + `verify` → 재기동(합성 기준선 복귀) → netguard DENY 0.
결과는 `verify-report.json`/`verify-summary.json`과 로그로 남습니다.

## 5. 산출물 위치

번들·wheelhouse·증거는 모두 비공개 로컬 경로(`var/`, `.gitignore`)에 두며 외부에 업로드하지 않습니다.
