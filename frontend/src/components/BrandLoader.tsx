import { useEffect, useId, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useAuth } from "../contexts/AuthContext";
import { api } from "../lib/api";

export const SIGN_IN_LOADER_MS = 1200;
const MAX_VISIBLE_MS = 10_000;
const FADE_MS = 300;

const TILE_PATH =
  "M22 8 Q102 -8 182 8 Q195 11 197 24 Q211 102 197 180 Q195 193 182 196 Q102 212 22 196 Q9 193 7 180 Q-7 102 7 24 Q9 11 22 8 Z";

export function BrandLoader({ label = "Loading…", leaving = false }: { label?: string; leaving?: boolean }) {
  const clipId = useId();
  return (
    <div role="status" data-testid="brand-loader" data-leaving={leaving} className="brand-loader">
      <div aria-hidden="true" className="brand-loader-lockup">
        <div className="brand-loader-text">
          <span className="brand-loader-name">Virtual</span>
          <span className="brand-loader-name">Employee</span>
          <span className="brand-loader-tagline">Future of Work</span>
        </div>
        <svg viewBox="0 0 204 204" className="brand-loader-mark">
          <clipPath id={clipId}>
            <path d={TILE_PATH} />
          </clipPath>
          <path d={TILE_PATH} fill="#06d6b4" />
          <g clipPath={`url(#${clipId})`} fill="none" stroke="#fff" strokeWidth="15" strokeLinecap="round">
            <path className="brand-loader-check" pathLength={100} d="M31 74 L80 142 Q107 180 134 138 L206 26" />
            <circle className="brand-loader-dot" cx="104" cy="83" r="21" />
          </g>
        </svg>
        <span className="brand-loader-tm">TM</span>
      </div>
      <span className="sr-only">{label}</span>
    </div>
  );
}

/** Covers the app until the dashboard request settles or sign-in is needed, then fades out. */
export function DashboardLoader({ minVisibleMs, onDone }: { minVisibleMs: number; onDone: () => void }) {
  const { status } = useAuth();
  const [minElapsed, setMinElapsed] = useState(minVisibleMs === 0);
  const [timedOut, setTimedOut] = useState(false);
  // Observes the request DashboardPage makes; never fetches by itself.
  const { isPending } = useQuery({
    queryKey: ["dashboard-stats"],
    queryFn: ({ signal }) => api.getDashboardStats({ signal }),
    enabled: false,
  });
  const leaving = timedOut || (minElapsed && (!isPending || status === "unauthenticated"));

  useEffect(() => {
    const min = window.setTimeout(() => setMinElapsed(true), minVisibleMs);
    const max = window.setTimeout(() => setTimedOut(true), MAX_VISIBLE_MS);
    return () => {
      window.clearTimeout(min);
      window.clearTimeout(max);
    };
  }, [minVisibleMs]);

  useEffect(() => {
    if (!leaving) return;
    const fade = window.setTimeout(onDone, FADE_MS);
    return () => window.clearTimeout(fade);
  }, [leaving, onDone]);

  return <BrandLoader label="Loading your dashboard…" leaving={leaving} />;
}
