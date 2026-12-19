import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  JobContext,
  JobContextType,
  JobNavigateHandler,
} from "../hooks/useJobContext";
import { jobService } from "../services/jobService";
import {
  isActiveJobStatus,
  isTerminalJobStatus,
  JobRecord,
  JobStatusSnapshot,
  JobSubmissionResponse,
  resolveJobResultTarget,
} from "../types/job";

const TRACKED_JOB_IDS_KEY = "codesentinel_tracked_job_ids";
const MAX_TRACKED_JOB_IDS = 25;

function readTrackedJobIds(): string[] {
  try {
    const raw = sessionStorage.getItem(TRACKED_JOB_IDS_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((item): item is string => typeof item === "string" && item.trim().length > 0)
      .slice(0, MAX_TRACKED_JOB_IDS);
  } catch {
    return [];
  }
}

function writeTrackedJobIds(ids: string[]): void {
  try {
    const unique = Array.from(new Set(ids)).slice(0, MAX_TRACKED_JOB_IDS);
    sessionStorage.setItem(TRACKED_JOB_IDS_KEY, JSON.stringify(unique));
  } catch {
    // Ignore browser storage quota/availability restrictions
  }
}

function sortJobsNewestFirst(items: JobRecord[]): JobRecord[] {
  return [...items].sort((a, b) => {
    const tA = new Date(a.created_at).getTime();
    const tB = new Date(b.created_at).getTime();
    if (tB !== tA) return tB - tA;
    return b.id.localeCompare(a.id);
  });
}

function submissionToRecord(
  submission: JobSubmissionResponse,
  payload?: Record<string, unknown>
): JobRecord {
  return {
    id: submission.job_id,
    job_type: submission.job_type,
    status: submission.status,
    repository_id: submission.repository_id,
    payload_json: payload || {},
    result_json: null,
    progress_percent: submission.progress_percent ?? 0,
    current_stage: submission.current_stage ?? "queued",
    started_at: null,
    completed_at: null,
    heartbeat_at: null,
    worker_id: null,
    error_summary: null,
    error_code: null,
    retry_count: 0,
    max_retries: 0,
    is_idempotent: submission.job_type !== "remediation.propose",
    cancel_requested: false,
    idempotency_key: submission.idempotency_key,
    created_at: submission.created_at,
    updated_at: submission.created_at,
  };
}

function mergeStatusSnapshot(prev: JobRecord, snap: JobStatusSnapshot): JobRecord {
  return {
    ...prev,
    status: snap.status,
    repository_id: snap.repository_id ?? prev.repository_id,
    progress_percent: snap.progress_percent,
    current_stage: snap.current_stage,
    cancel_requested: snap.cancel_requested,
    retry_count: snap.retry_count,
    max_retries: snap.max_retries,
    error_summary: snap.error_summary,
    error_code: snap.error_code,
    started_at: snap.started_at,
    completed_at: snap.completed_at,
    updated_at: snap.updated_at,
  };
}

export interface JobProviderProps {
  children: React.ReactNode;
  pollIntervalMs?: number;
  onNavigateToResult?: JobNavigateHandler;
  onRepositoryCreated?: (repositoryId: string) => void;
}

export const JobProvider: React.FC<JobProviderProps> = ({
  children,
  pollIntervalMs = 2000,
  onNavigateToResult,
  onRepositoryCreated,
}) => {
  const [jobsMap, setJobsMap] = useState<Record<string, JobRecord>>({});
  const [isLoadingHistory, setIsLoadingHistory] = useState<boolean>(false);
  const [pollWarning, setPollWarning] = useState<string | null>(null);
  const [cancellingIds, setCancellingIds] = useState<Record<string, boolean>>({});
  const [isDrawerOpen, setDrawerOpen] = useState<boolean>(false);
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [lastCompletionVersionByType, setLastCompletionVersionByType] = useState<
    Record<string, number>
  >({});
  const [jobUpdateVersion, setJobUpdateVersion] = useState<number>(0);

  const mountedRef = useRef<boolean>(true);
  const inFlightStatusPollRef = useRef<Set<string>>(new Set());
  const jobsMapRef = useRef<Record<string, JobRecord>>({});

  useEffect(() => {
    jobsMapRef.current = jobsMap;
  }, [jobsMap]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const recordCompletionSignal = useCallback(
    (job: JobRecord) => {
      if (job.status !== "succeeded") return;
      setLastCompletionVersionByType((prev) => ({
        ...prev,
        [job.job_type]: (prev[job.job_type] || 0) + 1,
      }));
      if (job.job_type === "repository.ingest") {
        const repoId =
          (typeof job.result_json?.repository_id === "string"
            ? job.result_json.repository_id
            : null) || job.repository_id;
        if (repoId && onRepositoryCreated) {
          onRepositoryCreated(repoId);
        }
      }
    },
    [onRepositoryCreated]
  );

  const upsertJobs = useCallback((records: JobRecord[]) => {
    if (!mountedRef.current || records.length === 0) return;
    setJobsMap((prev) => {
      const next = { ...prev };
      for (const rec of records) {
        next[rec.id] = rec;
      }
      return next;
    });
    const tracked = readTrackedJobIds();
    writeTrackedJobIds([...records.map((r) => r.id), ...tracked]);
  }, []);

  const refreshJobs = useCallback(async () => {
    setIsLoadingHistory(true);
    try {
      const [recentResp] = await Promise.all([jobService.listJobs({ page: 1, pageSize: 25 })]);
      if (!mountedRef.current) return;

      const listItems = Array.isArray(recentResp?.items) ? recentResp.items : [];
      const seenIds = new Set(listItems.map((j) => j.id));
      const trackedIds = readTrackedJobIds().filter((id) => !seenIds.has(id));

      // Hydrate any locally tracked active/recent jobs missing from first page
      const extraRecords: JobRecord[] = [];
      for (const missingId of trackedIds.slice(0, 10)) {
        try {
          const item = await jobService.getJob(missingId);
          extraRecords.push(item);
        } catch {
          // Ignore deleted or unavailable historical IDs
        }
      }
      if (!mountedRef.current) return;
      upsertJobs([...listItems, ...extraRecords]);
      setPollWarning(null);
    } catch (err: unknown) {
      if (!mountedRef.current) return;
      setPollWarning(
        err instanceof Error ? err.message : "Unable to refresh job history cleanly."
      );
    } finally {
      if (mountedRef.current) {
        setIsLoadingHistory(false);
      }
    }
  }, [upsertJobs]);

  // Hydrate persisted jobs once on mount (survives navigation and reloads)
  useEffect(() => {
    refreshJobs();
  }, [refreshJobs]);

  const refreshJobDetail = useCallback(
    async (jobId: string): Promise<JobRecord | null> => {
      try {
        const full = await jobService.getJob(jobId);
        if (!mountedRef.current) return null;
        const prev = jobsMapRef.current[jobId];
        upsertJobs([full]);
        if (prev && isActiveJobStatus(prev.status) && full.status === "succeeded") {
          recordCompletionSignal(full);
        }
        return full;
      } catch {
        return null;
      }
    },
    [upsertJobs, recordCompletionSignal]
  );

  const trackSubmission = useCallback(
    (
      submission: JobSubmissionResponse,
      payload?: Record<string, unknown>
    ): JobRecord => {
      const rec = submissionToRecord(submission, payload);
      upsertJobs([rec]);
      setPollWarning(null);
      setJobUpdateVersion((v) => v + 1);
      return rec;
    },
    [upsertJobs]
  );

  const registerJobIds = useCallback(
    async (jobIds: string[]): Promise<void> => {
      const missing = Array.from(new Set(jobIds)).filter(
        (id) => typeof id === "string" && id.trim().length > 0 && !jobsMapRef.current[id]
      );
      if (missing.length === 0) return;

      const settled = await Promise.all(
        missing.map(async (id) => {
          try {
            return await jobService.getJob(id);
          } catch {
            return null;
          }
        })
      );
      if (!mountedRef.current) return;
      const valid = settled.filter((j): j is JobRecord => j !== null);
      if (valid.length > 0) {
        upsertJobs(valid);
      }
    },
    [upsertJobs]
  );

  const pollActiveJobs = useCallback(async () => {
    const activeList = Object.values(jobsMapRef.current).filter((j) =>
      isActiveJobStatus(j.status)
    );
    if (activeList.length === 0) return;

    await Promise.all(
      activeList.map(async (activeJob) => {
        if (inFlightStatusPollRef.current.has(activeJob.id)) {
          return;
        }
        inFlightStatusPollRef.current.add(activeJob.id);
        try {
          const snap = await jobService.getJobStatus(activeJob.id);
          if (!mountedRef.current) return;

          setPollWarning(null);
          if (isTerminalJobStatus(snap.status)) {
            try {
              const full = await jobService.getJob(activeJob.id);
              if (!mountedRef.current) return;
              upsertJobs([full]);
              recordCompletionSignal(full);
            } catch {
              // Fall back to terminal status snapshot if detail fetch temporarily fails
              setJobsMap((prev) => ({
                ...prev,
                [activeJob.id]: mergeStatusSnapshot(prev[activeJob.id] || activeJob, snap),
              }));
            }
          } else {
            setJobsMap((prev) => ({
              ...prev,
              [activeJob.id]: mergeStatusSnapshot(prev[activeJob.id] || activeJob, snap),
            }));
          }
          setJobUpdateVersion((v) => v + 1);
        } catch (err: unknown) {
          if (!mountedRef.current) return;
          setPollWarning(
            err instanceof Error
              ? `Transient status polling error: ${err.message}`
              : "Transient status polling error."
          );
        } finally {
          inFlightStatusPollRef.current.delete(activeJob.id);
        }
      })
    );
  }, [upsertJobs, recordCompletionSignal]);

  const jobs = useMemo(
    () => sortJobsNewestFirst(Object.values(jobsMap)),
    [jobsMap]
  );

  const activeJobs = useMemo(
    () => jobs.filter((j) => isActiveJobStatus(j.status)),
    [jobs]
  );

  const recentCompletedJobs = useMemo(
    () => jobs.filter((j) => isTerminalJobStatus(j.status)),
    [jobs]
  );

  // Schedule lightweight status polling only while active jobs exist
  useEffect(() => {
    if (activeJobs.length === 0 || pollIntervalMs <= 0) {
      return;
    }

    const interval = setInterval(() => {
      pollActiveJobs();
    }, pollIntervalMs);

    return () => {
      clearInterval(interval);
    };
  }, [activeJobs.length, pollIntervalMs, pollActiveJobs]);

  const requestCancellation = useCallback(
    async (jobId: string, reason?: string): Promise<JobRecord | null> => {
      if (cancellingIds[jobId]) {
        return null;
      }
      setCancellingIds((prev) => ({ ...prev, [jobId]: true }));
      try {
        const updated = await jobService.cancelJob(jobId, reason);
        if (!mountedRef.current) return null;
        upsertJobs([updated]);
        return updated;
      } finally {
        if (mountedRef.current) {
          setCancellingIds((prev) => {
            const next = { ...prev };
            delete next[jobId];
            return next;
          });
        }
      }
    },
    [cancellingIds, upsertJobs]
  );

  const retrySafeJob = useCallback(
    async (job: JobRecord): Promise<JobRecord | null> => {
      if (!job.is_idempotent || job.status !== "failed") {
        return null;
      }
      const created = await jobService.createJob({
        job_type: job.job_type,
        repository_id: job.repository_id,
        payload: job.payload_json || {},
        max_retries: job.max_retries,
        is_idempotent: true,
      });
      if (!mountedRef.current) return null;
      upsertJobs([created]);
      return created;
    },
    [upsertJobs]
  );

  const getLatestJobFor = useCallback(
    (jobType: string, repositoryId?: string | null): JobRecord | null => {
      for (const job of jobs) {
        if (job.job_type !== jobType) continue;
        if (repositoryId) {
          const resultRepoId =
            typeof job.result_json?.repository_id === "string"
              ? job.result_json.repository_id
              : null;
          if (job.repository_id !== repositoryId && resultRepoId !== repositoryId) {
            continue;
          }
        }
        return job;
      }
      return null;
    },
    [jobs]
  );

  const navigateToJobResult = useCallback(
    (job: JobRecord) => {
      const target = resolveJobResultTarget(job);
      if (!target || !onNavigateToResult) return;
      onNavigateToResult(target, job);
      setDrawerOpen(false);
    },
    [onNavigateToResult]
  );

  const value = useMemo<JobContextType>(
    () => ({
      jobs,
      activeJobs,
      recentCompletedJobs,
      activeCount: activeJobs.length,
      isLoadingHistory,
      pollWarning,
      cancellingIds,
      isDrawerOpen,
      selectedJobId,
      lastCompletionVersionByType,
      jobUpdateVersion,
      setDrawerOpen,
      setSelectedJobId,
      trackSubmission,
      registerJobIds,
      refreshJobs,
      refreshJobDetail,
      requestCancellation,
      retrySafeJob,
      getLatestJobFor,
      navigateToJobResult,
    }),
    [
      jobs,
      activeJobs,
      recentCompletedJobs,
      isLoadingHistory,
      pollWarning,
      cancellingIds,
      isDrawerOpen,
      selectedJobId,
      lastCompletionVersionByType,
      jobUpdateVersion,
      trackSubmission,
      registerJobIds,
      refreshJobs,
      refreshJobDetail,
      requestCancellation,
      retrySafeJob,
      getLatestJobFor,
      navigateToJobResult,
    ]
  );

  return <JobContext.Provider value={value}>{children}</JobContext.Provider>;
};
