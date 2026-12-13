import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { api, errorMessage } from '../api/client';
import type { ProjectDetail, ProjectSummary, ServiceMeta } from '../api/types';
import { settings } from '../lib/settings';

interface ProjectContextValue {
  meta: ServiceMeta | null;
  metaError: string | null;
  projects: ProjectSummary[];
  project: ProjectSummary | null;
  detail: ProjectDetail | null;
  loading: boolean;
  detailLoading: boolean;
  error: string | null;
  selectProject: (projectId: string) => void;
  reloadProjects: () => Promise<void>;
  reloadDetail: () => Promise<void>;
  createProject: (name: string, description: string) => Promise<ProjectSummary>;
}

const ProjectContext = createContext<ProjectContextValue | null>(null);

export function ProjectProvider({ children }: { children: ReactNode }) {
  const [meta, setMeta] = useState<ServiceMeta | null>(null);
  const [metaError, setMetaError] = useState<string | null>(null);
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [projectId, setProjectId] = useState<string | null>(() => settings.lastProject());
  const [detail, setDetail] = useState<ProjectDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reloadProjects = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const page = await api.projects.list({ limit: 200, include_archived: true });
      setProjects(page.items);
      setProjectId((current) => {
        if (current && page.items.some((item) => item.project_id === current)) return current;
        const preferred = page.items.find((item) => !item.is_archived) ?? page.items[0];
        return preferred ? preferred.project_id : null;
      });
    } catch (cause) {
      setError(errorMessage(cause));
    } finally {
      setLoading(false);
    }
  }, []);

  const reloadDetail = useCallback(async () => {
    if (!projectId) {
      setDetail(null);
      return;
    }
    setDetailLoading(true);
    try {
      const next = await api.projects.detail(projectId);
      setDetail(next);
    } catch (cause) {
      setDetail(null);
      setError(errorMessage(cause));
    } finally {
      setDetailLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    let cancelled = false;
    api
      .meta()
      .then((value) => {
        if (!cancelled) setMeta(value);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setMetaError(errorMessage(cause));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    void reloadProjects();
  }, [reloadProjects]);

  useEffect(() => {
    if (projectId) {
      settings.rememberProject(projectId);
    }
    void reloadDetail();
  }, [projectId, reloadDetail]);

  const createProject = useCallback(
    async (name: string, description: string) => {
      const created = await api.projects.create({ name, description });
      const page = await api.projects.list({ limit: 200, include_archived: true });
      setProjects(page.items);
      setProjectId(created.project_id);
      return {
        project_id: created.project_id,
        name: created.name,
        description: created.description,
        is_archived: created.is_archived,
        factor_count: 0,
        response_count: 0,
        combination_count: 0,
        included_combination_count: 0,
        actual_measurement_count: 0,
        active_model_version_id: null,
        updated_at: created.updated_at,
      };
    },
    [],
  );

  const project = useMemo(
    () => projects.find((item) => item.project_id === projectId) ?? null,
    [projects, projectId],
  );

  const value: ProjectContextValue = {
    meta,
    metaError,
    projects,
    project,
    detail,
    loading,
    detailLoading,
    error,
    selectProject: setProjectId,
    reloadProjects,
    reloadDetail,
    createProject,
  };

  return <ProjectContext.Provider value={value}>{children}</ProjectContext.Provider>;
}

export function useProject(): ProjectContextValue {
  const value = useContext(ProjectContext);
  if (!value) {
    throw new Error('useProject must be used inside ProjectProvider');
  }
  return value;
}

/** Lightweight async data hook with an explicit reload and dependency list. */
export function useData<T>(
  loader: () => Promise<T>,
  deps: unknown[],
): { data: T | null; error: string | null; loading: boolean; reload: () => void } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [token, setToken] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    loader()
      .then((value) => {
        if (!cancelled) setData(value);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(errorMessage(cause));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, token]);

  const reload = useCallback(() => setToken((current) => current + 1), []);
  return { data, error, loading, reload };
}
