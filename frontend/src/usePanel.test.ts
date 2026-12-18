import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { usePanel } from "./usePanel";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});
it("keeps a closing panel mounted, and cancels its removal if reopened", () => {
  vi.useFakeTimers();
  const { result } = renderHook(() => usePanel(true));
  act(() => result.current[1](false));
  expect(result.current[0]).toBe(false);
  expect(result.current[2]).toBe(true);
  act(() => vi.advanceTimersByTime(200));
  act(() => result.current[1](true));
  act(() => vi.advanceTimersByTime(500));
  expect(result.current[0]).toBe(true);
  expect(result.current[2]).toBe(true);
  act(() => result.current[1](false));
  act(() => vi.advanceTimersByTime(420));
  expect(result.current[2]).toBe(false);
});
it("removes a closing panel immediately when reduced motion is enabled", () => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  const { result } = renderHook(() => usePanel(true));
  act(() => result.current[1](false));
  expect(result.current[2]).toBe(false);
});
