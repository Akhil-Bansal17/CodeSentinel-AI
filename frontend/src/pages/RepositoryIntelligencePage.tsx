import React, { useContext, useEffect, useState } from "react";
import { Cpu, FolderGit2, Layers } from "lucide-react";
import { Repository } from "../types/api";
import { NavigationTab } from "../types/navigation";
import { repositoryService } from "../services/repositoryService";
import { RepositoryContext } from "../context/RepositoryContext";
import { LoadingSpinner } from "../components/common/LoadingSpinner";
import { ErrorState } from "../components/common/ErrorState";
import { EmptyState } from "../components/common/EmptyState";
import { RepositoryIntelligenceView } from "../components/intelligence/RepositoryIntelligenceView";
import { RepositoryDetailTab } from "../components/repository/RepositoryDetailView";

export interface RepositoryIntelligencePageProps {
  initialRepoId?: string | null;
  onAnalyzeClick?: () => void;
  onNavigateDestination?: (dest: {
    tab?: NavigationTab;
    detailSubTab?: RepositoryDetailTab;
    repositoryId?: string;
  }) => void;
}

export const RepositoryIntelligencePage: React.FC<RepositoryIntelligencePageProps> = ({
  initialRepoId,
  onAnalyzeClick,
  onNavigateDestination,
}) => {
  const repoContext = useContext(RepositoryContext);
  const [repositories, setRepositories] = useState<Repository[]>(
    () => repoContext?.repositories || []
  );
  const [selectedRepoId, setSelectedRepoId] = useState<string>(
    initialRepoId || repoContext?.selectedRepoId || ""
  );
  const [loading, setLoading] = useState<boolean>(
    !(repoContext?.repositories && repoContext.repositories.length > 0)
  );
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (repoContext?.selectedRepoId && repoContext.selectedRepoId !== selectedRepoId) {
      setSelectedRepoId(repoContext.selectedRepoId);
    }
  }, [repoContext?.selectedRepoId, selectedRepoId]);

  useEffect(() => {
    if (repoContext?.repositories && repoContext.repositories.length > 0) {
      setRepositories(repoContext.repositories);
      setLoading(false);
      if (!selectedRepoId) {
        setSelectedRepoId(initialRepoId || repoContext.repositories[0].id);
      }
      return;
    }

    let active = true;
    setLoading(true);
    repositoryService
      .listRepositories(1, 50)
      .then((res) => {
        if (!active) return;
        const items = res.items || [];
        setRepositories(items);
        if (items.length > 0 && !selectedRepoId) {
          setSelectedRepoId(
            initialRepoId && items.some((r) => r.id === initialRepoId)
              ? initialRepoId
              : items[0].id
          );
        }
      })
      .catch((err: unknown) => {
        if (!active) return;
        setError(err instanceof Error ? err.message : "Failed to load repositories.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [repoContext?.repositories, initialRepoId, selectedRepoId]);

  if (loading) {
    return (
      <div className="py-20 flex justify-center">
        <LoadingSpinner message="Loading repository intelligence console..." />
      </div>
    );
  }

  if (error) {
    return <ErrorState title="Repository Context Unavailable" message={error} />;
  }

  if (repositories.length === 0) {
    return (
      <EmptyState
        icon={<Layers className="w-6 h-6 text-accent" />}
        title="No Repositories Connected"
        description="Connect a GitHub repository or local codebase first to orchestrate end-to-end repository intelligence assessments."
        actionLabel={onAnalyzeClick ? "Connect Repository" : undefined}
        onAction={onAnalyzeClick}
      />
    );
  }

  const activeRepo = repositories.find((r) => r.id === selectedRepoId) || repositories[0];

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-border-default">
        <div>
          <h1 className="text-lg font-semibold text-text-primary flex items-center gap-2">
            <Cpu className="w-5 h-5 text-accent" />
            Repository Intelligence Orchestration
          </h1>
          <p className="text-xs text-text-muted mt-0.5">
            Coordinate end-to-end analysis pipelines, track stage dependencies, recover partial failures, and inspect cross-engine evidence.
          </p>
        </div>

        <div className="flex items-center gap-2 bg-surface-card border border-border-default rounded-md px-2.5 py-1.5 shrink-0">
          <FolderGit2 className="w-3.5 h-3.5 text-accent" aria-hidden="true" />
          <select
            value={activeRepo.id}
            aria-label="Select repository for intelligence assessment"
            onChange={(e) => {
              const id = e.target.value;
              setSelectedRepoId(id);
              repoContext?.setSelectedRepoId(id);
            }}
            className="bg-transparent text-xs font-mono text-text-primary focus:outline-hidden cursor-pointer"
          >
            {repositories.map((repo) => (
              <option key={repo.id} value={repo.id}>
                {repo.name} ({repo.source_type})
              </option>
            ))}
          </select>
        </div>
      </div>

      <RepositoryIntelligenceView
        repository={activeRepo}
        onNavigateDestination={onNavigateDestination}
      />
    </div>
  );
};
