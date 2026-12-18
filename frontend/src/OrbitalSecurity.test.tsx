import { cleanup, render } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import OrbitalSecurity from "./OrbitalSecurity";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("renders a still frame for reduced motion and cleans up listeners", () => {
  const colors: string[] = [];
  const context = {
    fillStyle: "",
    clearRect: vi.fn(),
    fillText: vi.fn(() => colors.push(context.fillStyle)),
  };
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
    context as unknown as CanvasRenderingContext2D,
  );
  const remove = vi.fn();
  vi.stubGlobal(
    "matchMedia",
    vi.fn().mockReturnValue({
      matches: true,
      addEventListener: vi.fn(),
      removeEventListener: remove,
    }),
  );
  const request = vi.spyOn(window, "requestAnimationFrame");
  const { unmount } = render(<OrbitalSecurity />);
  expect(context.fillText).toHaveBeenCalled();
  expect(colors.some((color) => color.startsWith("rgba(225, 228, 230,"))).toBe(
    true,
  );
  const orbitAlphas = colors
    .filter((color) => color.startsWith("rgba(255, 64, 72,"))
    .map((color) => Number(color.match(/, ([\d.]+)\)$/)?.[1]));
  expect(Math.max(...orbitAlphas) - Math.min(...orbitAlphas)).toBeGreaterThan(
    0.2,
  );
  expect(request).not.toHaveBeenCalled();
  unmount();
  expect(remove).toHaveBeenCalledWith("change", expect.any(Function));
});

it("pauses animation when hidden and resumes when visible", () => {
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
    clearRect: vi.fn(),
    fillText: vi.fn(),
  } as unknown as CanvasRenderingContext2D);
  vi.stubGlobal(
    "matchMedia",
    vi.fn().mockReturnValue({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }),
  );
  let hidden = false;
  vi.spyOn(document, "hidden", "get").mockImplementation(() => hidden);
  const request = vi.spyOn(window, "requestAnimationFrame").mockReturnValue(42);
  const cancel = vi
    .spyOn(window, "cancelAnimationFrame")
    .mockImplementation(() => {});
  const { unmount } = render(<OrbitalSecurity />);
  expect(request).toHaveBeenCalledTimes(1);
  hidden = true;
  document.dispatchEvent(new Event("visibilitychange"));
  expect(cancel).toHaveBeenCalledWith(42);
  expect(request).toHaveBeenCalledTimes(1);
  hidden = false;
  document.dispatchEvent(new Event("visibilitychange"));
  expect(request).toHaveBeenCalledTimes(2);
  unmount();
  expect(cancel).toHaveBeenCalledWith(42);
});
