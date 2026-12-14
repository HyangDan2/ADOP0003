/**
 * Synthetic sample project for first-run tutorial (U08).
 *
 * It is created through the public API into its own project so user data stays separate.
 * Values come from a documented synthetic formula — they are demo material, not KPI claims,
 * and the UI labels them as 합성(synthetic) everywhere they surface.
 */

import { api } from '../api/client';
import type { Combination, Factor, ResponseEntity } from '../api/types';

const FACTORS = [
  {
    key: 'resin',
    name: 'resin_ratio',
    display_name: '수지 배합비',
    factor_type: 'continuous' as const,
    unit: 'wt%',
    range: { min: 40, max: 50, step: 5 },
    description: '합성 샘플 인자',
  },
  {
    key: 'additive',
    name: 'additive_ratio',
    display_name: '첨가제 함량',
    factor_type: 'continuous' as const,
    unit: 'phr',
    range: { min: 1, max: 2, step: 0.5 },
    description: '합성 샘플 인자',
  },
  {
    key: 'substrate',
    name: 'substrate',
    display_name: '기재',
    factor_type: 'categorical' as const,
    unit: null,
    levels: ['PET', 'PC'],
    description: '합성 샘플 인자',
  },
  {
    key: 'additiveType',
    name: 'additive_type',
    display_name: '첨가제 타입',
    factor_type: 'categorical' as const,
    unit: null,
    levels: ['STD', 'LOW_HALO'],
    description: '합성 샘플 인자',
  },
];

const RESPONSES = [
  {
    name: 'viscosity',
    display_name: '점도',
    unit: 'cP',
    constraint_type: 'continuous' as const,
    min_value: 0,
    max_value: null,
    group_id: null,
    target_value: null,
  },
  {
    name: 'adhesion',
    display_name: '밀착력',
    unit: 'grade',
    constraint_type: 'bounded' as const,
    min_value: 0,
    max_value: 5,
    group_id: null,
    target_value: null,
  },
  // R1.1: a two-member sum-to-100 group so constraint indicators have real data to show.
  {
    name: 'solvent_a',
    display_name: '용제 A',
    unit: 'wt%',
    constraint_type: 'sum_100_group' as const,
    min_value: 0,
    max_value: 100,
    group_id: 'solvent',
    target_value: 100,
  },
  {
    name: 'solvent_b',
    display_name: '용제 B',
    unit: 'wt%',
    constraint_type: 'sum_100_group' as const,
    min_value: 0,
    max_value: 100,
    group_id: 'solvent',
    target_value: 100,
  },
];

export interface SampleRun {
  projectId: string;
  combinations: number;
  measurements: number;
  missingCombinations: number;
  snapshotId: string | null;
}

export type ProgressReporter = (message: string) => void;

function seededNoise(seedState: { value: number }): number {
  seedState.value = (seedState.value * 1664525 + 1013904223) % 4294967296;
  return seedState.value / 4294967296 - 0.5;
}

