import React, {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";

export interface TextMorphProps {
  words: string[];
  /** Seconds between automatic morphs (default: 2.6) */
  interval?: number;
  /** Duration of a single morph transition in seconds (default: 1.1) */
  duration?: number;
  /** Ripple intensity across the word 0..0.9 (default: 0.25) */
  stagger?: number;
  /** Ripple origin (default: "start") */
  staggerFrom?: "start" | "end" | "center" | "edges";
  /** How far changing letters drift toward their next slot 0..1 (default: 0.5) */
  travel?: number;
  /** Gooey fusion radius in em (default: 0.1) */
  goo?: number;
  /** Extra weight letters gain mid-morph in em (default: 0.02) */
  swell?: number;
  /** Softness / blur strength 0..1 (default: 0.8) */
  softness?: number;
  /** Growth/settle scale factor (default: 0.04) */
  scale?: number;
  /** Base text colour (default: "#FAFAFA") */
  textColor?: string;
  /** Mid-morph tint colour (default: "#8B5CF6") */
  morphColor?: string;
  /** Mid-morph tint strength 0..1 (default: 0.45) */
  tint?: number;
  /** Morph mode (default: "liquid") */
  mode?: "liquid" | "blur";
  /** Trigger mode (default: "auto") */
  trigger?: "auto" | "hover" | "click";
  /** Loop back to first word (default: true) */
  loop?: boolean;
  /** Pause auto cycling while hovered (default: false) */
  pauseOnHover?: boolean;
  /** Pause auto cycling externally (default: false) */
  paused?: boolean;
  className?: string;
  style?: React.CSSProperties;
}

interface GlyphMeasure {
  char: string;
  centerX: number;
}

interface MatchedPair {
  char: string;
  fromX: number;
  toX: number;
  fromIdx: number;
  toIdx: number;
}

interface LeavingGlyph {
  char: string;
  fromX: number;
  toX: number;
  idx: number;
}

interface ArrivingGlyph {
  char: string;
  fromX: number;
  toX: number;
  idx: number;
}

function clamp(v: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, v));
}

function easeSmooth(t: number): number {
  const x = clamp(t, 0, 1);
  return x * x * x * (x * (x * 6 - 15) + 10);
}

function hexToRgb(hex: string): [number, number, number] {
  const clean = hex.replace("#", "").trim();
  if (clean.length === 3) {
    const r = parseInt(clean[0] + clean[0], 16);
    const g = parseInt(clean[1] + clean[1], 16);
    const b = parseInt(clean[2] + clean[2], 16);
    return [r, g, b];
  }
  if (clean.length >= 6) {
    const r = parseInt(clean.slice(0, 2), 16);
    const g = parseInt(clean.slice(2, 4), 16);
    const b = parseInt(clean.slice(4, 6), 16);
    if (!Number.isNaN(r) && !Number.isNaN(g) && !Number.isNaN(b)) {
      return [r, g, b];
    }
  }
  return [250, 250, 250];
}

function lerpColor(
  fromHex: string,
  toHex: string,
  amount: number
): string {
  const t = clamp(amount, 0, 1);
  const [r1, g1, b1] = hexToRgb(fromHex);
  const [r2, g2, b2] = hexToRgb(toHex);
  const r = Math.round(r1 + (r2 - r1) * t);
  const g = Math.round(g1 + (g2 - g1) * t);
  const b = Math.round(b1 + (b2 - b1) * t);
  return `rgb(${r}, ${g}, ${b})`;
}

function getStaggerOrder(
  index: number,
  total: number,
  from: "start" | "end" | "center" | "edges"
): number {
  if (total <= 1) return 0;
  const norm = index / (total - 1);
  switch (from) {
    case "end":
      return 1 - norm;
    case "center":
      return Math.abs(norm - 0.5) * 2;
    case "edges":
      return 1 - Math.abs(norm - 0.5) * 2;
    case "start":
    default:
      return norm;
  }
}

