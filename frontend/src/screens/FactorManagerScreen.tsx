import { useMemo, useState } from 'react';
import { api, errorMessage, isApiError } from '../api/client';
import { loadCombinations } from '../api/loaders';
import type { CombinationGenerateInput, FactorCreateInput, ResponseCreateInput } from '../api/wire';
import { useData, useProject } from '../app/ProjectContext';
import { useConfirm, useToast } from '../components/feedback';
import {
  Button,
  Checkbox,
  Empty,
  Field,
  Loading,
  Modal,
  PageHead,
  Panel,
  Pill,
  Segmented,
  Select,
  TextInput,
  Tabs,
} from '../components/ui';
import { formatInteger } from '../lib/format';
import { settings, type ExclusionRule } from '../lib/settings';
import type { Factor, ResponseEntity } from '../api/types';
import type { FactorLevelInput } from '../api/wire';

type ModalState<T> = { mode: 'create' | 'edit'; item?: T } | null;

const OPERATORS: Array<{ value: ExclusionRule['operator']; label: string }> = [
  { value: 'lt', label: '<' },
  { value: 'lte', label: '≤' },
  { value: 'gt', label: '>' },
  { value: 'gte', label: '≥' },
  { value: 'eq', label: '=' },
  { value: 'neq', label: '≠' },
];

/**
 * Mirrors the design engine's candidate grid so the preview equals what generation will
 * produce: levels for categorical, discrete values first, then a step grid capped at 50
 * values, otherwise the range endpoints.
 */
function factorCapacity(factor: Factor): number {
  if (factor.factor_type === 'categorical') return factor.levels.length;
  if (factor.discrete_values.length > 0) return factor.discrete_values.length;
  if (factor.range && factor.range.step) {
    const count = Math.floor((factor.range.max - factor.range.min) / factor.range.step + 1e-9) + 1;
    return count > 0 && count <= 50 ? count : 2;
  }
  return factor.range ? 2 : 0;
}

