import React, { useCallback, useMemo, useState } from "react";
import { AppShell } from "./components/layout/AppShell";
import { OverviewPage } from "./pages/OverviewPage";
import { RepositoriesPage } from "./pages/RepositoriesPage";
import { RepositoryIntelligencePage } from "./pages/RepositoryIntelligencePage";
import { AnalysisPage } from "./pages/AnalysisPage";
import { RemediationPage } from "./pages/RemediationPage";
import { CiCdAuditPage } from "./pages/CiCdAuditPage";
import { CodeSearchPage } from "./pages/CodeSearchPage";
import { AIAssistantPage } from "./pages/AIAssistantPage";
import { SettingsPage } from "./pages/SettingsPage";
import { AddRepositoryModal } from "./components/repository/AddRepositoryModal";
import { RepositoryDetailTab } from "./components/repository/RepositoryDetailView";
import { GlobalJobsDrawer } from "./components/jobs/GlobalJobsDrawer";
import { useHealth } from "./hooks/useHealth";
import { NavigationTab } from "./types/navigation";
import { Repository } from "./types/api";
import { JobResultNavigationTarget } from "./types/job";
import { RepositoryProvider, useRepositoryContext } from "./context/RepositoryContext";
import { JobProvider } from "./context/JobContext";

const AppContent: React.FC = () => {
  const [currentTab, setCurrentTab] = useState<NavigationTab>("overview");
  const [isAddModalOpen, setIsAddModalOpen] = useState<boolean>(false);
  const [selectedProposalId, setSelectedProposalId] = useState<string | null>(null);
  const [detailSubTab, setDetailSubTab] = useState<RepositoryDetailTab>("overview");
  const healthState = useHealth(20000);

  const {
    repositories,
    selectedRepoId,
    setSelectedRepoId,
    refetchRepositories,
  } = useRepositoryContext();

  const repositoryNamesById = useMemo(() => {
    const map: Record<string, string> = {};
    for (const repo of repositories) {
      map[repo.id] = repo.name;
    }
    return map;
  }, [repositories]);

  const handleRepositoryCreated = (newRepo: Repository) => {
    setSelectedRepoId(newRepo.id);
    refetchRepositories();
    setCurrentTab("repositories");
  };

  const handleViewRepository = (repo: Repository) => {
    setSelectedRepoId(repo.id);
    setDetailSubTab("overview");
    setCurrentTab("repositories");
  };

  const handleAsyncRepositoryCreated = useCallback(
    (repoId: string) => {
      setSelectedRepoId(repoId);
      refetchRepositories();
    },
    [setSelectedRepoId, refetchRepositories]
  );

  const handleNavigateToJobResult = useCallback(
    (target: JobResultNavigationTarget) => {
      if (target.repositoryId) {
        setSelectedRepoId(target.repositoryId);
      }
      if (target.proposalId) {
        setSelectedProposalId(target.proposalId);
      }
      if (target.detailSubTab) {
        setDetailSubTab(target.detailSubTab);
      }
      setCurrentTab(target.tab);
    },
    [setSelectedRepoId]
  );

  const renderActivePage = () => {
    switch (currentTab) {
      case "overview":
        return (
          <OverviewPage
            healthState={healthState}
            onAnalyzeClick={() => setIsAddModalOpen(true)}
            onViewRepository={handleViewRepository}
          />
        );
      case "repositories":
        return (
          <RepositoriesPage
            onAnalyzeClick={() => setIsAddModalOpen(true)}
            selectedRepoId={selectedRepoId}
            initialDetailTab={detailSubTab}
            onClearSelectedRepo={() => setSelectedRepoId(null)}
          />
        );
      case "intelligence":
        return (
          <RepositoryIntelligencePage
            initialRepoId={selectedRepoId}
            onAnalyzeClick={() => setIsAddModalOpen(true)}
            onNavigateDestination={(dest) => {
              if (dest.repositoryId) {
                setSelectedRepoId(dest.repositoryId);
              }
              if (dest.detailSubTab) {
                setDetailSubTab(dest.detailSubTab);
              }
              if (dest.tab) {
                setCurrentTab(dest.tab);
              }
            }}
          />
        );
      case "analysis":
        return <AnalysisPage initialRepoId={selectedRepoId} />;
      case "remediation":
        return (
          <RemediationPage
            initialProposalId={selectedProposalId}
            onClearInitialProposal={() => setSelectedProposalId(null)}
          />
        );
      case "cicd-audit":
        return <CiCdAuditPage initialRepoId={selectedRepoId} />;
      case "code-search":
        return <CodeSearchPage initialRepoId={selectedRepoId} />;
      case "ai-assistant":
        return <AIAssistantPage initialRepoId={selectedRepoId} />;
      case "settings":
        return <SettingsPage healthState={healthState} />;
      default:
        return (
          <OverviewPage
            healthState={healthState}
            onAnalyzeClick={() => setIsAddModalOpen(true)}
            onViewRepository={handleViewRepository}
          />
        );
    }
  };

  return (
    <JobProvider
      onNavigateToResult={handleNavigateToJobResult}
      onRepositoryCreated={handleAsyncRepositoryCreated}
    >
      <AppShell
        currentTab={currentTab}
        onSelectTab={(tab) => {
          setCurrentTab(tab);
        }}
        onAnalyzeClick={() => setIsAddModalOpen(true)}
        healthState={healthState}
        onViewRepositoryDetail={() => {
          setDetailSubTab("overview");
          setCurrentTab("repositories");
        }}
      >
        {renderActivePage()}
      </AppShell>

      <AddRepositoryModal
        isOpen={isAddModalOpen}
        onClose={() => setIsAddModalOpen(false)}
        onSuccess={handleRepositoryCreated}
      />

      <GlobalJobsDrawer repositoryNamesById={repositoryNamesById} />
    </JobProvider>
  );
};

export const App: React.FC = () => {
  return (
    <RepositoryProvider>
      <AppContent />
    </RepositoryProvider>
  );
};

export default App;
