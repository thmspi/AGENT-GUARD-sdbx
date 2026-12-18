import { useEffect, useRef } from "react";

const vertex = `attribute vec2 position;
void main() { gl_Position = vec4(position, 0.0, 1.0); }`;

// A dark adaptation of the supplied watercolor field: warped, layered pigment pools.
const fragment = `precision mediump float;
uniform vec2 resolution;
uniform float time;
float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x),
             mix(hash(i + vec2(0.0, 1.0)), hash(i + 1.0), f.x), f.y);
}
void main() {
  vec2 uv = gl_FragCoord.xy / resolution;
  vec2 p = (uv - 0.5) * vec2(resolution.x / resolution.y, 1.0);
  float t = time * 0.14;
  vec2 warp = vec2(noise(p * 2.8 + vec2(t, 4.0)), noise(p * 2.8 + vec2(8.0, -t))) - 0.5;
  p += warp * 0.4;
  float cloud = noise(p * 4.0 + vec2(t, -t * 0.7));
  float detail = noise(p * 13.0 - t * 0.4);
  vec2 center = vec2(0.25 + 0.24 * sin(t * 0.8), 0.05 + 0.16 * cos(t * 0.65));
  vec2 shape = (p - center) * vec2(1.1, 1.8);
  float pool = exp(-dot(shape, shape) * 2.4);
  pool *= smoothstep(0.25, 0.8, cloud * 0.8 + detail * 0.2);
  float ash = noise(p * 3.0 + 19.0) * 0.012;
  vec3 color = vec3(0.035, 0.035, 0.04) + ash;
  color += vec3(0.24, 0.025, 0.03) * pool;
  gl_FragColor = vec4(color, 1.0);
}`;

export default function WatercolorBackground() {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const gl = canvas.getContext("webgl", {
      alpha: false,
      antialias: false,
      powerPreference: "low-power",
    });
    if (!gl) return;
    const program = gl.createProgram();
    const buffer = gl.createBuffer();
    if (!program || !buffer) return;
    const shaders: WebGLShader[] = [];
    for (const [kind, source] of [
      [gl.VERTEX_SHADER, vertex],
      [gl.FRAGMENT_SHADER, fragment],
    ] as const) {
      const shader = gl.createShader(kind);
      if (!shader) break;
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      shaders.push(shader);
      gl.attachShader(program, shader);
    }
    gl.linkProgram(program);
    if (
      shaders.length !== 2 ||
      !shaders.every((shader) =>
        gl.getShaderParameter(shader, gl.COMPILE_STATUS),
      ) ||
      !gl.getProgramParameter(program, gl.LINK_STATUS)
    ) {
      shaders.forEach((shader) => gl.deleteShader(shader));
      gl.deleteBuffer(buffer);
      gl.deleteProgram(program);
      return;
    }
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(
      gl.ARRAY_BUFFER,
      new Float32Array([-1, -1, 3, -1, -1, 3]),
      gl.STATIC_DRAW,
    );
    const position = gl.getAttribLocation(program, "position");
    gl.enableVertexAttribArray(position);
    gl.vertexAttribPointer(position, 2, gl.FLOAT, false, 0, 0);
    const resolution = gl.getUniformLocation(program, "resolution");
    const time = gl.getUniformLocation(program, "time");
    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let frame = 0;
    let last = 0;
    let elapsed = 0;
    let visible = true;
    let lost = false;
    const paint = () => {
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.uniform2f(resolution, canvas.width, canvas.height);
      gl.uniform1f(time, elapsed);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };
    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      const scale = Math.min(
        window.devicePixelRatio || 1,
        1.5,
        Math.sqrt(900000 / Math.max(1, rect.width * rect.height)),
      );
      canvas.width = Math.max(1, Math.round(rect.width * scale));
      canvas.height = Math.max(1, Math.round(rect.height * scale));
      if (!lost) paint();
    };
    const tick = (now: number) => {
      frame = requestAnimationFrame(tick);
      if (now - last < 1000 / 30) return;
      elapsed += Math.min((now - last) / 1000, 0.1);
      last = now;
      paint();
    };
    const sync = () => {
      if (frame) cancelAnimationFrame(frame);
      frame = 0;
      if (!document.hidden && visible && !motion.matches && !lost) {
        last = performance.now();
        frame = requestAnimationFrame(tick);
      }
    };
    const onLost = (event: Event) => {
      event.preventDefault();
      lost = true;
      sync();
    };
    const sizes =
      typeof ResizeObserver === "undefined" ? null : new ResizeObserver(resize);
    const seen =
      typeof IntersectionObserver === "undefined"
        ? null
        : new IntersectionObserver(([entry]) => {
            visible = entry.isIntersecting;
            sync();
          });
    sizes?.observe(canvas);
    seen?.observe(canvas);
    window.addEventListener("resize", resize);
    document.addEventListener("visibilitychange", sync);
    motion.addEventListener("change", sync);
    canvas.addEventListener("webglcontextlost", onLost);
    resize();
    sync();
    return () => {
      if (frame) cancelAnimationFrame(frame);
      sizes?.disconnect();
      seen?.disconnect();
      window.removeEventListener("resize", resize);
      document.removeEventListener("visibilitychange", sync);
      motion.removeEventListener("change", sync);
      canvas.removeEventListener("webglcontextlost", onLost);
      shaders.forEach((shader) => gl.deleteShader(shader));
      gl.deleteBuffer(buffer);
      gl.deleteProgram(program);
    };
  }, []);

  return (
    <canvas ref={ref} className="watercolor-background" aria-hidden="true" />
  );
}
