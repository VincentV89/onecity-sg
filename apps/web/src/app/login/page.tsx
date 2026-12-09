"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { useApp } from "@/components/AppShell";
import { cognitoLogin, runtimeConfig, setToken } from "@/lib/auth";

function LoginForm() {
  const { health } = useApp();
  const router = useRouter();
  const next = useSearchParams().get("next") || "/analyst/";
  const [user, setUser] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const dev = health?.auth_mode === "dev";

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const token = dev ? `dev:${user.trim().toLowerCase() || "analyst"}` : await cognitoLogin(await runtimeConfig(), user, password);
      setToken(token);
      router.replace(next.startsWith("/") ? next : "/analyst/");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="panel narrow" onSubmit={submit} aria-labelledby="login-title" data-testid="login-form">
      <h1 id="login-title">Sign in</h1>
      <p className="muted">Access is limited to administrator-created accounts. Self sign-up is disabled.</p>
      {dev && <p className="alert alert-warn">Development auth: any user name, no password (MOCK API only).</p>}
      <label htmlFor="login-user">User name</label>
      <input id="login-user" value={user} onChange={(e) => setUser(e.target.value)} autoComplete="username" data-testid="login-user" required={!dev} />
      {!dev && (
        <>
          <label htmlFor="login-password">Password</label>
          <input id="login-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" data-testid="login-password" required />
        </>
      )}
      {error && <p className="alert alert-bad" role="alert">{error}</p>}
      <button type="submit" disabled={busy} data-testid="login-submit">{busy ? "Signing in…" : "Sign in"}</button>
    </form>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={null}>
      <LoginForm />
    </Suspense>
  );
}
