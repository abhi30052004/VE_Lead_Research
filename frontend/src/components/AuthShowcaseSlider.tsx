import React, { useEffect, useState } from "react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  Activity,
  ArrowUpRight,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  FileText,
  Globe,
  Pause,
  Play,
  Search,
  ShieldCheck,
  Sparkles,
  TrendingUp,
} from "lucide-react";

interface ShowcaseSlide {
  id: string;
  eyebrow: string;
  title: string;
  description: string;
  highlight: string;
  renderPreview: (reducedMotion: boolean) => React.ReactNode;
}

const SLIDE_INTERVAL_MS = 5500;

const SLIDES: ShowcaseSlide[] = [
  {
    id: "autonomous-research",
    eyebrow: "01 · Automated Intake & Enrichment",
    title: "Autonomous Company & Lead Intelligence",
    description:
      "Submit a company name or domain to launch multi-source AI verification, corporate registry checks, and deep-dive research in seconds.",
    highlight: "Multi-agent pipeline · Real-time status",
    renderPreview: (reducedMotion) => (
      <div className="space-y-3">
        <div className="flex items-center justify-between rounded-xl border border-white/10 bg-white/5 px-3.5 py-2.5 backdrop-blur-xs">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-teal-400/15 text-teal-300">
              <Globe className="h-4 w-4" aria-hidden="true" />
            </div>
            <div>
              <p className="text-xs font-semibold text-white">Acme Systems Inc.</p>
              <p className="text-[11px] text-slate-300">United States · Deep Research</p>
            </div>
          </div>
          <span className="inline-flex items-center gap-1 rounded-full bg-teal-400/15 px-2.5 py-0.5 text-[11px] font-semibold text-teal-200">
            <span className="h-1.5 w-1.5 rounded-full bg-teal-300" aria-hidden="true" />
            Running
          </span>
        </div>

        <div className="space-y-2 rounded-xl border border-white/10 bg-slate-900/60 p-3.5">
          {[
            { label: "Corporate Registry & Domain", status: "Verified", done: true },
            { label: "Tech Stack & Hiring Velocity", status: "Indexed", done: true },
            { label: "Outsourcing & Risk Synthesis", status: "Analyzing…", done: false },
          ].map((step, idx) => (
            <motion.div
              key={step.label}
              initial={reducedMotion ? false : { opacity: 0, x: -8 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ delay: reducedMotion ? 0 : 0.12 * idx, duration: 0.35 }}
              className="flex items-center justify-between text-xs"
            >
              <div className="flex items-center gap-2 text-slate-200">
                {step.done ? (
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-teal-300" aria-hidden="true" />
                ) : (
                  <Activity className="h-3.5 w-3.5 shrink-0 text-indigo-300" aria-hidden="true" />
                )}
                <span>{step.label}</span>
              </div>
              <span className={step.done ? "text-[11px] font-medium text-teal-300" : "text-[11px] font-medium text-indigo-200"}>
                {step.status}
              </span>
            </motion.div>
          ))}
        </div>
      </div>
    ),
  },
  {
    id: "risk-triage",
    eyebrow: "02 · Risk Triage & Opportunity Scoring",
    title: "Instant Triage & Opportunity Scoring",
    description:
      "Automatically classify every prospect by risk tier and surface high-potential outsourcing opportunities with transparent confidence metrics.",
    highlight: "Low / Medium / High triage · 0–100 score",
    renderPreview: (reducedMotion) => (
      <div className="space-y-3">
        <div className="grid grid-cols-2 gap-2.5">
          <div className="rounded-xl border border-white/10 bg-white/5 p-3">
            <p className="text-[11px] font-medium text-slate-300">Opportunity Score</p>
            <div className="mt-1 flex items-baseline gap-1.5">
              <span className="text-2xl font-bold tracking-tight text-white">88</span>
              <span className="text-xs font-medium text-teal-300">/ 100</span>
            </div>
            <p className="mt-1 inline-flex items-center gap-1 text-[11px] text-teal-200">
              <TrendingUp className="h-3 w-3" aria-hidden="true" />
              High fit signal
            </p>
          </div>
          <div className="rounded-xl border border-white/10 bg-white/5 p-3">
            <p className="text-[11px] font-medium text-slate-300">Risk Assessment</p>
            <div className="mt-1.5 inline-flex items-center gap-1.5 rounded-full bg-emerald-400/15 px-2.5 py-1 text-xs font-semibold text-emerald-200">
              <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
              LOW RISK
            </div>
            <p className="mt-1.5 text-[11px] text-slate-300">Active entity · Clean filings</p>
          </div>
        </div>

        <div className="space-y-2 rounded-xl border border-white/10 bg-slate-900/60 p-3.5">
          {[
            { label: "Engineering Demand", pct: 92, color: "bg-teal-400" },
            { label: "Entity Legitimacy", pct: 96, color: "bg-indigo-400" },
            { label: "Growth Momentum", pct: 81, color: "bg-sky-400" },
          ].map((bar, idx) => (
            <div key={bar.label} className="space-y-1">
              <div className="flex justify-between text-[11px]">
                <span className="text-slate-200">{bar.label}</span>
                <span className="font-semibold text-white">{bar.pct}%</span>
              </div>
              <div className="h-1.5 overflow-hidden rounded-full bg-white/10">
                <motion.div
                  initial={reducedMotion ? { width: `${bar.pct}%` } : { width: 0 }}
                  animate={{ width: `${bar.pct}%` }}
                  transition={{ delay: reducedMotion ? 0 : 0.1 + idx * 0.1, duration: 0.6, ease: [0.22, 1, 0.36, 1] }}
                  className={`h-full rounded-full ${bar.color}`}
                />
              </div>
            </div>
          ))}
        </div>
      </div>
    ),
  },
  {
    id: "evidence-explorer",
    eyebrow: "03 · Source-Backed Verification",
    title: "Auditable Evidence & Citations",
    description:
      "Every finding is backed by traceable web sources, public company signals, and filings so your team can verify insights with zero guesswork.",
    highlight: "Primary citations · Confidence tags",
    renderPreview: (reducedMotion) => (
      <div className="space-y-2.5">
        {[
          {
            source: "Official Careers & LinkedIn",
            snippet: "14 open full-stack & cloud engineering roles added in Q4",
            badge: "Verified Signal",
          },
          {
            source: "Corporate Registry Filing",
            snippet: "Active incorporation verified · 180+ estimated headcount",
            badge: "Primary Source",
          },
          {
            source: "Tech Stack & DNS Signals",
            snippet: "React, TypeScript, AWS & Kubernetes infrastructure detected",
            badge: "Live Crawl",
          },
        ].map((item, idx) => (
          <motion.div
            key={item.source}
            initial={reducedMotion ? false : { opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: reducedMotion ? 0 : 0.1 * idx, duration: 0.35 }}
            className="flex items-start justify-between gap-3 rounded-xl border border-white/10 bg-white/5 px-3.5 py-2.5"
          >
            <div className="min-w-0 space-y-0.5">
              <div className="flex items-center gap-1.5 text-[11px] font-semibold text-teal-200">
                <Search className="h-3 w-3 shrink-0" aria-hidden="true" />
                <span className="truncate">{item.source}</span>
              </div>
              <p className="text-xs text-slate-200">{item.snippet}</p>
            </div>
            <span className="shrink-0 rounded-md bg-indigo-400/20 px-2 py-0.5 text-[10px] font-semibold text-indigo-100">
              {item.badge}
            </span>
          </motion.div>
        ))}
      </div>
    ),
  },
  {
    id: "executive-reports",
    eyebrow: "04 · Decision-Ready Briefs",
    title: "Executive Intelligence Reports",
    description:
      "Review structured company briefs, compare historical research runs, and export clean reports directly for sales and delivery teams.",
    highlight: "Structured briefs · Team history",
    renderPreview: (reducedMotion) => (
      <div className="space-y-3">
        <div className="rounded-xl border border-white/10 bg-white/5 p-3.5">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-500/25 text-indigo-200">
                <FileText className="h-4 w-4" aria-hidden="true" />
              </div>
              <div>
                <p className="text-xs font-semibold text-white">Executive Brief · Ready</p>
                <p className="text-[11px] text-slate-300">Company profile, risks &amp; outreach angle</p>
              </div>
            </div>
            <ArrowUpRight className="h-4 w-4 text-teal-300" aria-hidden="true" />
          </div>

          <div className="mt-3 grid grid-cols-3 gap-2 border-t border-white/10 pt-3">
            {[
              { k: "Sources", v: "24" },
              { k: "Signals", v: "11" },
              { k: "Triage", v: "LOW" },
            ].map((stat, idx) => (
              <motion.div
                key={stat.k}
                initial={reducedMotion ? false : { opacity: 0, scale: 0.95 }}
                animate={{ opacity: 1, scale: 1 }}
                transition={{ delay: reducedMotion ? 0 : 0.1 * idx, duration: 0.3 }}
                className="rounded-lg bg-slate-900/70 px-2.5 py-2 text-center"
              >
                <p className="text-[10px] uppercase tracking-wider text-slate-300">{stat.k}</p>
                <p className="mt-0.5 text-sm font-bold text-white">{stat.v}</p>
              </motion.div>
            ))}
          </div>
        </div>
      </div>
    ),
  },
];

