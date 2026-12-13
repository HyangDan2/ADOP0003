import { useState } from 'react';
import { errorMessage } from '../api/client';
import { createSampleProject } from '../lib/sampleProject';
import { useToast } from '../components/feedback';
import { Button, Field, Panel, TextInput } from '../components/ui';
import { useProject } from './ProjectContext';

export function Onboarding() {
  const toast = useToast();
  const { createProject, metaError, reloadProjects } = useProject();
  const [sampleBusy, setSampleBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [busy, setBusy] = useState(false);

  const runSample = async () => {
    setSampleBusy(true);
    try {
      const run = await createSampleProject(setMessage);
      await reloadProjects();
      toast.push(`샘플 프로젝트를 만들었습니다 · 배합 ${run.combinations} · 실측 ${run.measurements}`, 'ok');
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setSampleBusy(false);
      setMessage('');
    }
  };

  const runEmpty = async () => {
    if (!name.trim()) {
      toast.push('프로젝트 이름을 입력하세요.', 'warn');
      return;
    }
    setBusy(true);
    try {
      await createProject(name.trim(), description);
      toast.push('프로젝트를 만들었습니다. 인자·응답을 정의하세요.', 'ok');
      setName('');
      setDescription('');
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="onboarding">
      <div className="onboarding-head">
        <p className="eyebrow">ADOP0003 · MANUFACTURING AX WORKBENCH</p>
        <h1>적응형 배합비 엔진 (AMRE)</h1>
        <p className="page-desc">
          인자·배합 설계, 실측 데이터 관리, 회귀모델 학습, 미측정 배합 예측, 적응 갱신과 영향 분석을 한
          작업 공간에서 처리합니다. 프로그래밍·통계 지식 없이도 표·모델·게이트 화면으로 진행할 수 있습니다.
        </p>
      </div>

      {metaError ? (
        <div className="notice warn">
          <h2>API에 연결하지 못했습니다</h2>
          <p className="muted small">{metaError}</p>
          <p className="small">
            폐쇄망 실행: <code>uvicorn backend.api.main:create_app --factory --host 127.0.0.1 --port 8000</code>{' '}
            후 이 화면을 새로고침하세요. 개발 모드에서는 Vite가 <code>/api</code>를 8000 포트로 프록시합니다.
          </p>
        </div>
      ) : null}

      <div className="onboarding-grid">
        <Panel
          title="샘플 프로젝트로 바로 시작"
          subtitle="합성 데이터로 튜토리얼 8단계를 그대로 따라갈 수 있습니다."
          tone="default"
        >
          <ul className="plain">
            <li>
              <span>인자 4종 · 응답 2종</span>
              <span className="muted small">수지·첨가제·기재·타입</span>
            </li>
            <li>
              <span>전체 요인 설계 배합</span>
              <span className="muted small">3×3×2×2 = 36 조합</span>
            </li>
            <li>
              <span>실측 데이터</span>
              <span className="muted small">약 78% 배합 · 합성 공식</span>
            </li>
          </ul>
          <p className="muted small">
            샘플은 별도 프로젝트에 생성되며 실제 사용자 데이터와 분리됩니다. 값은 데모용 합성값입니다.
          </p>
          <Button tone="primary" onClick={runSample} busy={sampleBusy}>
            샘플 프로젝트 만들기
          </Button>
          {message ? <p className="muted small">{message}</p> : null}
        </Panel>

        <Panel title="빈 프로젝트 만들기" subtitle="현업 데이터를 직접 정의합니다.">
          <Field label="프로젝트 이름">
            <TextInput value={name} onChange={setName} placeholder="예: 2027 상반기 배합 최적화" />
          </Field>
          <Field label="설명">
            <TextInput value={description} onChange={setDescription} placeholder="선택 사항" />
          </Field>
          <Button onClick={runEmpty} busy={busy}>
            프로젝트 생성
          </Button>
          <p className="muted small">
            생성 후 인자·응답 정의 → 조합 생성 → 실측 등록 → 모델 학습 순으로 진행하세요.
          </p>
        </Panel>
      </div>

      <div className="onboarding-note">
        <p className="muted small">
          R1.0 계약: 알고리즘은 <code>ols</code>·<code>ridge</code>·<code>lasso</code> 세 가지이며, 다항
          차수(기본 1차 · 선택 2차)와 교호작용은 사용자 선택형 입력 특성입니다. PREDICTED 값은 학습에 쓰이지
          않고 ACTUAL로 승격되지 않습니다.
        </p>
      </div>
    </div>
  );
}
