import { useEffect, useId, useRef, useState } from "react";
import { Check, ChevronDown } from "lucide-react";

export interface MaterialSelectOption {
  value: string;
  label: string;
}

interface MaterialSelectProps {
  id?: string;
  "aria-label"?: string;
  value: string;
  onChange: (value: string) => void;
  options: MaterialSelectOption[];
  placeholder?: string;
  disabled?: boolean;
  className?: string;
  menuClassName?: string;
}

export function MaterialSelect({
  id,
  "aria-label": ariaLabel,
  value,
  onChange,
  options,
  placeholder = "Select...",
  disabled = false,
  className = "",
  menuClassName = "",
}: MaterialSelectProps) {
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const rootRef = useRef<HTMLDivElement>(null);
  const listboxId = useId();

  const selected = options.find((opt) => opt.value === value);
  const displayLabel = selected?.label ?? placeholder;

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const toggleOpen = () => {
    if (disabled) return;
    setOpen((prev) => {
      const next = !prev;
      if (next) {
        const idx = options.findIndex((o) => o.value === value);
        setActiveIndex(idx >= 0 ? idx : 0);
      }
      return next;
    });
  };

  const handleSelect = (nextValue: string) => {
    onChange(nextValue);
    setOpen(false);
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>) => {
    if (disabled) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (!open) {
        setOpen(true);
        const idx = options.findIndex((o) => o.value === value);
        setActiveIndex(idx >= 0 ? idx : 0);
      } else {
        setActiveIndex((prev) => (options.length ? (prev + 1) % options.length : -1));
      }
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      if (!open) {
        setOpen(true);
        const idx = options.findIndex((o) => o.value === value);
        setActiveIndex(idx >= 0 ? idx : Math.max(0, options.length - 1));
      } else {
        setActiveIndex((prev) => (options.length ? (prev - 1 + options.length) % options.length : -1));
      }
    } else if (event.key === "Enter" || event.key === " ") {
      if (open && activeIndex >= 0 && options[activeIndex]) {
        event.preventDefault();
        handleSelect(options[activeIndex].value);
      }
    }
  };

  return (
    <div ref={rootRef} className={`relative inline-block ${className}`}>
      <button
        id={id}
        type="button"
        role="combobox"
        aria-label={ariaLabel}
        aria-expanded={open}
        aria-controls={listboxId}
        aria-haspopup="listbox"
        disabled={disabled}
        onClick={toggleOpen}
        onKeyDown={handleKeyDown}
        className={`flex w-full items-center justify-between gap-2 rounded-xl border bg-white px-3.5 py-2 text-left text-sm transition-all duration-150 ${
          disabled
            ? "cursor-not-allowed border-slate-200 bg-slate-50 text-slate-400"
            : open
              ? "border-indigo-600 text-slate-900 shadow-xs ring-2 ring-indigo-500/20"
              : "border-slate-300 text-slate-800 hover:border-slate-400 focus:border-indigo-600 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
        }`}
      >
        <span className={`truncate ${selected ? "text-slate-900" : "text-slate-500"}`}>
          {displayLabel}
        </span>
        <ChevronDown
          aria-hidden="true"
          className={`h-4 w-4 shrink-0 text-slate-500 transition-transform duration-150 ${open ? "rotate-180 text-indigo-600" : ""}`}
        />
      </button>

      {open && (
        <ul
          id={listboxId}
          role="listbox"
          aria-label={ariaLabel}
          className={`absolute right-0 left-0 z-50 mt-1.5 max-h-64 min-w-[11rem] overflow-y-auto rounded-xl border border-slate-200 bg-white py-1.5 shadow-lg ring-1 ring-slate-950/5 ${menuClassName}`}
        >
          {options.length === 0 ? (
            <li className="px-3.5 py-2 text-xs text-slate-500">No options</li>
          ) : (
            options.map((opt, idx) => {
              const isSelected = opt.value === value;
              const isActive = idx === activeIndex;
              return (
                <li
                  key={`${opt.value}-${idx}`}
                  role="option"
                  aria-selected={isSelected}
                  onMouseEnter={() => setActiveIndex(idx)}
                  onClick={() => handleSelect(opt.value)}
                  className={`flex cursor-pointer items-center justify-between gap-2 px-3.5 py-2 text-sm transition-colors ${
                    isSelected
                      ? "bg-indigo-50 font-medium text-indigo-700"
                      : isActive
                        ? "bg-slate-100 text-slate-900"
                        : "text-slate-700 hover:bg-slate-50"
                  }`}
                >
                  <span className="truncate">{opt.label}</span>
                  {isSelected && <Check aria-hidden="true" className="h-4 w-4 shrink-0 text-indigo-600" />}
                </li>
              );
            })
          )}
        </ul>
      )}
    </div>
  );
}
