import React, { useEffect, useMemo, useRef, useState } from "react";

export interface RisingInkProps {
  text: string;
  as?: "h1" | "h2" | "h3" | "p" | "div" | "span";
  color?: string;
  /** [nearColor, farColor] for the 3D extrusion stack */
  colors?: [string, string];
  extrusion?: "solid" | "stack";
  plates?: number;
  lift?: number;
  radius?: number;
  perspective?: number;
  angle?: number;
  stiffness?: number;
  damping?: number;
  pop?: number;
  shadow?: number;
  area?: "parent" | "self";
  intro?: boolean;
  uppercase?: boolean;
  paused?: boolean;
  className?: string;
  style?: React.CSSProperties;
}

function clamp(v: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, v));
}

function hexToRgb(hex: string): [number, number, number] {
  const clean = hex.replace("#", "").trim();
  if (clean.length === 3) {
    return [
      parseInt(clean[0] + clean[0], 16),
      parseInt(clean[1] + clean[1], 16),
      parseInt(clean[2] + clean[2], 16),
    ];
  }
  if (clean.length >= 6) {
    const r = parseInt(clean.slice(0, 2), 16);
    const g = parseInt(clean.slice(2, 4), 16);
    const b = parseInt(clean.slice(4, 6), 16);
    if (!Number.isNaN(r) && !Number.isNaN(g) && !Number.isNaN(b)) {
      return [r, g, b];
    }
  }
  return [0, 229, 184];
}

function lerpColor(a: string, b: string, t: number): string {
  const [r1, g1, b1] = hexToRgb(a);
  const [r2, g2, b2] = hexToRgb(b);
  const k = clamp(t, 0, 1);
  return `rgb(${Math.round(r1 + (r2 - r1) * k)}, ${Math.round(
    g1 + (g2 - g1) * k
  )}, ${Math.round(b1 + (b2 - b1) * k)})`;
}

