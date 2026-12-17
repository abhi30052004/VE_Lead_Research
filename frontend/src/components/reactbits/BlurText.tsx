import React, { useEffect, useState } from "react";

interface BlurTextProps {
  text: string;
  className?: string;
  delayMs?: number;
}

export const BlurText: React.FC<BlurTextProps> = ({
  text,
  className = "",
  delayMs = 55,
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

  const words = text.split(" ");

  return (
    <span className={className}>
      {words.map((word, index) => (
        <span
          key={`${word}-${index}`}
          className="inline-block transition-all duration-500 ease-out"
          style={{
            transitionDelay: revealed ? `${index * delayMs}ms` : "0ms",
            opacity: revealed ? 1 : 0,
            filter: revealed ? "blur(0px)" : "blur(8px)",
            transform: revealed ? "translateY(0px)" : "translateY(8px)",
            marginRight: index < words.length - 1 ? "0.28em" : undefined,
          }}
        >
          {word}
        </span>
      ))}
    </span>
  );
};
