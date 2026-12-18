import { cleanup, render } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import WatercolorBackground from "./WatercolorBackground";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("keeps a decorative fallback when WebGL is unavailable", () => {
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  const { container } = render(<WatercolorBackground />);
  expect(container.querySelector("canvas")?.getAttribute("aria-hidden")).toBe(
    "true",
  );
});

const makeGl = () => ({
  createProgram: vi.fn(() => ({})),
  createBuffer: vi.fn(() => ({})),
  createShader: vi.fn(() => ({})),
  shaderSource: vi.fn(),
  compileShader: vi.fn(),
  attachShader: vi.fn(),
  linkProgram: vi.fn(),
  getShaderParameter: vi.fn(() => true),
  getProgramParameter: vi.fn(() => true),
  useProgram: vi.fn(),
  bindBuffer: vi.fn(),
  bufferData: vi.fn(),
  getAttribLocation: vi.fn(() => 0),
  enableVertexAttribArray: vi.fn(),
  vertexAttribPointer: vi.fn(),
  getUniformLocation: vi.fn(),
  viewport: vi.fn(),
  uniform2f: vi.fn(),
  uniform1f: vi.fn(),
  drawArrays: vi.fn(),
  deleteShader: vi.fn(),
  deleteBuffer: vi.fn(),
  deleteProgram: vi.fn(),
});

it("paints one frame and does not animate when reduced motion is requested", () => {
  const gl = makeGl();
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
    gl as unknown as WebGLRenderingContext,
  );
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({
      matches: true,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
  const raf = vi.spyOn(window, "requestAnimationFrame");
  const { unmount } = render(<WatercolorBackground />);
  expect(gl.drawArrays).toHaveBeenCalled();
  expect(raf).not.toHaveBeenCalled();
  unmount();
  expect(gl.deleteProgram).toHaveBeenCalled();
});

it("advances the shader time when motion is enabled", () => {
  const gl = makeGl();
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
    gl as unknown as WebGLRenderingContext,
  );
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
  let tick: FrameRequestCallback | undefined;
  vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
    tick = callback;
    return 1;
  });
  vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});
  vi.spyOn(performance, "now").mockReturnValue(0);
  render(<WatercolorBackground />);
  tick?.(50);
  expect(gl.uniform1f).toHaveBeenLastCalledWith(undefined, 0.05);
});
