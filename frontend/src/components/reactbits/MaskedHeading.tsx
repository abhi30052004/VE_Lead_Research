import React, { useEffect, useState } from "react";

interface MaskedHeadingProps {
  lines: string[];
  tintColor?: string;
  backgroundImage?: string;
  staggerMs?: number;
  durationMs?: number;
  className?: string;
}

export const MaskedHeading: React.FC<MaskedHeadingProps> = ({
  lines,
  tintColor = "#3c998b",
  backgroundImage,
  staggerMs = 90,
  durationMs = 1100,
  className = "",
}) => {
  const isTestEnv =
    (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent)) ||
    import.meta.env.MODE === "test";
  const reducedMotion =
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const [revealed, setRevealed] = useState(isTestEnv || reducedMotion);

  useEffect(() => {
    if (revealed) return;
    const id = window.setTimeout(() => setRevealed(true), 40);
    return () => window.clearTimeout(id);
  }, [revealed]);

  const meshGradient = `linear-gradient(125deg, #e2fdf7 0%, ${tintColor} 28%, #00e5b8 50%, #0f3d42 74%, #a7f3d0 100%)`;
  const background = backgroundImage
    ? `${meshGradient}, url(${backgroundImage})`
    : meshGradient;

  let wordIndex = 0;

  return (
    <div className={`font-display text-center font-bold tracking-[-0.03em] leading-[1.06] ${className}`}>
      {lines.map((line, lineIdx) => {
        const words = line.split(" ");
        return (
          <div key={`${line}-${lineIdx}`} className="block">
            {words.map((word, wIdx) => {
              const idx = wordIndex++;
              return (
                <span
                  key={`${word}-${idx}`}
                  className="masked-heading-word inline-block"
                  style={{
                    backgroundImage: background,
                    backgroundBlendMode: backgroundImage ? "screen, normal" : undefined,
                    backgroundSize: "240% 240%",
                    WebkitBackgroundClip: "text",
                    backgroundClip: "text",
                    color: "transparent",
                    WebkitTextFillColor: "transparent",
                    transitionProperty: "opacity, transform",
                    transitionDuration: `${durationMs}ms`,
                    transitionTimingFunction: "cubic-bezier(0.22, 1, 0.36, 1)",
                    transitionDelay: revealed ? `${idx * staggerMs}ms` : "0ms",
                    opacity: revealed ? 1 : 0,
                    transform: revealed ? "scale(1) translateY(0px)" : "scale(0.86) translateY(10px)",
                    marginRight: wIdx < words.length - 1 ? "0.26em" : undefined,
                  }}
                >
                  {word}
                </span>
              );
            })}
          </div>
        );
      })}
    </div>
  );
};