function matchGlyphs(
  fromGlyphs: GlyphMeasure[],
  toGlyphs: GlyphMeasure[]
): {
  shared: MatchedPair[];
  leaving: LeavingGlyph[];
  arriving: ArrivingGlyph[];
} {
  const usedTo = new Set<number>();
  const shared: MatchedPair[] = [];
  const leaving: LeavingGlyph[] = [];

  for (let i = 0; i < fromGlyphs.length; i++) {
    const fg = fromGlyphs[i];
    if (fg.char === " ") continue;
    let bestJ = -1;
    let bestDist = Infinity;
    for (let j = 0; j < toGlyphs.length; j++) {
      if (usedTo.has(j) || toGlyphs[j].char !== fg.char) continue;
      const dist = Math.abs(toGlyphs[j].centerX - fg.centerX);
      if (dist < bestDist) {
        bestDist = dist;
        bestJ = j;
      }
    }
    if (bestJ !== -1) {
      usedTo.add(bestJ);
      shared.push({
        char: fg.char,
        fromX: fg.centerX,
        toX: toGlyphs[bestJ].centerX,
        fromIdx: i,
        toIdx: bestJ,
      });
    } else {
      const targetRef =
        toGlyphs[Math.min(i, Math.max(0, toGlyphs.length - 1))]?.centerX ?? 0;
      leaving.push({
        char: fg.char,
        fromX: fg.centerX,
        toX: targetRef,
        idx: i,
      });
    }
  }

  const arriving: ArrivingGlyph[] = [];
  for (let j = 0; j < toGlyphs.length; j++) {
    const tg = toGlyphs[j];
    if (tg.char === " " || usedTo.has(j)) continue;
    const sourceRef =
      fromGlyphs[Math.min(j, Math.max(0, fromGlyphs.length - 1))]?.centerX ?? 0;
    arriving.push({
      char: tg.char,
      fromX: sourceRef,
      toX: tg.centerX,
      idx: j,
    });
  }

  return { shared, leaving, arriving };
}