export const RisingInk: React.FC<RisingInkProps> = ({
  text,
  as: Tag = "h2",
  color = "#FFFFFF",
  colors = ["#00E5B8", "#1E40AF"],
  extrusion = "solid",
  plates = 7,
  lift = 0.36,
  radius = 1.4,
  perspective = 0.85,
  angle = 35,
  stiffness = 1.0,
  damping = 0.5,
  pop = 0.75,
  shadow = 0.49,
  area = "parent",
  intro = true,
  uppercase = false,
  paused = false,
  className = "",
  style,
}) => {
  const isTestEnv =
    (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent)) ||
    import.meta.env.MODE === "test";
  const reducedMotion =
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const rootRef = useRef<HTMLElement | null>(null);
  const glyphRefs = useRef<Array<HTMLSpanElement | null>>([]);
  const pointerRef = useRef<{ x: number; y: number; active: boolean }>({
    x: 0,
    y: 0,
    active: false,
  });
  const introStartRef = useRef<number | null>(null);
  const rafRef = useRef<number | null>(null);

  const lines = useMemo(() => text.split("\n"), [text]);
  const totalChars = useMemo(
    () => lines.reduce((sum, l) => sum + Array.from(l).length, 0),
    [lines]
  );

  // Per-glyph spring state: value + velocity
  const springPosRef = useRef<number[]>([]);
  const springVelRef = useRef<number[]>([]);
  const [, setTick] = useState(0);

  if (springPosRef.current.length !== totalChars) {
    springPosRef.current = new Array(totalChars).fill(0);
    springVelRef.current = new Array(totalChars).fill(0);
  }

  useEffect(() => {
    if (isTestEnv || reducedMotion || paused) return;

    const root = rootRef.current;
    if (!root) return;
    const targetEl =
      area === "parent" ? root.parentElement ?? root : root;

    const onPointerMove = (e: PointerEvent) => {
      pointerRef.current = { x: e.clientX, y: e.clientY, active: true };
    };
    const onPointerLeave = () => {
      pointerRef.current.active = false;
    };

    targetEl.addEventListener("pointermove", onPointerMove);
    targetEl.addEventListener("pointerleave", onPointerLeave);

    if (intro) {
      introStartRef.current = performance.now();
    }

    const rad = (angle * Math.PI) / 180;
    const dirX = Math.cos(rad);
    const dirY = Math.sin(rad);
    const plateCount = clamp(Math.round(plates), 1, 16);

    let lastTime = performance.now();

    const animate = (now: number) => {
      const dt = Math.min(0.032, Math.max(0.004, (now - lastTime) / 1000));
      lastTime = now;

      const computedSize = parseFloat(window.getComputedStyle(root).fontSize) || 36;
      const influenceRadius = Math.max(60, radius * computedSize * 2.8);

      // Intro wave runs for 1.5s on mount so user immediately sees the 3D ink lift
      const introElapsed =
        intro && introStartRef.current !== null
          ? (now - introStartRef.current) / 1000
          : 99;
      const introActive = introElapsed < 1.5;

      const springK = 140 * clamp(stiffness, 0.2, 3);
      const springD = 16 * clamp(damping, 0.15, 2);

      let anyMoving = false;

      for (let i = 0; i < totalChars; i++) {
        const el = glyphRefs.current[i];
        if (!el) continue;

        let target = 0;
        if (pointerRef.current.active) {
          const rect = el.getBoundingClientRect();
          const cx = rect.left + rect.width / 2;
          const cy = rect.top + rect.height / 2;
          const dist = Math.hypot(
            pointerRef.current.x - cx,
            pointerRef.current.y - cy
          );
          if (dist < influenceRadius) {
            target = Math.pow(1 - dist / influenceRadius, 1.4);
          }
        } else if (introActive) {
          const waveCenter = (introElapsed / 1.5) * (totalChars + 8) - 4;
          const d = Math.abs(i - waveCenter);
          if (d < 5) {
            target = Math.pow(1 - d / 5, 1.5) * 0.85;
          }
        }

        const pos = springPosRef.current[i];
        const vel = springVelRef.current[i];
        const force = (target - pos) * springK - vel * springD;
        const nextVel = vel + force * dt;
        const nextPos = clamp(pos + nextVel * dt, 0, 1.15);

        springPosRef.current[i] = nextPos;
        springVelRef.current[i] = nextVel;

        if (Math.abs(nextPos) > 0.002 || Math.abs(nextVel) > 0.002) {
          anyMoving = true;
        }

        // Apply 3D lift + solid/stack extrusion directly to DOM node for 60fps smoothness
        const liftPx = nextPos * lift * computedSize * 0.75;
        const tx = -dirX * liftPx;
        const ty = -dirY * liftPx;
        const scaleVal = 1 + nextPos * pop * 0.14;

        el.style.transform = `translate3d(${tx.toFixed(2)}px, ${ty.toFixed(
          2
        )}px, 0) scale(${scaleVal.toFixed(4)})`;

        if (nextPos > 0.01) {
          const shadows: string[] = [];
          const steps = extrusion === "solid" ? Math.max(plateCount * 2, 10) : plateCount;
          for (let p = 1; p <= steps; p++) {
            const frac = p / steps;
            const sx = dirX * liftPx * frac;
            const sy = dirY * liftPx * frac;
            const plateColor = lerpColor(colors[0], colors[1], frac);
            shadows.push(`${sx.toFixed(2)}px ${sy.toFixed(2)}px 0px ${plateColor}`);
          }
          if (shadow > 0) {
            const dropX = dirX * liftPx * 1.45;
            const dropY = dirY * liftPx * 1.45;
            const blur = (4 + liftPx * 0.65).toFixed(1);
            shadows.push(
              `${dropX.toFixed(2)}px ${dropY.toFixed(2)}px ${blur}px rgba(2, 6, 23, ${(
                shadow *
                0.85 *
                clamp(nextPos, 0, 1)
              ).toFixed(2)})`
            );
          }
          el.style.textShadow = shadows.join(", ");
        } else {
          el.style.textShadow = "none";
        }
      }

      if (anyMoving || pointerRef.current.active || introActive) {
        rafRef.current = window.requestAnimationFrame(animate);
      } else {
        rafRef.current = window.requestAnimationFrame(animate);
      }
    };

    rafRef.current = window.requestAnimationFrame(animate);
    setTick((t) => t + 1);

    return () => {
      targetEl.removeEventListener("pointermove", onPointerMove);
      targetEl.removeEventListener("pointerleave", onPointerLeave);
      if (rafRef.current !== null) {
        window.cancelAnimationFrame(rafRef.current);
      }
    };
  }, [
    angle,
    area,
    colors,
    damping,
    extrusion,
    intro,
    isTestEnv,
    lift,
    paused,
    plates,
    pop,
    radius,
    reducedMotion,
    shadow,
    stiffness,
    totalChars,
  ]);

  let charCursor = 0;

  return (
    <Tag
      ref={rootRef as React.RefObject<never>}
      className={`font-display font-bold leading-[1.08] tracking-[-0.03em] ${
        uppercase ? "uppercase" : ""
      } ${className}`}
      style={{
        color,
        perspective: `${Math.round(perspective * 1000)}px`,
        ...style,
      }}
      aria-label={text.replace(/\n/g, " ")}
    >
      {lines.map((line, lineIdx) => {
        const words = line.split(" ");
        return (
          <span key={`line-${lineIdx}`} className="block">
            {words.map((word, wIdx) => {
              const chars = Array.from(word);
              const spaceSlot = wIdx < words.length - 1;
              const wordEl = (
                <span
                  key={`word-${lineIdx}-${wIdx}`}
                  aria-hidden="true"
                  className="inline-flex whitespace-nowrap"
                >
                  {chars.map((ch, cIdx) => {
                    const idx = charCursor++;
                    return (
                      <span
                        key={`ch-${lineIdx}-${wIdx}-${cIdx}`}
                        ref={(el) => {
                          glyphRefs.current[idx] = el;
                        }}
                        className="inline-block will-change-transform"
                      >
                        {ch}
                      </span>
                    );
                  })}
                </span>
              );
              if (spaceSlot) {
                // Consume space index in charCursor so totalChars matches
                charCursor++;
              }
              return (
                <React.Fragment key={`frag-${lineIdx}-${wIdx}`}>
                  {wordEl}
                  {spaceSlot && (
                    <span aria-hidden="true" className="inline-block w-[0.26em]">
                      {" "}
                    </span>
                  )}
                </React.Fragment>
              );
            })}
          </span>
        );
      })}
    </Tag>
  );
};
