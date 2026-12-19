import { createContext, useContext } from "react";
import {
  JobRecord,
  JobResultNavigationTarget,
  JobSubmissionResponse,
} from "../types/job";

export interface JobContextType {
  jobs: JobRecord[];
  activeJobs: JobRecord[];
  recentCompletedJobs: JobRecord[];
  activeCount: number;
  isLoadingHistory: boolean;
  pollWarning: string | null;
  cancellingIds: Record<string, boolean>;
  isDrawerOpen: boolean;
  selectedJobId: string | null;
  lastCompletionVersionByType: Record<string, number>;
  jobUpdateVersion: number;
  setDrawerOpen: (open: boolean) => void;
  setSelectedJobId: (jobId: string | null) => void;
  trackSubmission: (
    submission: JobSubmissionResponse,
    payload?: Record<string, unknown>
  ) => JobRecord;
  registerJobIds: (jobIds: string[]) => Promise<void>;
  refreshJobs: () => Promise<void>;
  refreshJobDetail: (jobId: string) => Promise<JobRecord | null>;
  requestCancellation: (jobId: string, reason?: string) => Promise<JobRecord | null>;
  retrySafeJob: (job: JobRecord) => Promise<JobRecord | null>;
  getLatestJobFor: (jobType: string, repositoryId?: string | null) => JobRecord | null;
  navigateToJobResult: (job: JobRecord) => void;
}

export const JobContext = createContext<JobContextType | undefined>(undefined);

export function useOptionalJobContext(): JobContextType | null {
  return useContext(JobContext) ?? null;
}

export function useJobContext(): JobContextType {
  const ctx = useContext(JobContext);
  if (!ctx) {
    throw new Error("useJobContext must be used within a JobProvider");
  }
  return ctx;
}

export type JobNavigateHandler = (target: JobResultNavigationTarget, job: JobRecord) => void;
