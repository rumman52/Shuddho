export type StandaloneAppRoute = "coworker" | "writing" | "home" | "policy" | "default";
export type WorkspaceAppRoute = "coworker" | "writing" | "home" | "policy";
export function getStandaloneAppRoute(pathname: string): StandaloneAppRoute;
export function getWorkspaceAppRoute(pathname: string, coworkerEnabled?: boolean): WorkspaceAppRoute;
