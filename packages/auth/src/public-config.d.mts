export function publicAuthConfig(url: string | undefined, key: string | undefined): boolean;
export function authConfigurationStatus(env: Record<string, string | undefined>): { configured: boolean; required: boolean; invalid: boolean };
