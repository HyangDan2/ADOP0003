import { useMemo, useState } from 'react';
import { api, errorMessage } from '../api/client';
import { createSampleProject } from '../lib/sampleProject';
import { settings } from '../lib/settings';
import { R11_STEPS, type TutorialStep } from '../lib/tutorials';
import { useProject } from './ProjectContext';
import { useToast } from '../components/feedback';
import { Button, Pill } from '../components/ui';
import type { SectionKey } from './nav';
import { sectionLabel } from './nav';

type Step = TutorialStep;

const STEPS: Step[] = [
  {
    key: 'factors',
    title: '1. 인자 및 조합 생성',
    detail:
      '인자·응답 화면에서 설계 인자와 수준(또는 범위)을 확인하고, 조합 생성을 실행해 배합 후보를 만듭니다.',
    section: 'factors',
    action: '인자·응답 열기',
  },
  {
    key: 'measurements',
    title: '2. 실측값 등록',
    detail:
      '배합 워크시트에서 ACTUAL 셀을 더블클릭해 실측값을 입력합니다. CSV/XLSX 가져오기도 같은 경로를 씁니다.',
    section: 'worksheet',
    action: '워크시트 열기',
  },
  {
    key: 'first-model',
    title: '3. 최초 회귀모델 생성',
    detail:
      '모델 스튜디오에서 응답·알고리즘(ols/ridge/lasso)·차수·교호작용을 고르고 학습을 실행합니다.',
    section: 'model',
    action: '모델 스튜디오 열기',
  },
  {
    key: 'predict',
    title: '4. 미측정 조합 예측',
    detail:
      '활성 모델로 미측정 배합을 예측해 PREDICTED로 저장합니다. 예측값은 학습 입력이 되지 않습니다.',
    section: 'worksheet',
    action: '예측 실행 위치로',
  },
  {
    key: 'new-actual',
    title: '5. 신규 실측값 추가',
    detail: '적응 갱신의 신규 실측값 등록에서 배합·응답·값을 입력합니다. 등록 즉시 ACTUAL이 됩니다.',
    section: 'adaptive',
    action: '적응 갱신 열기',
  },
  {
    key: 'update',
    title: '6. Adaptive Update 실행',
    detail:
      '갱신을 요청하고 후보 학습을 실행합니다. 단계·진행률은 서버 UpdateJob 기록을 그대로 표시합니다.',
    section: 'adaptive',
    action: '갱신 작업 열기',
  },
  {
    key: 'impact',
    title: '7. 전체 조합 갱신 결과 확인',
    detail:
      '영향 분석에서 Before/After 모델의 배합별 예측 변화·Heatmap·실측 오차 개선/악화를 확인합니다.',
    section: 'impact',
    action: '영향 분석 열기',
  },
  {
    key: 'rollback',
    title: '8. 모델 Rollback',
    detail: '이력·설정의 모델 버전에서 ARCHIVED 모델을 복원하면 계약 규칙에 따라 ACTIVE로 되돌아갑니다.',
    section: 'history',
    action: '이력 열기',
  },
];