export async function createSampleProject(onProgress: ProgressReporter = () => undefined): Promise<SampleRun> {
  onProgress('샘플 프로젝트를 만드는 중입니다…');
  const project = await api.projects.create({
    name: '샘플 프로젝트 (합성 데이터)',
    description:
      'ADOP0003 체험용 합성 프로젝트입니다. 실제 공정 데이터가 아니며 튜토리얼 8단계를 따라갈 수 있습니다.',
  });

  onProgress('인자 4종을 정의합니다…');
  const factors: Record<string, Factor> = {};
  for (const [index, definition] of FACTORS.entries()) {
    const factor = await api.factors.create(project.project_id, {
      name: definition.name,
      display_name: definition.display_name,
      factor_type: definition.factor_type,
      unit: definition.unit,
      description: definition.description,
      order: index,
      range: definition.factor_type === 'continuous' ? definition.range : null,
      levels:
        definition.factor_type === 'categorical'
          ? (definition.levels ?? []).map((label, levelIndex) => ({ label, order: levelIndex }))
          : [],
      discrete_values: [],
    });
    factors[definition.key] = factor;
  }

  onProgress('응답 2종을 정의합니다…');
  const responses: Record<string, ResponseEntity> = {};
  for (const [index, definition] of RESPONSES.entries()) {
    const response = await api.responses.create(project.project_id, {
      name: definition.name,
      display_name: definition.display_name,
      unit: definition.unit,
      constraint_type: definition.constraint_type,
      min_value: definition.min_value,
      max_value: definition.max_value,
      group_id: definition.group_id,
      target_value: definition.target_value,
      description:
        definition.group_id === 'solvent'
          ? '합성 샘플 응답 · 용제 A+B 합계 100 제약'
          : '합성 샘플 응답',
      order: index,
    });
    responses[definition.name] = response;
  }

  onProgress('전체 요인 설계로 배합 조합을 생성합니다…');
  await api.combinations.generate(project.project_id, {
    strategy: 'full_factorial',
    max_combinations: 500,
    skip_existing: true,
    keep_exclusions: true,
    random_seed: 42,
  });

  const combinations: Combination[] = [];
  let offset = 0;
  for (;;) {
    const page = await api.combinations.query(project.project_id, { limit: 500, offset });
    combinations.push(...page.items);
    offset += page.items.length;
    if (page.items.length === 0 || offset >= page.total) break;
  }

  const substrateLevels = factors.substrate.levels;
  const typeLevels = factors.additiveType.levels;
  const substrateLabel = (value: unknown) =>
    substrateLevels.find((level) => level.level_id === value)?.label ?? '';
  const typeLabel = (value: unknown) =>
    typeLevels.find((level) => level.level_id === value)?.label ?? '';

  const ordered = [...combinations].sort((left, right) =>
    left.combination_id.localeCompare(right.combination_id),
  );
  const measured = ordered.slice(0, Math.max(1, Math.round(ordered.length * 0.78)));
  const seedState = { value: 20261213 };

  const rows = [] as Array<{
    combination_id: string;
    response_id: string;
    value: number;
    value_type: 'ACTUAL';
    source_note: string;
  }>;
  for (const combination of measured) {
    const resin = Number(combination.factor_values[factors.resin.factor_id] ?? 45);
    const additive = Number(combination.factor_values[factors.additive.factor_id] ?? 1.5);
    const substrate = substrateLabel(combination.factor_values[factors.substrate.factor_id]);
    const additiveType = typeLabel(combination.factor_values[factors.additiveType.factor_id]);
    const noise = seededNoise(seedState);
    const viscosity =
      900 +
      18 * (resin - 45) +
      140 * (additive - 1.5) +
      (substrate === 'PC' ? 25 : 0) +
      (additiveType === 'LOW_HALO' ? -45 : 0) +
      noise * 16;
    const adhesionRaw =
      3.1 +
      0.05 * (resin - 45) +
      0.45 * (additive - 1.5) +
      (substrate === 'PC' ? 0.12 : 0) +
      (additiveType === 'LOW_HALO' ? 0.18 : 0) +
      noise * 0.12;
    const adhesion = Math.min(5, Math.max(0, adhesionRaw));
    rows.push({
      combination_id: combination.combination_id,
      response_id: responses.viscosity.response_id,
      value: Number(viscosity.toFixed(2)),
      value_type: 'ACTUAL',
      source_note: '합성 샘플 데이터',
    });
    rows.push({
      combination_id: combination.combination_id,
      response_id: responses.adhesion.response_id,
      value: Number(adhesion.toFixed(3)),
      value_type: 'ACTUAL',
      source_note: '합성 샘플 데이터',
    });
    // Sum-to-100 group: A is derived from the formulation, B is its exact complement so the
    // group total is 100 to the cent and the constraint checker has nothing to flag.
    const solventA = Number((32 + 4.2 * (resin - 45) + (additiveType === 'LOW_HALO' ? 6 : 0) + noise * 2).toFixed(2));
    const solventB = Number((100 - solventA).toFixed(2));
    rows.push({
      combination_id: combination.combination_id,
      response_id: responses.solvent_a.response_id,
      value: solventA,
      value_type: 'ACTUAL',
      source_note: '합성 샘플 데이터 · sum_100_group',
    });
    rows.push({
      combination_id: combination.combination_id,
      response_id: responses.solvent_b.response_id,
      value: solventB,
      value_type: 'ACTUAL',
      source_note: '합성 샘플 데이터 · sum_100_group',
    });
  }

  onProgress(`실측값 ${rows.length}건(배합 ${measured.length}개)을 등록합니다…`);
  for (let index = 0; index < rows.length; index += 100) {
    await api.measurements.bulkCreate(project.project_id, {
      rows: rows.slice(index, index + 100),
      continue_on_error: true,
    });
  }

  onProgress('초기 스냅샷을 만듭니다…');
  let snapshotId: string | null = null;
  try {
    const snapshot = await api.snapshots.create(project.project_id, {
      label: '샘플 초기 데이터',
      include_predicted: false,
    });
    snapshotId = snapshot.snapshot_id;
  } catch {
    snapshotId = null;
  }

  onProgress('샘플 프로젝트 준비 완료');
  return {
    projectId: project.project_id,
    combinations: combinations.length,
    measurements: rows.length,
    missingCombinations: combinations.length - measured.length,
    snapshotId,
  };
}
