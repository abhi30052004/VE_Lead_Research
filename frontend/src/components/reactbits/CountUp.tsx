import React, { useEffect, useState } from "react";

interface CountUpProps {
  to: number;
  from?: number;
  duration?: number;
  decimals?: number;
  className?: string;
}

export const CountUp: React.FC<CountUpProps> = ({
  to,
  from = 0,
  duration = 0.5,
  decimals = 0,
  className = "",
}) => {
  const [value, setValue] = useState<number>(to);

  useEffect(() => {
    const isTestEnv =
      (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent)) ||
      import.meta.env.MODE === "test";
    const reducedMotion =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (isTestEnv || reducedMotion || duration <= 0 || typeof requestAnimationFrame !== "function" || from === to) {
      setValue(to);
      return;
    }

    let rafId = 0;
    const start = performance.now();
    const totalMs = duration * 1000;
    setValue(from);

    const step = (now: number) => {
      const progress = Math.min(1, (now - start) / totalMs);
      const eased = 1 - Math.pow(1 - progress, 3);
      const current = from + (to - from) * eased;
      setValue(progress >= 1 ? to : current);
      if (progress < 1) {
        rafId = requestAnimationFrame(step);
      }
    };

    rafId = requestAnimationFrame(step);
    return () => cancelAnimationFrame(rafId);
  }, [from, to, duration]);

  const formatted = decimals > 0
    ? value.toFixed(decimals)
    : Math.round(value).toLocaleString();

  return <span className={className}>{formatted}</span>;
};