const slideVariants = {
  enter: (direction: number) => ({
    x: direction > 0 ? 36 : -36,
    opacity: 0,
  }),
  center: {
    x: 0,
    opacity: 1,
  },
  exit: (direction: number) => ({
    x: direction > 0 ? -36 : 36,
    opacity: 0,
  }),
};

export const AuthShowcaseSlider: React.FC = () => {
  const prefersReducedMotion = Boolean(useReducedMotion());
  const [[activeIndex, direction], setSlideState] = useState<[number, number]>([0, 1]);
  const [isPaused, setIsPaused] = useState(false);

  const paginate = (step: number) => {
    setSlideState(([prev]) => [(prev + step + SLIDES.length) % SLIDES.length, step]);
  };

  const goToSlide = (targetIndex: number) => {
    setSlideState(([prev]) => {
      if (prev === targetIndex) return [prev, 1];
      return [targetIndex, targetIndex > prev ? 1 : -1];
    });
  };

  useEffect(() => {
    if (isPaused || prefersReducedMotion) return;
    const timer = window.setInterval(() => {
      setSlideState(([prev]) => [(prev + 1) % SLIDES.length, 1]);
    }, SLIDE_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [isPaused, prefersReducedMotion]);

  const activeSlide = SLIDES[activeIndex];

  return (
    <section
      aria-roledescription="carousel"
      aria-label="Virtual Employee AI-Lead Research capabilities"
      onMouseEnter={() => setIsPaused(true)}
      onMouseLeave={() => setIsPaused(false)}
      className="relative flex flex-col justify-between overflow-hidden rounded-3xl bg-slate-950 p-6 text-white shadow-2xl shadow-indigo-950/20 sm:p-8 lg:min-h-[600px] lg:p-10"
    >
      {/* Ambient background glow & subtle grid */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_at_top_left,rgba(99,102,241,0.32),transparent_55%),radial-gradient(ellipse_at_bottom_right,rgba(6,214,180,0.22),transparent_55%)]"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 opacity-[0.06]"
        style={{
          backgroundImage:
            "linear-gradient(to right, #fff 1px, transparent 1px), linear-gradient(to bottom, #fff 1px, transparent 1px)",
          backgroundSize: "36px 36px",
        }}
      />

      {/* Top Brand Header */}
      <div className="relative z-10 flex items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-teal-400/15 ring-1 ring-teal-300/30">
            <Sparkles className="h-5 w-5 text-teal-300" aria-hidden="true" />
          </div>
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.16em] text-teal-300">Virtual Employee</p>
            <p className="text-sm font-semibold text-white">AI-Lead Research Platform</p>
          </div>
        </div>
        <span className="hidden rounded-full border border-white/15 bg-white/5 px-3 py-1 text-[11px] font-medium text-slate-200 sm:inline-flex">
          Intelligent Verification
        </span>
      </div>

      {/* Animated Slide Content */}
      <div className="relative z-10 my-6 flex-1 lg:my-8 lg:flex lg:flex-col lg:justify-center">
        <AnimatePresence mode="wait" custom={direction}>
          <motion.div
            key={activeSlide.id}
            custom={direction}
            variants={prefersReducedMotion ? undefined : slideVariants}
            initial={prefersReducedMotion ? { opacity: 0 } : "enter"}
            animate={prefersReducedMotion ? { opacity: 1 } : "center"}
            exit={prefersReducedMotion ? { opacity: 0 } : "exit"}
            transition={{ duration: prefersReducedMotion ? 0.15 : 0.42, ease: [0.22, 1, 0.36, 1] }}
            className="space-y-5"
          >
            <div className="space-y-2.5">
              <p className="text-xs font-semibold uppercase tracking-[0.14em] text-teal-300">
                {activeSlide.eyebrow}
              </p>
              <h2 className="text-2xl font-bold tracking-tight text-white sm:text-3xl">
                {activeSlide.title}
              </h2>
              <p className="max-w-lg text-sm leading-relaxed text-slate-200">
                {activeSlide.description}
              </p>
            </div>

            {/* Interactive UI Preview Card */}
            <div className="rounded-2xl border border-white/15 bg-white/[0.04] p-4 shadow-inner backdrop-blur-md">
              {activeSlide.renderPreview(prefersReducedMotion)}
            </div>

            <p className="text-xs font-medium text-slate-300">{activeSlide.highlight}</p>
          </motion.div>
        </AnimatePresence>
      </div>

      {/* Bottom Carousel Controls */}
      <div className="relative z-10 flex flex-wrap items-center justify-between gap-4 border-t border-white/10 pt-5">
        <div className="flex items-center gap-2" role="tablist" aria-label="Choose a feature slide">
          {SLIDES.map((slide, idx) => {
            const active = idx === activeIndex;
            return (
              <button
                key={slide.id}
                type="button"
                role="tab"
                aria-selected={active}
                aria-label={`Slide ${idx + 1}: ${slide.title}`}
                onClick={() => goToSlide(idx)}
                className={`relative h-2.5 overflow-hidden rounded-full transition-all ${active ? "w-10 bg-white/25" : "w-2.5 bg-white/25 hover:bg-white/45"
                  }`}
              >
                {active && (
                  <motion.span
                    key={`${slide.id}-${isPaused ? "paused" : "playing"}`}
                    initial={{ scaleX: 0 }}
                    animate={{ scaleX: 1 }}
                    transition={
                      isPaused || prefersReducedMotion
                        ? { duration: 0 }
                        : { duration: SLIDE_INTERVAL_MS / 1000, ease: "linear" }
                    }
                    style={{ transformOrigin: "left" }}
                    className="absolute inset-0 rounded-full bg-teal-300"
                  />
                )}
              </button>
            );
          })}
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setIsPaused((prev) => !prev)}
            aria-label={isPaused ? "Resume slideshow" : "Pause slideshow"}
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-white/15 bg-white/5 text-slate-200 transition hover:bg-white/15 hover:text-white"
          >
            {isPaused ? <Play className="h-3.5 w-3.5" aria-hidden="true" /> : <Pause className="h-3.5 w-3.5" aria-hidden="true" />}
          </button>
          <button
            type="button"
            onClick={() => paginate(-1)}
            aria-label="Previous slide"
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-white/15 bg-white/5 text-slate-200 transition hover:bg-white/15 hover:text-white"
          >
            <ChevronLeft className="h-4 w-4" aria-hidden="true" />
          </button>
          <button
            type="button"
            onClick={() => paginate(1)}
            aria-label="Next slide"
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-white/15 bg-white/5 text-slate-200 transition hover:bg-white/15 hover:text-white"
          >
            <ChevronRight className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </div>
    </section>
  );
};
