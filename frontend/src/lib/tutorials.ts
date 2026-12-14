/**
 * R1.1 tutorial track.
 *
 * The canonical definition lives in `samples/tutorials/r11_tutorial.json` so the sample data
 * shipped with the release and the in-app tutorial cannot drift apart. `tests/tutorials.test.ts`
 * compares this list with that file step by step (key, title, section, action).
 */

import type { SectionKey } from '../app/nav';

export interface TutorialStep {
  key: string;
  title: string;
  detail: string;
  section: SectionKey;
  action: string;
}

export const R11_TUTORIAL_REVISION = 'R1.1' as const;

export const R11_STEPS: TutorialStep[] = [
  {
    key: 'r11-constraints',
    title: '9. 제약 그룹 샘플 확인',
    section: 'worksheet',
    action: '워크시트 열기',
    detail:
      '샘플 프로젝트의 합계 100 제약(용제 A/B) 배합을 확인합니다. 데이터 검증 패널에 sum_100_group 이슈가 보이면 행 단위 표시도 함께 확인하세요.',
  },
  {
    key: 'r11-huber',
    title: '10. Huber 강건 회귀 후보',
    section: 'model',
    action: '모델 스튜디오 열기',
    detail:
      "알고리즘에서 huber를 선택해 학습을 시도합니다. 이 빌드의 엔진이 아직 huber를 실행하지 않으면 422 오류와 함께 '계약은 허용, 구현 미지원'이 표시됩니다 — 그것이 정상적인 정직한 결과입니다.",
  },
  {
    key: 'r11-intervals',
    title: '11. PI / CI 구간 확인',
    section: 'model',
    action: '구간 예측으로',
    detail:
      "모델 스튜디오의 '구간 예측 실행'을 눌러 예측구간(PI, 새 관측)과 신뢰구간(CI, 평균응답)을 함께 확인합니다. 구간이 없으면 '미산출'로 표시되며 CI를 PI로 대신하지 않습니다.",
  },
  {
    key: 'r11-diagnostics',
    title: '12. 수치 진단 읽기',
    section: 'model',
    action: '진단 패널로',
    detail:
      "VIF·조건수·잔차 요약·이상치 후보를 확인합니다. 값이 없으면 '미제공'입니다. 5·10 기준은 표시용 관례이지 엔진 판정이 아닙니다.",
  },
  {
    key: 'r11-strategy',
    title: '13. 전략 비교 실행',
    section: 'adaptive',
    action: '적응 갱신 열기',
    detail:
      '전략 비교 표에서 full_retrain·rls·forgetting_sgd·windowed·incremental·challenger를 실제 작업으로 실행하고 결과(status·소요·사유)를 비교합니다. 실행 불가 전략은 실패 사유가 남습니다.',
  },
  {
    key: 'r11-idempotent',
    title: '14. 멱등 갱신과 복구',
    section: 'adaptive',
    action: '갱신 요청으로',
    detail:
      '멱등 키를 확인하고 갱신을 요청합니다. 같은 키로 다시 요청하면 새 작업이 생기지 않습니다. 작업이 실패하면 복구 안내에 따라 새 키를 발급하거나 기준선 전략을 사용합니다.',
  },
  {
    key: 'r11-report',
    title: '15. 보고서 내보내기',
    section: 'model',
    action: '보고서 열기',
    detail:
      '모델/평가/진단/예측 보고서를 HTML·JSON·CSV로 내려받습니다. HTML은 인라인 스타일만 쓰는 단일 파일이라 폐쇄망에서 바로 열립니다.',
  },
  {
    key: 'r11-rollback',
    title: '16. 롤백과 이력 확인',
    section: 'history',
    action: '이력 열기',
    detail:
      '모델 버전 표에서 전략·차수·승격 결정을 확인하고 ARCHIVED 모델을 복원합니다. 계수 이력(Weight Evolution)에서 버전별 계수 변화를 추적합니다.',
  },
];
