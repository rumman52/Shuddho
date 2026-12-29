export type StandaloneAppRoute = "coworker" | "writing" | "home" | "policy" | "default" | "not-found";
export type WorkspaceAppRoute = "coworker" | "writing" | "home" | "policy" | "not-found";
export function getStandaloneAppRoute(pathname: string): StandaloneAppRoute;
export function getWorkspaceAppRoute(pathname: string, coworkerEnabled?: boolean): WorkspaceAppRoute;
