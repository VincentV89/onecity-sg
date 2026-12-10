// Cognito USER_PASSWORD_AUTH via the public InitiateAuth endpoint (no client secret, no AWS credentials in the
// browser). Dev builds against a MOCK API accept "dev:<user>" tokens, which the API rejects outside dev/test.
const TOKEN_KEY = "onecity.token";

export type RuntimeConfig = { cognitoRegion?: string; cognitoClientId?: string; apiBase: string };

export async function runtimeConfig(): Promise<RuntimeConfig> {
  try {
    const r = await fetch("/config.json", { cache: "no-store" });
    if (r.ok) return { apiBase: "/api/v1", ...(await r.json()) };
  } catch {
    /* local dev: no config.json */
  }
  return { apiBase: "/api/v1" };
}

export function getToken(): string | null {
  return typeof window === "undefined" ? null : window.sessionStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) window.sessionStorage.setItem(TOKEN_KEY, token);
  else window.sessionStorage.removeItem(TOKEN_KEY);
}

export async function cognitoLogin(cfg: RuntimeConfig, username: string, password: string): Promise<string> {
  if (!cfg.cognitoRegion || !cfg.cognitoClientId) throw new Error("Cognito is not configured for this deployment");
  const r = await fetch(`https://cognito-idp.${cfg.cognitoRegion}.amazonaws.com/`, {
    method: "POST",
    headers: { "Content-Type": "application/x-amz-json-1.1", "X-Amz-Target": "AWSCognitoIdentityProviderService.InitiateAuth" },
    body: JSON.stringify({ AuthFlow: "USER_PASSWORD_AUTH", ClientId: cfg.cognitoClientId, AuthParameters: { USERNAME: username, PASSWORD: password } }),
  });
  const body = await r.json();
  if (!r.ok) throw new Error(body.message || body.__type || "Sign-in failed");
  if (body.ChallengeName) throw new Error(`Sign-in requires ${body.ChallengeName}; ask the administrator to finish account setup`);
  return body.AuthenticationResult.IdToken as string;
}
