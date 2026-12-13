import { readFileSync, readdirSync, statSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const root = resolve(process.cwd());
const spec = JSON.parse(readFileSync(resolve(root, '..', 'docs/architecture/API_SPEC.json'), 'utf8')) as {
  paths: Record<string, Record<string, { operationId?: string }>>;
};

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const path = resolve(dir, entry);
    return statSync(path).isDirectory() ? walk(path) : [path];
  });
}

const sourceFiles = walk(resolve(root, 'src')).filter((file) => /\.(ts|tsx|css)$/.test(file));
const clientSource = readFileSync(resolve(root, 'src/api/client.ts'), 'utf8');
const appSource = readFileSync(resolve(root, 'src/App.tsx'), 'utf8');

/** `/projects/{project_id}` and `api.projects.list('…')` both normalize to `/projects/{}`. */
function normalizePath(path: string): string {
  return path.replace(/^\/api\/v1/, '').replace(/\{[a-z_]+\}/g, '{}');
}

const normalizedClient = clientSource.replace(/\$\{[A-Za-z]+\}/g, '{}');

describe('offline bundle guards', () => {
  it('never references an external origin in application source', () => {
    const allowedNamespaces = /https?:\/\/(schemas\.openxmlformats\.org|www\.w3\.org|purl\.org)/g;
    const offenders = sourceFiles.filter((file) => {
      const text = readFileSync(file, 'utf8').replace(allowedNamespaces, '');
      return /https?:\/\//.test(text);
    });
    expect(offenders).toEqual([]);
  });

  it('does not ship a fixture or mock branch in the client', () => {
    expect(clientSource).not.toContain('VITE_USE_FIXTURES');
    expect(clientSource).not.toContain('fixture');
    expect(sourceFiles.some((file) => file.endsWith('fixtures.ts'))).toBe(false);
  });

  it('keeps the closed-network CSP in index.html', () => {
    const html = readFileSync(resolve(root, 'index.html'), 'utf8');
    expect(html).toContain("default-src 'self'");
    expect(html).toContain('connect-src');
    expect(html).not.toMatch(/<script[^>]+src="[^"]*http/);
  });

  it('loads only system fonts', () => {
    const css = readFileSync(resolve(root, 'src/styles/tokens.css'), 'utf8');
    expect(css).not.toContain('@import');
    expect(css).not.toContain('url(http');
  });
});

describe('typed client coverage of the frozen contract', () => {
  it('implements a call path for every OpenAPI path', () => {
    const paths = Object.keys(spec.paths);
    expect(paths).toHaveLength(45);
    const missing = paths.filter((path) => !normalizedClient.includes(normalizePath(path)));
    expect(missing).toEqual([]);
  });

  it('has all 57 operations in the frozen spec', () => {
    const operations = Object.values(spec.paths).flatMap((methods) =>
      Object.entries(methods)
        .filter(([method]) => ['get', 'post', 'patch', 'put', 'delete'].includes(method))
        .map(([, operation]) => operation.operationId),
    );
    expect(operations).toHaveLength(57);
    expect(operations.every((id) => typeof id === 'string' && id.length > 0)).toBe(true);
  });
});

describe('workspace composition', () => {
  it('mounts all seven workspace sections', () => {
    for (const section of [
      'overview',
      'factors',
      'worksheet',
      'model',
      'adaptive',
      'impact',
      'history',
    ]) {
      expect(appSource).toContain(`section === '${section}'`);
    }
  });

  it('wraps the app in toast, confirm, project and ui providers', () => {
    for (const provider of ['UiProvider', 'ToastProvider', 'ConfirmProvider', 'ProjectProvider']) {
      expect(appSource).toContain(provider);
    }
  });
});