export const TextMorph: React.FC<TextMorphProps> = ({
  words,
  interval = 2.6,
  duration = 1.1,
  stagger = 0.25,
  staggerFrom = "start",
  travel = 0.5,
  goo = 0.1,
  swell = 0.02,
  softness = 0.8,
  scale = 0.04,
  textColor = "#FAFAFA",
  morphColor = "#00E5B8",
  tint = 0.45,
  mode = "liquid",
  trigger = "auto",
  loop = true,
  pauseOnHover = false,
  paused = false,
  className = "",
  style,
}) => {
  const safeWords = useMemo(
    () => (words.length > 0 ? words : [""]),
    [words]
  );
  const filterId = `text-morph-goo-${useId().replace(/:/g, "")}`;

  const isTestEnv =
    (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent)) ||
    import.meta.env.MODE === "test";
  const reducedMotion =
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const [index, setIndex] = useState(0);
  const [prevIndex, setPrevIndex] = useState<number | null>(null);
  const [progress, setProgress] = useState(1);
  const [isHovered, setIsHovered] = useState(false);

  const containerRef = useRef<HTMLSpanElement | null>(null);
  const fromMeasureRef = useRef<HTMLSpanElement | null>(null);
  const toMeasureRef = useRef<HTMLSpanElement | null>(null);
  const rafRef = useRef<number | null>(null);

  const [fontSizePx, setFontSizePx] = useState(24);
  const [measured, setMeasured] = useState<{
    from: GlyphMeasure[];
    to: GlyphMeasure[];
  }>({ from: [], to: [] });

  const currentWord = safeWords[index] ?? "";
  const previousWord = prevIndex !== null ? safeWords[prevIndex] ?? "" : null;

  const advance = useCallback(() => {
    if (safeWords.length <= 1) return;
    setIndex((current) => {
      const next = current + 1;
      if (next >= safeWords.length) {
        if (!loop) return current;
        setPrevIndex(current);
        return 0;
      }
      setPrevIndex(current);
      return next;
    });
    setProgress(0);
  }, [loop, safeWords.length]);

  // Measure exact centered glyph X positions from DOM
  useLayoutEffect(() => {
    if (isTestEnv || reducedMotion) return;
    const container = containerRef.current;
    if (container && typeof window !== "undefined") {
      const computed = window.getComputedStyle(container);
      const px = parseFloat(computed.fontSize);
      if (!Number.isNaN(px) && px > 0) {
        setFontSizePx(px);
      }
    }

    const measureRow = (el: HTMLSpanElement | null): GlyphMeasure[] => {
      if (!el) return [];
      const rowRect = el.getBoundingClientRect();
      const rowCenter = rowRect.left + rowRect.width / 2;
      const children = Array.from(el.children) as HTMLElement[];
      return children.map((child) => {
        const r = child.getBoundingClientRect();
        return {
          char: child.dataset.char ?? child.textContent ?? "",
          centerX: r.left + r.width / 2 - rowCenter,
        };
      });
    };

    setMeasured({
      from: measureRow(fromMeasureRef.current),
      to: measureRow(toMeasureRef.current),
    });
  }, [currentWord, previousWord, isTestEnv, reducedMotion]);

  // Drive morph progress via requestAnimationFrame
  useEffect(() => {
    if (isTestEnv || reducedMotion || prevIndex === null) {
      setProgress(1);
      return;
    }

    const durationMs = Math.max(150, duration * 1000);
    let startTime: number | null = null;

    const tick = (now: number) => {
      if (startTime === null) startTime = now;
      const elapsed = now - startTime;
      const raw = clamp(elapsed / durationMs, 0, 1);
      setProgress(raw);
      if (raw < 1) {
        rafRef.current = window.requestAnimationFrame(tick);
      } else {
        setPrevIndex(null);
      }
    };

    rafRef.current = window.requestAnimationFrame(tick);
    return () => {
      if (rafRef.current !== null) {
        window.cancelAnimationFrame(rafRef.current);
      }
    };
  }, [prevIndex, index, duration, isTestEnv, reducedMotion]);

  // Auto interval
  useEffect(() => {
    if (
      isTestEnv ||
      reducedMotion ||
      paused ||
      trigger !== "auto" ||
      safeWords.length <= 1
    ) {
      return;
    }
    if (pauseOnHover && isHovered) return;
    const id = window.setInterval(advance, Math.max(800, interval * 1000));
    return () => window.clearInterval(id);
  }, [
    advance,
    interval,
    isHovered,
    isTestEnv,
    pauseOnHover,
    paused,
    reducedMotion,
    safeWords.length,
    trigger,
  ]);

  const isMorphing =
    !isTestEnv && !reducedMotion && previousWord !== null && progress < 1;

  const { shared, leaving, arriving } = useMemo(() => {
    if (!isMorphing || measured.from.length === 0 || measured.to.length === 0) {
      return { shared: [], leaving: [], arriving: [] };
    }
    return matchGlyphs(measured.from, measured.to);
  }, [isMorphing, measured]);

  const globalBell = isMorphing ? Math.sin(Math.PI * progress) : 0;
  const gooStdDev =
    mode === "liquid" && isMorphing
      ? Math.max(0, globalBell * goo * fontSizePx * (0.7 + softness * 0.6))
      : 0;
  const clampedStagger = clamp(stagger, 0, 0.9);

  const localProgress = (idx: number, total: number) => {
    if (clampedStagger <= 0) return progress;
    const delay = getStaggerOrder(idx, total, staggerFrom) * clampedStagger;
    return clamp((progress - delay) / (1 - clampedStagger), 0, 1);
  };

  const swellPx = swell * fontSizePx;

  return (
    <span
      ref={containerRef}
      className={`relative inline-grid place-items-center align-baseline ${
        trigger === "click" ? "cursor-pointer select-none" : ""
      } ${className}`}
      style={{
        color: textColor,
        filter:
          mode === "liquid" && isMorphing && gooStdDev > 0.12
            ? `url(#${filterId})`
            : undefined,
        ...style,
      }}
      aria-label={currentWord}
      onMouseEnter={() => {
        setIsHovered(true);
        if (trigger === "hover" && !isTestEnv && !reducedMotion) {
          advance();
        }
      }}
      onMouseLeave={() => setIsHovered(false)}
      onClick={() => {
        if (trigger === "click" && !isTestEnv && !reducedMotion) {
          advance();
        }
      }}
    >
      {mode === "liquid" && (
        <svg
          aria-hidden="true"
          className="pointer-events-none absolute h-0 w-0 overflow-hidden"
        >
          <defs>
            <filter id={filterId} x="-20%" y="-40%" width="140%" height="180%">
              <feGaussianBlur
                in="SourceGraphic"
                stdDeviation={gooStdDev.toFixed(2)}
                result="blur"
              />
              <feColorMatrix
                in="blur"
                mode="matrix"
                values="1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  0 0 0 16 -6"
                result="goo"
              />
            </filter>
          </defs>
        </svg>
      )}

      {/* Hidden DOM rows to measure exact character centers */}
      <span
        ref={fromMeasureRef}
        aria-hidden="true"
        className="pointer-events-none invisible col-start-1 row-start-1 whitespace-nowrap"
      >
        {Array.from(previousWord ?? currentWord).map((ch, i) => (
          <span key={`fm-${i}`} data-char={ch} className="inline-block">
            {ch === " " ? "\u00A0" : ch}
          </span>
        ))}
      </span>
      <span
        ref={toMeasureRef}
        aria-hidden="true"
        className="pointer-events-none invisible col-start-1 row-start-1 whitespace-nowrap"
      >
        {Array.from(currentWord).map((ch, i) => (
          <span key={`tm-${i}`} data-char={ch} className="inline-block">
            {ch === " " ? "\u00A0" : ch}
          </span>
        ))}
      </span>

      {/* Settled crisp word when not morphing */}
      {!isMorphing && (
        <span className="col-start-1 row-start-1 whitespace-nowrap">
          {currentWord}
        </span>
      )}

      {/* Active morphing layer */}
      {isMorphing && (
        <span
          aria-hidden="true"
          className="relative col-start-1 row-start-1 h-[1.25em] w-full overflow-visible"
        >
          {shared.map((item) => {
            const t = easeSmooth(
              localProgress(item.toIdx, measured.to.length)
            );
            const x = item.fromX + (item.toX - item.fromX) * t;
            const bell = Math.sin(Math.PI * t);
            const s = 1 + bell * scale * 0.5;
            return (
              <span
                key={`s-${item.fromIdx}-${item.toIdx}`}
                className="absolute left-1/2 top-1/2 inline-block will-change-transform"
                style={{
                  transform: `translate(-50%, -50%) translate3d(${x.toFixed(2)}px, 0, 0) scale(${s.toFixed(3)})`,
                  color: lerpColor(textColor, morphColor, bell * tint * 0.35),
                }}
              >
                {item.char}
              </span>
            );
          })}

          {leaving.map((item) => {
            const rawT = localProgress(item.idx, measured.from.length);
            const t = easeSmooth(rawT);
            const x = item.fromX + (item.toX - item.fromX) * t * travel;
            const bell = Math.sin(Math.PI * rawT);
            const opacity = clamp(1 - t * 1.05, 0, 1);
            const s = 1 + rawT * scale;
            const blurPx =
              mode === "blur" ? rawT * softness * 6 : rawT * softness * 1.8;
            return (
              <span
                key={`l-${item.idx}`}
                className="absolute left-1/2 top-1/2 inline-block will-change-transform"
                style={{
                  opacity,
                  transform: `translate(-50%, -50%) translate3d(${x.toFixed(2)}px, 0, 0) scale(${s.toFixed(3)})`,
                  color: lerpColor(textColor, morphColor, bell * tint),
                  filter: blurPx > 0.1 ? `blur(${blurPx.toFixed(2)}px)` : undefined,
                  WebkitTextStroke:
                    swellPx > 0.1
                      ? `${(bell * swellPx).toFixed(2)}px currentColor`
                      : undefined,
                }}
              >
                {item.char}
              </span>
            );
          })}

          {arriving.map((item) => {
            const rawT = localProgress(item.idx, measured.to.length);
            const t = easeSmooth(rawT);
            const x = item.fromX + (item.toX - item.fromX) * (1 - (1 - t) * travel);
            const bell = Math.sin(Math.PI * rawT);
            const opacity = clamp(t * 1.05, 0, 1);
            const s = 1 + (1 - rawT) * scale;
            const blurPx =
              mode === "blur"
                ? (1 - rawT) * softness * 6
                : (1 - rawT) * softness * 1.8;
            return (
              <span
                key={`a-${item.idx}`}
                className="absolute left-1/2 top-1/2 inline-block will-change-transform"
                style={{
                  opacity,
                  transform: `translate(-50%, -50%) translate3d(${x.toFixed(2)}px, 0, 0) scale(${s.toFixed(3)})`,
                  color: lerpColor(textColor, morphColor, bell * tint),
                  filter: blurPx > 0.1 ? `blur(${blurPx.toFixed(2)}px)` : undefined,
                  WebkitTextStroke:
                    swellPx > 0.1
                      ? `${(bell * swellPx).toFixed(2)}px currentColor`
                      : undefined,
                }}
              >
                {item.char}
              </span>
            );
          })}
        </span>
      )}
    </span>
  );
};
