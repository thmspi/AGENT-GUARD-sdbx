import { useCallback, useEffect, useRef, useState } from "react";

const duration = 420;
export function usePanel(
  initial: boolean,
): [boolean, (open: boolean) => void, boolean] {
  const [open, setOpen] = useState(initial);
  const [mounted, setMounted] = useState(initial);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  const setPanel = useCallback((next: boolean) => {
    clearTimeout(timer.current);
    if (next) setMounted(true);
    setOpen(next);
    if (!next) {
      const reducedMotion = window.matchMedia?.(
        "(prefers-reduced-motion: reduce)",
      ).matches;
      if (reducedMotion) setMounted(false);
      else timer.current = setTimeout(() => setMounted(false), duration);
    }
  }, []);
  return [open, setPanel, mounted];
}
