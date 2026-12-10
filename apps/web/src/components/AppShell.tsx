"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { getToken, setToken } from "@/lib/auth";
import type { Health, Release } from "@/lib/types";

type Ctx = {
  health: Health | null;
  releases: Release[];
  release: Release | null;
  setReleaseId: (id: string) => void;
  error: string | null;
};
const AppCtx = createContext<Ctx>({ health: null, releases: [], release: null, setReleaseId: () => {}, error: null });
export const useApp = () => useContext(AppCtx);

const NAV = [
  ["/analyst/", "Analyst"],
  ["/compare/", "Compare A/B/C/D"],
  ["/performance/", "Performance lab"],
  ["/datasets/", "Datasets"],
  ["/evaluation/", "Evaluation"],
] as const;

export function CoverageBadge({ release }: { release: Release | null }) {
  if (!release) return <span className="badge badge-warn" data-testid="coverage-badge">No frozen release available</span>;
  return (
    <span className={`badge ${release.synthetic ? "badge-warn" : "badge-info"}`} data-testid="coverage-badge" title={release.label}>
      Release {release.release_id} · months {release.months.join(", ")} · frozen {release.frozen_at?.slice(0, 10) ?? "?"}
      {release.synthetic ? " · SYNTHETIC" : ""}
    </span>
  );
}

export default function AppShell({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const router = useRouter();
  const [health, setHealth] = useState<Health | null>(null);
  const [releases, setReleases] = useState<Release[]>([]);
  const [releaseId, setReleaseId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [navOpen, setNavOpen] = useState(false);
  const isLogin = path?.startsWith("/login");

  useEffect(() => {
    api.health().then(setHealth).catch((e) => setError(`Health check failed: ${e.message}`));
    if (isLogin) return;
    if (!getToken()) {
      router.replace(`/login/?next=${encodeURIComponent(path || "/analyst/")}`);
      return;
    }
    api
      .releases()
      .then((r) => {
        setReleases(r);
        const stored = window.localStorage.getItem("onecity.release");
        setReleaseId(r.find((x) => x.release_id === stored)?.release_id ?? r[r.length - 1]?.release_id ?? null);
      })
      .catch((e) => {
        if (e.status === 401) router.replace("/login/");
        else setError(`Could not load releases: ${e.message}`);
      });
  }, [isLogin, path, router]);

  const release = useMemo(() => releases.find((r) => r.release_id === releaseId) ?? null, [releases, releaseId]);
  const ctx: Ctx = {
    health,
    releases,
    release,
    error,
    setReleaseId: (id) => {
      window.localStorage.setItem("onecity.release", id);
      setReleaseId(id);
    },
  };

  return (
    <AppCtx.Provider value={ctx}>
      <a href="#main" className="skip-link">Skip to content</a>
      {health?.fixture_mode && (
        <div className="fixture-banner" role="alert" data-testid="fixture-banner">
          DEVELOPMENT FIXTURE MODE — MOCK adapters and synthetic MOCK FIXTURE data. Not live AWS, not government data, not a benchmark.
        </div>
      )}
      <header className="topbar">
        <button className="nav-toggle" aria-expanded={navOpen} aria-controls="leftnav" onClick={() => setNavOpen(!navOpen)} data-testid="nav-toggle">
          Menu
        </button>
        <div className="brand">
          <strong>OneCity SG</strong> <span className="muted">/ Independent technology showcase</span>
        </div>
        <CoverageBadge release={release} />
        {!isLogin && (
          <button className="link-button" data-testid="sign-out" onClick={() => { setToken(null); router.replace("/login/"); }}>
            Sign out
          </button>
        )}
      </header>
      <div className="layout">
        {!isLogin && (
          <nav id="leftnav" className={`leftnav ${navOpen ? "open" : ""}`} aria-label="Primary">
            <ul>
              {NAV.map(([href, label]) => (
                <li key={href}>
                  <Link href={href} aria-current={path?.startsWith(href.slice(0, -1)) ? "page" : undefined} data-testid={`nav-${label.split(" ")[0].toLowerCase()}`}>
                    {label}
                  </Link>
                </li>
              ))}
            </ul>
            <p className="nav-note">Not an official government service. No agency endorsement or AWS certification implied.</p>
          </nav>
        )}
        <main id="main" className="content">
          {error && <div className="alert alert-bad" role="alert">{error}</div>}
          {children}
        </main>
      </div>
    </AppCtx.Provider>
  );
}
