export type NavigationTab =
  | "overview"
  | "repositories"
  | "intelligence"
  | "analysis"
  | "remediation"
  | "cicd-audit"
  | "code-search"
  | "ai-assistant"
  | "settings";

export interface NavigationItem {
  id: NavigationTab;
  label: string;
  badge?: string;
  isComingSoon?: boolean;
}