export function FactorManagerScreen() {
  const { project, detail, detailLoading, reloadDetail } = useProject();
  const projectId = project?.project_id ?? '';
  const toast = useToast();
  const confirm = useConfirm();
  const [tab, setTab] = useState<'factors' | 'responses'>('factors');
  const [factorModal, setFactorModal] = useState<ModalState<Factor>>(null);
  const [responseModal, setResponseModal] = useState<ModalState<ResponseEntity>>(null);
  const [busy, setBusy] = useState(false);

  const [generateForm, setGenerateForm] = useState<CombinationGenerateInput>({
    strategy: 'full_factorial',
    max_combinations: 500,
    skip_existing: true,
    keep_exclusions: true,
    random_seed: 42,
  });

  const [rules, setRules] = useState<ExclusionRule[]>(() => settings.rules(projectId));
  const [ruleDraft, setRuleDraft] = useState<{
    factor_id: string;
    operator: ExclusionRule['operator'];
    value: string;
    reason: string;
  }>({ factor_id: '', operator: 'gt', value: '', reason: '설계 조건 위반' });

  const combinations = useData(() => loadCombinations(api, projectId), [projectId]);

  const estimate = useMemo(() => {
    if (!detail) return 0;
    return detail.factors.reduce((total, factor) => {
      const capacity = factorCapacity(factor);
      return total * (capacity || 0);
    }, 1);
  }, [detail]);

  const matched = useMemo(() => {
    if (!detail || !combinations.data) return new Map<string, string[]>();
    const result = new Map<string, string[]>();
    for (const rule of rules.filter((item) => item.enabled)) {
      const ids: string[] = [];
      for (const combination of combinations.data.items) {
        if (combination.exclusion_status === 'excluded') continue;
        const raw = combination.factor_values[rule.factor_id];
        if (raw === undefined) continue;
        let hit = false;
        if (typeof raw === 'string') {
          hit = rule.operator === 'eq' ? raw === rule.value : rule.operator === 'neq' ? raw !== rule.value : false;
        } else {
          const target = Number(rule.value);
          if (Number.isNaN(target)) continue;
          hit =
            rule.operator === 'lt'
              ? raw < target
              : rule.operator === 'lte'
                ? raw <= target
                : rule.operator === 'gt'
                  ? raw > target
                  : rule.operator === 'gte'
                    ? raw >= target
                    : rule.operator === 'eq'
                      ? raw === target
                      : raw !== target;
        }
        if (hit) ids.push(combination.combination_id);
      }
      result.set(rule.rule_id, ids);
    }
    return result;
  }, [rules, combinations.data]);

  const totalMatched = useMemo(() => {
    const ids = new Set<string>();
    matched.forEach((list) => list.forEach((id) => ids.add(id)));
    return ids;
  }, [matched]);

  if (!project) {
    return <Empty title="프로젝트가 없습니다" description="먼저 프로젝트를 생성하세요." />;
  }
  if (detailLoading || !detail) {
    return <Loading label="인자와 응답을 불러오는 중입니다…" />;
  }

  const saveRules = (next: ExclusionRule[]) => {
    setRules(next);
    settings.saveRules(projectId, next);
  };

  const handleFactorDelete = async (factor: Factor) => {
    const ok = await confirm({
      title: '인자를 삭제할까요?',
      message: (
        <p>
          <strong>{factor.display_name}</strong> 인자를 삭제합니다. 배합이 이미 존재하면 계약에 따라
          삭제가 거부되며, 그때는 배합을 먼저 정리해야 합니다.
        </p>
      ),
      confirmLabel: '삭제',
      tone: 'danger',
    });
    if (!ok) return;
    try {
      await api.factors.remove(factor.factor_id);
      toast.push('인자를 삭제했습니다.', 'ok');
      await reloadDetail();
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    }
  };

  const handleResponseDelete = async (response: ResponseEntity) => {
    const ok = await confirm({
      title: '응답을 삭제할까요?',
      message: <p>{response.display_name} 응답을 삭제합니다. 연결된 측정값이 있으면 거부됩니다.</p>,
      confirmLabel: '삭제',
      tone: 'danger',
    });
    if (!ok) return;
    try {
      await api.responses.remove(response.response_id);
      toast.push('응답을 삭제했습니다.', 'ok');
      await reloadDetail();
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    }
  };

  const runGenerate = async () => {
    const input = { ...generateForm };
    const ok = await confirm({
      title: '배합 조합을 생성할까요?',
      message: (
        <div className="stack-sm">
          <p>
            예상 후보 <strong>{formatInteger(estimate)}</strong>개 · 전략{' '}
            <code>{input.strategy}</code> · 상한 {formatInteger(input.max_combinations ?? 500)}개
          </p>
          <p className="muted small">
            생성은 실제 배합 레코드를 만듭니다. 기존 배합과 같으면 건너뜁니다.
          </p>
        </div>
      ),
      confirmLabel: '생성',
    });
    if (!ok) return;
    setBusy(true);
    try {
      const result = await api.combinations.generate(projectId, input);
      toast.push(
        `후보 ${formatInteger(result.candidates)}개 · 신규 ${result.created.length}개 · 건너뜀 ${formatInteger(
          result.skipped_existing,
        )}${result.truncated ? ' (상한으로 잘림)' : ''}`,
        result.truncated ? 'warn' : 'ok',
      );
      await reloadDetail();
      combinations.reload();
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setBusy(false);
    }
  };

  const applyRules = async () => {
    if (totalMatched.size === 0) {
      toast.push('적용할 배합이 없습니다.', 'warn');
      return;
    }
    const reason = rules.find((rule) => rule.enabled)?.reason ?? '제외 규칙';
    const ok = await confirm({
      title: '제외 규칙을 적용할까요?',
      message: (
        <p>
          규칙에 해당하는 <strong>{formatInteger(totalMatched.size)}</strong>개 배합을 제외 상태로
          변경합니다. 사유: <code>{reason}</code>
        </p>
      ),
      confirmLabel: '적용',
      tone: 'danger',
    });
    if (!ok) return;
    setBusy(true);
    try {
      const ids = [...totalMatched];
      let updated = 0;
      for (let index = 0; index < ids.length; index += 500) {
        const result = await api.combinations.bulkUpdate({
          combination_ids: ids.slice(index, index + 500),
          exclusion_status: 'excluded',
          exclusion_reason: reason,
        });
        updated += result.updated.length;
      }
      toast.push(`${formatInteger(updated)}개 배합을 제외했습니다.`, 'ok');
      await reloadDetail();
      combinations.reload();
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="screen">
      <PageHead
        eyebrow="U02 · FACTOR MANAGER"
        title="인자 · 응답 설계"
        description="설계 인자와 반응을 정의하고, 조합 후보를 만들고, 제외 조건을 관리합니다."
        actions={
          <>
            {tab === 'factors' ? (
              <Button tone="primary" onClick={() => setFactorModal({ mode: 'create' })}>
                인자 추가
              </Button>
            ) : (
              <Button tone="primary" onClick={() => setResponseModal({ mode: 'create' })}>
                응답 추가
              </Button>
            )}
          </>
        }
      />

      <Tabs
        value={tab}
        onChange={setTab}
        items={[
          { key: 'factors', label: '인자', count: detail.factors.length },
          { key: 'responses', label: '응답', count: detail.responses.length },
        ]}
      />

      {tab === 'factors' ? (
        <Panel title="인자 목록" subtitle="범주형은 수준(Level), 연속형은 단위·유효 범위를 사용합니다." flush>
          {detail.factors.length === 0 ? (
            <Empty
              title="인자가 없습니다"
              description="인자를 추가하면 조합 생성의 기반이 만들어집니다."
              action={<Button onClick={() => setFactorModal({ mode: 'create' })}>인자 추가</Button>}
            />
          ) : (
            <table className="dense">
              <thead>
                <tr>
                  <th>#</th>
                  <th>표시명 / name</th>
                  <th>유형</th>
                  <th>수준 · 범위</th>
                  <th>단위</th>
                  <th>후보 수</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {detail.factors.map((factor) => (
                  <tr key={factor.factor_id}>
                    <td className="mono muted">{factor.order}</td>
                    <td>
                      <span>{factor.display_name}</span>
                      <span className="mono muted small block">{factor.name}</span>
                    </td>
                    <td>
                      <Pill tone={factor.factor_type === 'categorical' ? 'info' : 'muted'}>
                        {factor.factor_type === 'categorical' ? '범주형' : '연속형'}
                      </Pill>
                    </td>
                    <td className="small">
                      {factor.factor_type === 'categorical' ? (
                        <div className="level-chips">
                          {factor.levels.map((level) => (
                            <span key={level.level_id} className="chip">
                              {level.label}
                            </span>
                          ))}
                        </div>
                      ) : (
                        <span className="mono">
                          {factor.discrete_values.length > 0
                            ? factor.discrete_values.join(', ')
                            : `${factor.range?.min ?? '—'} ~ ${factor.range?.max ?? '—'} (step ${
                                factor.range?.step ?? '—'
                              })`}
                        </span>
                      )}
                    </td>
                    <td className="muted">{factor.unit ?? '—'}</td>
                    <td className="num mono">{factorCapacity(factor) || '—'}</td>
                    <td className="actions">
                      <Button size="sm" onClick={() => setFactorModal({ mode: 'edit', item: factor })}>
                        수정
                      </Button>
                      <Button size="sm" tone="ghost" onClick={() => handleFactorDelete(factor)}>
                        삭제
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Panel>
      ) : (
        <Panel title="응답 목록" subtitle="제약 유형과 범위는 학습·검증의 기준입니다." flush>
          {detail.responses.length === 0 ? (
            <Empty
              title="응답이 없습니다"
              description="응답(품질 지표)을 정의해야 모델을 학습할 수 있습니다."
              action={<Button onClick={() => setResponseModal({ mode: 'create' })}>응답 추가</Button>}
            />
          ) : (
            <table className="dense">
              <thead>
                <tr>
                  <th>#</th>
                  <th>표시명 / name</th>
                  <th>제약</th>
                  <th>범위</th>
                  <th>목표</th>
                  <th>단위</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {detail.responses.map((response) => (
                  <tr key={response.response_id}>
                    <td className="mono muted">{response.order}</td>
                    <td>
                      <span>{response.display_name}</span>
                      <span className="mono muted small block">{response.name}</span>
                    </td>
                    <td>
                      <Pill tone="muted">{response.constraint_type}</Pill>
                    </td>
                    <td className="mono small">
                      {response.min_value !== null || response.max_value !== null
                        ? `${response.min_value ?? '−∞'} ~ ${response.max_value ?? '∞'}`
                        : '—'}
                    </td>
                    <td className="mono small">{response.target_value ?? '—'}</td>
                    <td className="muted">{response.unit ?? '—'}</td>
                    <td className="actions">
                      <Button size="sm" onClick={() => setResponseModal({ mode: 'edit', item: response })}>
                        수정
                      </Button>
                      <Button size="sm" tone="ghost" onClick={() => handleResponseDelete(response)}>
                        삭제
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Panel>
      )}

      <div className="grid-2">
        <Panel title="조합 생성" subtitle="전체 요인 설계 또는 샘플링 전략으로 배합 후보를 만듭니다.">
          <div className="form-grid">
            <Field label="생성 전략">
              <Select
                value={generateForm.strategy ?? 'full_factorial'}
                onChange={(value) =>
                  setGenerateForm({ ...generateForm, strategy: value as CombinationGenerateInput['strategy'] })
                }
                options={[
                  { value: 'full_factorial', label: '전체 요인 설계 (full_factorial)' },
                  { value: 'random', label: '무작위 (random)' },
                  { value: 'latin_hypercube', label: '라틴 하이퍼큐브' },
                  { value: 'custom', label: '사용자 정의 (custom)' },
                ]}
              />
            </Field>
            <Field label="최대 조합 수" hint="계약 기본 상한 500">
              <TextInput
                type="number"
                min={1}
                value={String(generateForm.max_combinations ?? 500)}
                onChange={(value) =>
                  setGenerateForm({ ...generateForm, max_combinations: Number(value) || 1 })
                }
              />
            </Field>
            <Field label="시드">
              <TextInput
                type="number"
                value={String(generateForm.random_seed ?? 42)}
                onChange={(value) => setGenerateForm({ ...generateForm, random_seed: Number(value) || 0 })}
              />
            </Field>
          </div>
          <div className="check-row">
            <Checkbox
              checked={generateForm.skip_existing ?? true}
              onChange={(checked) => setGenerateForm({ ...generateForm, skip_existing: checked })}
              label="기존 배합 건너뛰기"
            />
            <Checkbox
              checked={generateForm.keep_exclusions ?? true}
              onChange={(checked) => setGenerateForm({ ...generateForm, keep_exclusions: checked })}
              label="제외 상태 유지"
            />
          </div>
          <div className="estimate-row">
            <div>
              <p className="stat-label">예상 후보</p>
              <p className="metric-value">{formatInteger(estimate)}</p>
            </div>
            <div>
              <p className="stat-label">현재 배합</p>
              <p className="metric-value">{formatInteger(detail.counts.combination_count)}</p>
            </div>
            <Button tone="primary" onClick={runGenerate} busy={busy} disabled={estimate === 0}>
              조합 생성
            </Button>
          </div>
          {estimate === 0 ? (
            <p className="notice warn small">
              수준 또는 유효 범위가 없는 인자가 있어 후보를 계산할 수 없습니다. 인자를 먼저 완성하세요.
            </p>
          ) : estimate > (generateForm.max_combinations ?? 500) ? (
            <p className="notice warn small">
              예상 후보 {formatInteger(estimate)}개가 상한 {formatInteger(generateForm.max_combinations ?? 500)}개를
              넘습니다. 초과분은 잘리므로 무작위·라틴 하이퍼큐브 전략을 쓰거나 상한을 조정하세요.
            </p>
          ) : null}
          <p className="muted small">
            후보 수는 엔진과 같은 규칙으로 계산합니다: 범주형은 수준 수, 연속형은 이산값 우선, 없으면
            범위/step 격자(50개 초과 시 최소·최대 2개)입니다.
          </p>
        </Panel>

        <Panel
          title="제외 조건"
          subtitle="규칙은 이 브라우저에 저장되고, 적용할 때 배합 상태를 API로 갱신합니다."
        >
          <div className="form-grid single">
            <Field label="인자">
              <Select
                value={ruleDraft.factor_id}
                onChange={(value) => setRuleDraft({ ...ruleDraft, factor_id: value })}
                options={[
                  { value: '', label: '인자 선택' },
                  ...detail.factors.map((factor) => ({ value: factor.factor_id, label: factor.display_name })),
                ]}
              />
            </Field>
            <div className="field-wide">
              <Field label="조건">
              <div className="inline-controls nowrap">
                <Select
                  value={ruleDraft.operator}
                  onChange={(value) =>
                    setRuleDraft({ ...ruleDraft, operator: value as ExclusionRule['operator'] })
                  }
                  options={OPERATORS}
                />
                {detail.factors.find((factor) => factor.factor_id === ruleDraft.factor_id)?.factor_type ===
                'categorical' ? (
                  <Select
                    value={ruleDraft.value}
                    onChange={(value) => setRuleDraft({ ...ruleDraft, value })}
                    options={[
                      { value: '', label: '수준 선택' },
                      ...(detail.factors
                        .find((factor) => factor.factor_id === ruleDraft.factor_id)
                        ?.levels.map((level) => ({ value: level.label, label: level.label })) ?? []),
                    ]}
                  />
                ) : (
                  <TextInput
                    type="number"
                    value={ruleDraft.value}
                    onChange={(value) => setRuleDraft({ ...ruleDraft, value })}
                  />
                )}
              </div>
              </Field>
            </div>
            <Field label="사유">
              <TextInput
                value={ruleDraft.reason}
                onChange={(value) => setRuleDraft({ ...ruleDraft, reason: value })}
              />
            </Field>
          </div>
          <div className="check-row">
            <Button
              size="sm"
              onClick={() => {
                if (!ruleDraft.factor_id || ruleDraft.value === '') {
                  toast.push('인자와 값을 선택하세요.', 'warn');
                  return;
                }
                const next: ExclusionRule[] = [
                  ...rules,
                  {
                    rule_id: `rule_${Date.now().toString(36)}`,
                    factor_id: ruleDraft.factor_id,
                    operator: ruleDraft.operator,
                    value:
                      detail.factors.find((factor) => factor.factor_id === ruleDraft.factor_id)?.factor_type ===
                      'categorical'
                        ? ruleDraft.value
                        : Number(ruleDraft.value),
                    reason: ruleDraft.reason || '제외 규칙',
                    enabled: true,
                  },
                ];
                saveRules(next);
              }}
            >
              규칙 추가
            </Button>
            <Button size="sm" tone="primary" onClick={applyRules} busy={busy} disabled={totalMatched.size === 0}>
              일괄 적용 ({formatInteger(totalMatched.size)})
            </Button>
          </div>
          {rules.length === 0 ? (
            <p className="muted small">등록된 규칙이 없습니다.</p>
          ) : (
            <ul className="rule-list">
              {rules.map((rule) => {
                const factor = detail.factors.find((item) => item.factor_id === rule.factor_id);
                const count = matched.get(rule.rule_id)?.length ?? 0;
                return (
                  <li key={rule.rule_id}>
                    <Checkbox
                      checked={rule.enabled}
                      ariaLabel="규칙 사용"
                      onChange={(checked) =>
                        saveRules(
                          rules.map((item) =>
                            item.rule_id === rule.rule_id ? { ...item, enabled: checked } : item,
                          ),
                        )
                      }
                    />
                    <span className="rule-text mono">
                      {factor?.display_name ?? rule.factor_id} <b>{OPERATORS.find((op) => op.value === rule.operator)?.label}</b>{' '}
                      {String(rule.value)}
                    </span>
                    <span className="muted small">{rule.reason}</span>
                    <span className={`pill ${count > 0 ? 'warn' : 'muted'}`}>{count}개</span>
                    <button
                      type="button"
                      className="icon-btn"
                      aria-label="규칙 삭제"
                      onClick={() => saveRules(rules.filter((item) => item.rule_id !== rule.rule_id))}
                    >
                      ✕
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
          {combinations.error ? <p className="field-error">{combinations.error}</p> : null}
        </Panel>
      </div>

      <Segmented
        value="info"
        onChange={() => undefined}
        ariaLabel=""
        options={[
          { value: 'info', label: `배합 ${formatInteger(detail.counts.included_combination_count)} 사용 · ${formatInteger(detail.counts.excluded_combination_count)} 제외` },
        ]}
      />

      {factorModal ? (
        <FactorFormModal
          state={factorModal}
          onClose={() => setFactorModal(null)}
          onSaved={async () => {
            setFactorModal(null);
            toast.push('인자를 저장했습니다.', 'ok');
            await reloadDetail();
          }}
          projectId={projectId}
        />
      ) : null}

      {responseModal ? (
        <ResponseFormModal
          state={responseModal}
          onClose={() => setResponseModal(null)}
          onSaved={async () => {
            setResponseModal(null);
            toast.push('응답을 저장했습니다.', 'ok');
            await reloadDetail();
          }}
        />
      ) : null}
    </div>
  );
}

function FactorFormModal({
  state,
  onClose,
  onSaved,
  projectId,
}: {
  state: { mode: 'create' | 'edit'; item?: Factor };
  onClose: () => void;
  onSaved: () => Promise<void>;
  projectId: string;
}) {
  const existing = state.item;
  const [name, setName] = useState(existing?.name ?? '');
  const [displayName, setDisplayName] = useState(existing?.display_name ?? '');
  const [factorType, setFactorType] = useState<'categorical' | 'continuous'>(
    existing?.factor_type ?? 'categorical',
  );
  const [unit, setUnit] = useState(existing?.unit ?? '');
  const [description, setDescription] = useState(existing?.description ?? '');
  const [order, setOrder] = useState(String(existing?.order ?? 0));
  const [levelsText, setLevelsText] = useState(
    existing?.levels.map((level) => level.label).join('\n') ?? '',
  );
  const [rangeMin, setRangeMin] = useState(String(existing?.range?.min ?? ''));
  const [rangeMax, setRangeMax] = useState(String(existing?.range?.max ?? ''));
  const [rangeStep, setRangeStep] = useState(String(existing?.range?.step ?? ''));
  const [discreteText, setDiscreteText] = useState(existing?.discrete_values.join(', ') ?? '');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const submit = async () => {
    setError(null);
    const levels: FactorLevelInput[] = levelsText
      .split('\n')
      .map((label) => label.trim())
      .filter(Boolean)
      .map((label, index) => {
        const previous = existing?.levels[index];
        return previous && previous.label === label
          ? { label, level_id: previous.level_id, order: index }
          : { label, order: index };
      });
    const range =
      rangeMin !== '' && rangeMax !== ''
        ? {
            min: Number(rangeMin),
            max: Number(rangeMax),
            step: rangeStep === '' ? null : Number(rangeStep),
          }
        : null;
    const discreteValues = discreteText
      .split(',')
      .map((value) => Number(value.trim()))
      .filter((value) => Number.isFinite(value));

    if (!name.trim()) {
      setError('name은 필수입니다.');
      return;
    }
    if (factorType === 'categorical' && levels.length === 0) {
      setError('범주형 인자는 수준이 1개 이상 필요합니다.');
      return;
    }
    if (factorType === 'continuous' && !range && discreteValues.length === 0) {
      setError('연속형 인자는 유효 범위 또는 이산값이 필요합니다.');
      return;
    }

    setSaving(true);
    try {
      if (state.mode === 'create') {
        const body: FactorCreateInput = {
          name: name.trim(),
          display_name: displayName.trim() || null,
          factor_type: factorType,
          unit: unit.trim() || null,
          description,
          order: Number(order) || 0,
          levels: factorType === 'categorical' ? levels : [],
          range: factorType === 'continuous' ? range : null,
          discrete_values: factorType === 'continuous' ? discreteValues : [],
        };
        await api.factors.create(projectId, body);
      } else if (existing) {
        await api.factors.update(existing.factor_id, {
          name: name.trim(),
          display_name: displayName.trim() || null,
          unit: unit.trim() || null,
          description,
          order: Number(order) || 0,
          levels: factorType === 'categorical' ? levels : [],
          range: factorType === 'continuous' ? range : null,
          discrete_values: factorType === 'continuous' ? discreteValues : [],
        });
      }
      await onSaved();
    } catch (cause) {
      setError(isApiError(cause) ? `${cause.message}${cause.details.map((detail) => ` · ${detail.field}: ${detail.reason}`).join('')}` : errorMessage(cause));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      title={state.mode === 'create' ? '인자 추가' : '인자 수정'}
      open
      onClose={onClose}
      width={680}
      footer={
        <>
          <Button onClick={onClose}>취소</Button>
          <Button tone="primary" onClick={submit} busy={saving}>
            저장
          </Button>
        </>
      }
    >
      <div className="form-grid">
        <Field label="name (계약 식별자)" hint="영문 소문자·숫자·밑줄 권장">
          <TextInput value={name} onChange={setName} placeholder="resin_ratio" />
        </Field>
        <Field label="표시명">
          <TextInput value={displayName} onChange={setDisplayName} placeholder="수지 배합비" />
        </Field>
        <Field label="유형">
          <Select
            value={factorType}
            onChange={(value) => setFactorType(value as 'categorical' | 'continuous')}
            disabled={state.mode === 'edit'}
            options={[
              { value: 'categorical', label: '범주형 (categorical)' },
              { value: 'continuous', label: '연속형 (continuous)' },
            ]}
          />
        </Field>
        <Field label="단위">
          <TextInput value={unit} onChange={setUnit} placeholder="wt% / °C" />
        </Field>
        <Field label="정렬 순서">
          <TextInput type="number" value={order} onChange={setOrder} />
        </Field>
        <Field label="설명">
          <TextInput value={description} onChange={setDescription} />
        </Field>
      </div>
      {factorType === 'categorical' ? (
        <Field label="수준 (한 줄에 하나)" hint="순서대로 level.order가 부여됩니다.">
          <textarea
            className="input textarea"
            rows={5}
            value={levelsText}
            onChange={(event) => setLevelsText(event.target.value)}
          />
        </Field>
      ) : (
        <>
          <div className="form-grid three">
            <Field label="최소">
              <TextInput type="number" value={rangeMin} onChange={setRangeMin} />
            </Field>
            <Field label="최대">
              <TextInput type="number" value={rangeMax} onChange={setRangeMax} />
            </Field>
            <Field label="step">
              <TextInput type="number" value={rangeStep} onChange={setRangeStep} />
            </Field>
          </div>
          <Field label="이산값 (쉼표 구분, 선택)" hint="값이 있으면 조합 생성은 이 목록을 사용합니다.">
            <TextInput value={discreteText} onChange={setDiscreteText} placeholder="35, 45, 55" />
          </Field>
        </>
      )}
      {error ? <p className="field-error">{error}</p> : null}
    </Modal>
  );
}

function ResponseFormModal({
  state,
  onClose,
  onSaved,
}: {
  state: { mode: 'create' | 'edit'; item?: ResponseEntity };
  onClose: () => void;
  onSaved: () => Promise<void>;
}) {
  const { project } = useProject();
  const existing = state.item;
  const [name, setName] = useState(existing?.name ?? '');
  const [displayName, setDisplayName] = useState(existing?.display_name ?? '');
  const [unit, setUnit] = useState(existing?.unit ?? '');
  const [constraint, setConstraint] = useState(existing?.constraint_type ?? 'continuous');
  const [minValue, setMinValue] = useState(String(existing?.min_value ?? ''));
  const [maxValue, setMaxValue] = useState(String(existing?.max_value ?? ''));
  const [target, setTarget] = useState(String(existing?.target_value ?? ''));
  const [groupId, setGroupId] = useState(existing?.group_id ?? '');
  const [description, setDescription] = useState(existing?.description ?? '');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const submit = async () => {
    setError(null);
    if (!name.trim()) {
      setError('name은 필수입니다.');
      return;
    }
    setSaving(true);
    try {
      if (state.mode === 'create') {
        if (!project) throw new Error('프로젝트가 선택되지 않았습니다.');
        const body: ResponseCreateInput = {
          name: name.trim(),
          display_name: displayName.trim() || null,
          unit: unit.trim() || null,
          constraint_type: constraint,
          min_value: constraint === 'sum_100_group' ? null : minValue === '' ? null : Number(minValue),
          max_value: constraint === 'sum_100_group' ? null : maxValue === '' ? null : Number(maxValue),
          target_value: target === '' ? null : Number(target),
          group_id: groupId.trim() || null,
          description,
        };
        await api.responses.create(project.project_id, body);
      } else if (existing) {
        await api.responses.update(existing.response_id, {
          name: name.trim(),
          display_name: displayName.trim() || null,
          unit: unit.trim() || null,
          target_value: target === '' ? null : Number(target),
          description,
        });
      }
      await onSaved();
    } catch (cause) {
      setError(errorMessage(cause));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      title={state.mode === 'create' ? '응답 추가' : '응답 수정'}
      open
      onClose={onClose}
      width={640}
      footer={
        <>
          <Button onClick={onClose}>취소</Button>
          <Button tone="primary" onClick={submit} busy={saving}>
            저장
          </Button>
        </>
      }
    >
      <div className="form-grid">
        <Field label="name (계약 식별자)">
          <TextInput value={name} onChange={setName} placeholder="viscosity" />
        </Field>
        <Field label="표시명">
          <TextInput value={displayName} onChange={setDisplayName} placeholder="점도" />
        </Field>
        <Field label="단위">
          <TextInput value={unit} onChange={setUnit} placeholder="cP" />
        </Field>
        <Field label="제약 유형" hint={state.mode === 'edit' ? '수정 API는 제약 유형을 변경하지 않습니다.' : undefined}>
          <Select
            value={constraint}
            onChange={(value) => setConstraint(value as ResponseEntity['constraint_type'])}
            disabled={state.mode === 'edit'}
            options={[
              { value: 'continuous', label: 'continuous' },
              { value: 'bounded', label: 'bounded' },
              { value: 'percentage_0_100', label: 'percentage_0_100' },
              { value: 'sum_100_group', label: 'sum_100_group' },
            ]}
          />
        </Field>
        <Field label="최소값">
          <TextInput
            type="number"
            value={minValue}
            onChange={setMinValue}
            disabled={state.mode === 'edit' || constraint === 'sum_100_group'}
          />
        </Field>
        <Field label="최대값">
          <TextInput
            type="number"
            value={maxValue}
            onChange={setMaxValue}
            disabled={state.mode === 'edit' || constraint === 'sum_100_group'}
          />
        </Field>
        <Field label="목표값">
          <TextInput type="number" value={target} onChange={setTarget} />
        </Field>
        <Field label="그룹 ID (sum_100_group)">
          <TextInput
            value={groupId}
            onChange={setGroupId}
            disabled={state.mode === 'edit' || constraint !== 'sum_100_group'}
          />
        </Field>
        <Field label="설명">
          <TextInput value={description} onChange={setDescription} />
        </Field>
      </div>
      {error ? <p className="field-error">{error}</p> : null}
    </Modal>
  );
}