export function TutorialPanel({
  open,
  onClose,
  onNavigate,
}: {
  open: boolean;
  onClose: () => void;
  onNavigate: (section: SectionKey) => void;
}) {
  const toast = useToast();
  const { project, reloadProjects, selectProject } = useProject();
  const [state, setState] = useState(() => settings.tutorial());
  const [track, setTrack] = useState<'base' | 'r11'>('base');
  const [current, setCurrent] = useState(0);
  const [busy, setBusy] = useState(false);
  const [progressMessage, setProgressMessage] = useState('');

  const steps = track === 'base' ? STEPS : R11_STEPS;
  const index = Math.min(current, steps.length - 1);
  const step = steps[index];
  const completedCount = useMemo(
    () => steps.filter((item) => state.completed.includes(item.key)).length,
    [steps, state.completed],
  );

  if (!open) return null;

  const persist = (completed: string[], dismissed = state.dismissed) => {
    const next = { completed, dismissed };
    setState(next);
    settings.saveTutorial(next);
  };

  const toggleComplete = () => {
    const completed = state.completed.includes(step.key)
      ? state.completed.filter((key) => key !== step.key)
      : [...state.completed, step.key];
    persist(completed);
  };

  const createSample = async () => {
    setBusy(true);
    try {
      const run = await createSampleProject((message) => setProgressMessage(message));
      await reloadProjects();
      selectProject(run.projectId);
      toast.push(
        `샘플 프로젝트 생성 완료 · 배합 ${run.combinations} · 실측 ${run.measurements} (미측정 ${run.missingCombinations})`,
        'ok',
      );
      setProgressMessage('');
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
      setProgressMessage('');
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside className="tutorial" role="complementary" aria-label="튜토리얼">
      <header className="tutorial-head">
        <div>
          <p className="eyebrow">U08 · TUTORIAL</p>
          <h2>8단계 워크스루</h2>
        </div>
        <button
          type="button"
          className="icon-btn"
          aria-label="튜토리얼 닫기"
          onClick={() => {
            persist(state.completed, true);
            onClose();
          }}
        >
          ✕
        </button>
      </header>

      <div className="tutorial-track">
        <button
          type="button"
          className={track === 'base' ? 'active' : ''}
          onClick={() => {
            setTrack('base');
            setCurrent(0);
          }}
        >
          기본 8단계
        </button>
        <button
          type="button"
          className={track === 'r11' ? 'active' : ''}
          onClick={() => {
            setTrack('r11');
            setCurrent(0);
          }}
        >
          R1.1 추가 8단계
        </button>
      </div>

      <div className="tutorial-progress">
        <div className="progress">
          <span style={{ width: `${(completedCount / steps.length) * 100}%` }} />
        </div>
        <span className="muted small">
          {completedCount}/{steps.length} 완료
        </span>
      </div>

      <div className="tutorial-sample">
        <p className="small">
          샘플 프로젝트는 합성 데이터로 별도 프로젝트에 생성됩니다. 실제 사용자 데이터와 섞이지 않습니다.
        </p>
        <Button size="sm" onClick={createSample} busy={busy}>
          샘플 프로젝트 만들기
        </Button>
        {progressMessage ? <p className="muted small">{progressMessage}</p> : null}
        {project ? <p className="muted small">현재 프로젝트: {project.name}</p> : null}
      </div>

      <ol className="tutorial-steps">
        {steps.map((item, itemIndex) => (
          <li key={item.key}>
            <button
              type="button"
              className={itemIndex === index ? 'tutorial-step active' : 'tutorial-step'}
              onClick={() => setCurrent(itemIndex)}
            >
              <span className="tutorial-index">
                {state.completed.includes(item.key) ? '✓' : itemIndex + 1}
              </span>
              <span className="tutorial-label">{item.title}</span>
              {state.completed.includes(item.key) ? <Pill tone="ok">완료</Pill> : null}
            </button>
          </li>
        ))}
      </ol>

      <div className="tutorial-detail">
        <h3>{step.title}</h3>
        <p className="muted small">{step.detail}</p>
        <div className="tutorial-actions">
          <Button
            size="sm"
            tone="primary"
            onClick={() => {
              onNavigate(step.section);
              if (!state.completed.includes(step.key)) {
                persist([...state.completed, step.key]);
              }
            }}
          >
            {step.action}
          </Button>
          <Button size="sm" onClick={toggleComplete}>
            {state.completed.includes(step.key) ? '완료 취소' : '완료 표시'}
          </Button>
        </div>
        <p className="muted small">
          단계 {index + 1} / {steps.length} · {sectionLabel(step.section)}
        </p>
      </div>

      <footer className="tutorial-foot">
        <Button size="sm" onClick={() => setCurrent(Math.max(0, index - 1))} disabled={index === 0}>
          이전
        </Button>
        <Button
          size="sm"
          onClick={() => setCurrent(Math.min(steps.length - 1, index + 1))}
          disabled={index === steps.length - 1}
        >
          다음
        </Button>
        <Button
          size="sm"
          tone="ghost"
          onClick={() => {
            persist([]);
            setCurrent(0);
          }}
        >
          진행 초기화
        </Button>
      </footer>
    </aside>
  );
}

/** True when the tutorial should open automatically (first run, not dismissed). */
export function shouldAutoOpenTutorial(): boolean {
  const state = settings.tutorial();
  return !state.dismissed && state.completed.length === 0;
}

export async function pingApi(): Promise<string> {
  const meta = await api.meta();
  return `${meta.service} · ${meta.contract_version}`;
}
