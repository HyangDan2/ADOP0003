import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import * as contract from '../src/api/types';

const root = resolve(process.cwd(), '..');
const spec = JSON.parse(
  readFileSync(resolve(root, 'docs/architecture/API_SPEC.json'), 'utf8'),
) as {
  openapi: string;
  paths: Record<string, Record<string, unknown>>;
  components: { schemas: Record<string, { enum?: string[] }> };
  servers?: Array<{ url: string }>;
};

const fixtures = JSON.parse(
  readFileSync(resolve(root, 'samples/mock_fixtures/fixtures.json'), 'utf8'),
) as Record<string, unknown>;

const ENUMS: Record<string, readonly string[]> = {
  FactorType: Object.values(contract.FactorType),
  ExclusionStatus: Object.values(contract.ExclusionStatus),
  ConstraintType: Object.values(contract.ConstraintType),
  DataValueType: Object.values(contract.DataValueType),
  ModelLifecycleStatus: Object.values(contract.ModelLifecycleStatus),
  AlgorithmName: Object.values(contract.AlgorithmName),
  PreprocessingEncoder: Object.values(contract.PreprocessingEncoder),
  ImportanceMethod: Object.values(contract.ImportanceMethod),
  GenerationStrategy: Object.values(contract.GenerationStrategy),
  MetricName: Object.values(contract.MetricName),
  ValidationSplitMethod: Object.values(contract.ValidationSplitMethod),
  PolynomialDegreeDecision: Object.values(contract.PolynomialDegreeDecision),
  ImpactStrategy: Object.values(contract.ImpactStrategy),
  UpdateTriggerType: Object.values(contract.UpdateTriggerType),
  UpdateStrategy: Object.values(contract.UpdateStrategy),
  JobStatus: Object.values(contract.JobStatus),
  JobStep: Object.values(contract.JobStep),
  StepStatus: Object.values(contract.StepStatus),
  ValidationSeverity: Object.values(contract.ValidationSeverity),
  DatasetFormat: Object.values(contract.DatasetFormat),
  PromotionDecisionType: Object.values(contract.PromotionDecisionType),
  ErrorCode: Object.values(contract.ErrorCode),
};

describe('contract lock', () => {
  it('consumes OpenAPI 3.1', () => {
    expect(spec.openapi).toBe('3.1.0');
  });

  it('keeps every frontend enum identical to the API schema', () => {
    for (const [name, values] of Object.entries(ENUMS)) {
      const schema = spec.components.schemas[name];
      expect(schema, `missing schema ${name}`).toBeDefined();
      expect([...(schema?.enum ?? [])].sort()).toEqual([...values].sort());
    }
  });

  it('pins the contract version', () => {
    expect(contract.CONTRACT_VERSION).toBe('R1.0');
  });

  it('exposes the frozen operation set', () => {
    const operations = Object.values(spec.paths).flatMap((methods) =>
      Object.entries(methods).filter(([method]) =>
        ['get', 'post', 'patch', 'put', 'delete'].includes(method),
      ),
    );
    expect(operations).toHaveLength(57);
    expect(Object.keys(spec.paths).every((path) => path.startsWith(contract.API_PREFIX))).toBe(
      true,
    );
  });

  it('stays same-origin (closed network)', () => {
    expect(spec.servers?.every((server) => server.url.startsWith('http')) ?? false).toBe(false);
    const serialized = JSON.stringify(spec);
    expect(serialized.includes('https://')).toBe(false);
  });

  it('ships the shared fixture set the UI needs', () => {
    for (const key of ['project', 'factors', 'responses', 'combinations', 'models', 'update_jobs']) {
      expect(fixtures, key).toHaveProperty(key);
    }
    expect((fixtures.factors as unknown[]).length).toBe(5);
    expect((fixtures.responses as unknown[]).length).toBe(7);
  });

  it('does not load external fonts or scripts', () => {
    const html = readFileSync(resolve(root, 'frontend/index.html'), 'utf8');
    const css = readFileSync(resolve(root, 'frontend/src/styles/tokens.css'), 'utf8');
    expect(/https?:\/\//.test(html.replace(/http:\/\/(127\.0\.0\.1|localhost):8000/g, ''))).toBe(
      false,
    );
    expect(css.includes('@import')).toBe(false);
    expect(css.includes('url(http')).toBe(false);
  });
});
