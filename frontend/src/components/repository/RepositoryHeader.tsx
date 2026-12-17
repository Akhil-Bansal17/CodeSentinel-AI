import React, { useEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  RotateCw,
  Trash2,
  Folder,
  FolderGit2,
  Code2,
  Clock,
  ExternalLink,
  AlertTriangle,
  Copy,
  Check,
} from "lucide-react";
import { GithubIcon } from "../common/GithubIcon";
import { StatusBadge } from "../common/StatusBadge";
import { Button } from "../common/Button";
import { Repository } from "../../types/api";
import { repositoryService } from "../../services/repositoryService";
import { jobService } from "../../services/jobService";
import { useOptionalJobContext } from "../../hooks/useJobContext";
import { JobInlineTracker } from "../jobs/JobInlineTracker";

export interface RepositoryHeaderProps {
  repository: Repository;
  onBack: () => void;
  onRepositoryUpdated: (updated: Repository) => void;
  onRepositoryDeleted: (deletedId: string) => void;
}

export const RepositoryHeader: React.FC<RepositoryHeaderProps> = ({
  repository,
  onBack,
  onRepositoryUpdated,
  onRepositoryDeleted,
}) => {
  const jobContext = useOptionalJobContext();
  const [isReingesting, setIsReingesting] = useState(false);
  const [isQueueingReingest, setIsQueueingReingest] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [copiedUrl, setCopiedUrl] = useState(false);
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastHandledCompletionRef = useRef<number>(
    jobContext?.lastCompletionVersionByType["repository.ingest"] || 0
  );

  useEffect(() => {
    const version = jobContext?.lastCompletionVersionByType["repository.ingest"] || 0;
    if (version > lastHandledCompletionRef.current) {
      lastHandledCompletionRef.current = version;
      repositoryService
        .getRepository(repository.id)
        .then((updated) => onRepositoryUpdated(updated))
        .catch(() => {});
    }
  }, [
    jobContext?.lastCompletionVersionByType,
    repository.id,
    onRepositoryUpdated,
  ]);

  const activeReingestJob = jobContext?.getLatestJobFor("repository.ingest", repository.id) || null;

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) {
        clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const handleCopyUrl = async () => {
    if (!repository.source_url) return;
    let copied = false;
    try {
      if (navigator?.clipboard?.writeText) {
        await navigator.clipboard.writeText(repository.source_url);
        copied = true;
      } else {
        const textArea = document.createElement("textarea");
        textArea.value = repository.source_url;
        textArea.style.position = "fixed";
        textArea.style.opacity = "0";
        document.body.appendChild(textArea);
        textArea.select();
        copied = document.execCommand("copy");
        document.body.removeChild(textArea);
      }
    } catch {
      copied = false;
    }

    if (copied) {
      if (copyTimerRef.current) {
        clearTimeout(copyTimerRef.current);
      }
      setCopiedUrl(true);
      copyTimerRef.current = setTimeout(() => {
        setCopiedUrl(false);
      }, 2000);
    }
  };

  const handleReingest = async () => {
    if (repository.source_type === "local") {
      setActionError("To re-ingest a local repository, please connect it again with its directory path.");
      return;
    }
    setIsReingesting(true);
    setActionError(null);
    try {
      const updated = await repositoryService.reingestRepository(repository.id);
      onRepositoryUpdated(updated);
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : "Failed to re-ingest repository.");
    } finally {
      setIsReingesting(false);
    }
  };

  const handleQueueReingest = async () => {
    if (repository.source_type === "local") {
      setActionError("To re-ingest a local repository, please connect it again with its directory path.");
      return;
    }
    setIsQueueingReingest(true);
    setActionError(null);
    try {
      const submission = await jobService.submitRepositoryReingest(repository.id);
      jobContext?.trackSubmission(submission, { mode: "reingest" });
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : "Failed to queue repository re-ingestion.");
    } finally {
      setIsQueueingReingest(false);
    }
  };

  const handleDelete = async () => {
    if (!window.confirm(`Are you sure you want to remove '${repository.name}' from CodeSentinel AI?`)) {
      return;
    }
    setIsDeleting(true);
    setActionError(null);
    try {
      await repositoryService.deleteRepository(repository.id);
      onRepositoryDeleted(repository.id);
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : "Failed to delete repository.");
      setIsDeleting(false);
    }
  };

  return (
    <div className="flex flex-col gap-4 pb-5 border-b border-border-default">
      {/* Top Navigation & Context Actions */}
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={onBack}
          leftIcon={<ArrowLeft className="w-3.5 h-3.5 text-text-muted transition-transform group-hover:-translate-x-0.5" />}
          className="text-text-muted hover:text-text-primary px-2 -ml-2 group"
        >
          Back to Repositories
        </Button>

        <div className="flex items-center gap-2">
          {repository.source_type === "github" && (
            <>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={handleReingest}
                disabled={isReingesting || repository.status === "processing"}
                leftIcon={<RotateCw className={`w-3.5 h-3.5 ${isReingesting ? "animate-spin" : ""}`} />}
              >
                {isReingesting ? "Re-ingesting..." : "Re-ingest"}
              </Button>
              {jobContext && (
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={handleQueueReingest}
                  disabled={isQueueingReingest || isReingesting}
                  isLoading={isQueueingReingest}
                >
                  Queue Re-ingest
                </Button>
              )}
            </>
          )}

          <Button
            type="button"
            variant="danger"
            size="sm"
            onClick={handleDelete}
            disabled={isDeleting}
            leftIcon={<Trash2 className="w-3.5 h-3.5" />}
          >
            {isDeleting ? "Deleting..." : "Delete"}
          </Button>
        </div>
      </div>

      {actionError && (
        <div className="p-3 rounded-lg bg-danger-bg border border-danger-border text-xs text-danger-text flex items-center justify-between shadow-xs">
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0 text-status-danger-text" />
            <span>{actionError}</span>
          </div>
          <button
            type="button"
            onClick={() => setActionError(null)}
            className="text-xs text-danger-text hover:underline ml-2 font-medium cursor-pointer"
          >
            Dismiss
          </button>
        </div>
      )}

      {activeReingestJob && (
        <JobInlineTracker
          job={activeReingestJob}
          isCancelling={Boolean(jobContext?.cancellingIds[activeReingestJob.id])}
          onCancel={(id) => jobContext?.requestCancellation(id)}
          onRetry={(j) => jobContext?.retrySafeJob(j)}
          onOpenResult={(j) => jobContext?.navigateToJobResult(j)}
        />
      )}

      {/* Identity & Metadata Header */}
      <div className="flex items-start gap-3.5">
        <div className="flex items-center justify-center w-10 h-10 rounded-lg bg-accent-subtle border border-accent-border text-accent shrink-0 mt-0.5 shadow-xs">
          <FolderGit2 className="w-5 h-5" />
        </div>
        <div className="flex-1 min-w-0 space-y-1.5">
          <div className="flex items-center gap-2.5 flex-wrap">
            <h1 className="text-xl sm:text-2xl font-bold text-text-primary tracking-tight font-mono truncate">
              {repository.name}
            </h1>

            {repository.source_type === "github" ? (
              <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded text-[11px] font-medium bg-surface-elevated text-text-secondary border border-border-default">
                <GithubIcon className="w-3.5 h-3.5 text-text-secondary" />
                GitHub
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded text-[11px] font-medium bg-surface-elevated text-text-secondary border border-border-default">
                <Folder className="w-3.5 h-3.5 text-amber-400" />
                Local Directory
              </span>
            )}

            <StatusBadge
              label={repository.status}
              dot
              variant={
                repository.status === "completed"
                  ? "success"
                  : repository.status === "failed"
                  ? "danger"
                  : "warning"
              }
            />
          </div>

          <div className="flex items-center gap-x-5 gap-y-1.5 text-xs text-text-muted flex-wrap">
            {repository.source_url && (
              <div className="inline-flex items-center gap-1.5 min-w-0">
                <a
                  href={repository.source_url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-text-secondary hover:text-accent transition-colors font-mono hover:underline underline-offset-2 min-w-0"
                >
                  <ExternalLink className="w-3 h-3 text-text-muted shrink-0" />
                  <span className="truncate max-w-[260px] sm:max-w-md">{repository.source_url}</span>
                </a>
                <button
                  type="button"
                  onClick={handleCopyUrl}
                  aria-label={copiedUrl ? "Repository URL copied" : "Copy repository URL"}
                  title={copiedUrl ? "Copied!" : "Copy repository URL"}
                  className="inline-flex items-center gap-1 p-1 rounded border border-transparent text-text-muted hover:text-text-primary hover:bg-surface-hover hover:border-border-subtle focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-accent transition-colors cursor-pointer shrink-0"
                >
                  {copiedUrl ? (
                    <>
                      <Check className="w-3 h-3 text-status-success" aria-hidden="true" />
                      <span className="text-[11px] font-mono text-status-success">Copied</span>
                    </>
                  ) : (
                    <Copy className="w-3 h-3" aria-hidden="true" />
                  )}
                </button>
              </div>
            )}
            {repository.default_branch && (
              <span className="inline-flex items-center gap-1.5 font-mono">
                <Code2 className="w-3.5 h-3.5 text-text-muted shrink-0" />
                <span>Branch:</span>
                <span className="text-text-secondary font-medium">{repository.default_branch}</span>
              </span>
            )}
            {repository.last_ingested_at && (
              <span className="inline-flex items-center gap-1.5">
                <Clock className="w-3.5 h-3.5 text-text-muted shrink-0" />
                <span>Last ingested:</span>
                <span className="text-text-secondary font-mono">
                  {new Date(repository.last_ingested_at).toLocaleString()}
                </span>
              </span>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
