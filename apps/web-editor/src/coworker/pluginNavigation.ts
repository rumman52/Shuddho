export type PluginConnectionFocus = {
  provider: "google" | "microsoft" | "linkedin";
  capability: "email" | "calendar" | "drive" | "social";
  request: number;
};

export const GITHUB_REPOSITORY_PANEL_ID = "github-repository";

const projectIdentifier = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;

function projectFromQuery(params: URLSearchParams): string {
  const values = params.getAll("project");
  return values.length === 1 && projectIdentifier.test(values[0]) ? values[0] : "";
}

export function githubSetupHref(search: string): string {
  const query = new URLSearchParams({ setup: "github" });
  const project = projectFromQuery(new URLSearchParams(search));
  if (project) query.set("project", project);
  return `/fly?${query.toString()}#${GITHUB_REPOSITORY_PANEL_ID}`;
}

export function readGitHubSetup(search: string): { requested: boolean; projectId: string } {
  const params = new URLSearchParams(search);
  const requested = params.getAll("setup").length === 1 && params.get("setup") === "github";
  return { requested, projectId: requested ? projectFromQuery(params) : "" };
}
