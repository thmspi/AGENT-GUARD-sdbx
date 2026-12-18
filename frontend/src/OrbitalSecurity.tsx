import { useEffect, useRef } from "react";

const outline: [number, number][] = [
  [0, 1.65],
  [0.5, 1.43],
  [1.35, 1.22],
  [1.32, 0.45],
  [1.18, -0.25],
  [0.9, -0.85],
  [0.48, -1.32],
  [0, -1.68],
  [-0.48, -1.32],
  [-0.9, -0.85],
  [-1.18, -0.25],
  [-1.32, 0.45],
  [-1.35, 1.22],
  [-0.5, 1.43],
];

function makeMesh() {
  const mesh: { x: number; y: number; z: number; edge: number }[] = [];
  for (let y = -1.7; y <= 1.7; y += 0.025) {
    for (let x = -1.4; x <= 1.4; x += 0.025) {
      let inside = false;
      let edge = Infinity;
      for (let i = 0, j = outline.length - 1; i < outline.length; j = i++) {
        const a = outline[j],
          b = outline[i];
        if (
          a[1] > y !== b[1] > y &&
          x < ((b[0] - a[0]) * (y - a[1])) / (b[1] - a[1]) + a[0]
        )
          inside = !inside;
        const dx = b[0] - a[0],
          dy = b[1] - a[1];
        const t = Math.max(
          0,
          Math.min(
            1,
            ((x - a[0]) * dx + (y - a[1]) * dy) / (dx * dx + dy * dy),
          ),
        );
        edge = Math.min(edge, Math.hypot(x - a[0] - t * dx, y - a[1] - t * dy));
      }
      if (inside)
        mesh.push({
          x,
          y,
          edge,
          z: 0.16 + 0.16 * (1 - (x / 1.4) ** 2) - Math.max(0, 0.1 - edge),
        });
    }
  }
  return mesh;
}

const mesh = makeMesh();
const W = 116,
  H = 76;

export default function OrbitalSecurity() {
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const cv = canvas.current;
    const ctx = cv?.getContext("2d");
    if (!cv || !ctx) return;
    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let animationId = 0;
    let time = 0;
    let lastFrame = 0;

    function draw() {
      if (!ctx || !cv) return;
      const angle = (Math.sin(time * 0.8) * 5 * Math.PI) / 180;
      const c = Math.cos(angle),
        s = Math.sin(angle);
      const chars = Array<string>(W * H).fill(" ");
      const depth = new Float32Array(W * H).fill(-1e6);
      const tones = new Float32Array(W * H);
      const orbitPixels = new Uint8Array(W * H);
      function plot(
        x: number,
        y: number,
        z: number,
        ch: string,
        tone: number,
        isOrbit = false,
      ) {
        const p = 7 / (7 - z);
        const u = Math.round(W / 2 + x * 17.1 * p),
          v = Math.round(H / 2 - y * 12.8 * p);
        if (u < 0 || u >= W || v < 0 || v >= H) return;
        const i = u + v * W;
        if (z > depth[i]) {
          depth[i] = z;
          chars[i] = ch;
          tones[i] = tone;
          orbitPixels[i] = Number(isOrbit);
        }
      }
      for (const point of mesh) {
        const { x, y, edge } = point;
        let { z } = point;
        const sparkle =
          Math.sqrt(Math.abs(x) / 0.66) + Math.sqrt(Math.abs(y) / 0.76) < 1;
        let ch: string, tone: number;
        if (sparkle) {
          ch = "@";
          tone = 1;
          z += 0.055;
        } else if (edge < 0.055) {
          ch = "@";
          tone = 0.92;
        } else if (edge < 0.13) {
          ch = x < 0 ? "#" : "=";
          tone = 0.83;
        } else if (edge < 0.19) {
          ch = ":";
          tone = 0.65;
        } else {
          ch = x < -0.5 ? ":" : ".";
          tone = 0.27;
        }
        plot(x * c + z * s, y, -x * s + z * c, ch, tone);
      }
      for (let i = 0; i < 3; i++) {
        const a = [0.58, -0.72, 1.1][i],
          b = [0.1, 0.75, -0.8][i] + time * 0.22 * (i % 2 ? -1 : 1),
          r = [2.05, 2.28, 2.48][i];
        function orbit(t: number, ch: string, lum: number) {
          const x = r * Math.cos(t),
            y = r * Math.sin(t) * Math.sin(a),
            z = r * Math.sin(t) * Math.cos(a);
          const depthFade = 0.6 + 0.4 * ((z / (r * Math.cos(a)) + 1) / 2);
          plot(
            x * Math.cos(b) - y * Math.sin(b),
            x * Math.sin(b) + y * Math.cos(b),
            z,
            ch,
            lum * depthFade,
            true,
          );
        }
        const head = time * (1.3 + i * 0.35) + i * ((Math.PI * 2) / 3);
        for (let distance = 2.4; distance > 0; distance -= 0.019) {
          const fade = (1 - distance / 2.4) ** 2;
          if (fade < 0.015) continue;
          orbit(head - distance, distance < 0.15 ? "*" : ".", fade);
        }
        orbit(head, "@", 1);
      }
      ctx.clearRect(0, 0, cv.width, cv.height);
      ctx.font = "12px monospace";
      ctx.textBaseline = "top";
      for (let j = 0; j < H; j++)
        for (let i = 0; i < W; i++) {
          const k = j * W + i;
          if (chars[k] === " ") continue;
          ctx.fillStyle = orbitPixels[k]
            ? `rgba(255, 64, 72, ${tones[k]})`
            : `rgba(225, 228, 230, ${tones[k]})`;
          ctx.shadowColor =
            orbitPixels[k] && tones[k] > 0.35 ? "#ff2838" : "transparent";
          ctx.shadowBlur = orbitPixels[k] && tones[k] > 0.35 ? 5 : 0;
          ctx.fillText(chars[k], 18 + i * 7.2, j * 10);
        }
    }
    function frame(timestamp: number) {
      if (lastFrame) time += Math.min(timestamp - lastFrame, 50) * 0.0007;
      lastFrame = timestamp;
      draw();
      animationId = requestAnimationFrame(frame);
    }
    function sync() {
      cancelAnimationFrame(animationId);
      lastFrame = 0;
      if (document.hidden) return;
      if (motion.matches) draw();
      else animationId = requestAnimationFrame(frame);
    }
    sync();
    motion.addEventListener("change", sync);
    document.addEventListener("visibilitychange", sync);
    return () => {
      cancelAnimationFrame(animationId);
      motion.removeEventListener("change", sync);
      document.removeEventListener("visibilitychange", sync);
    };
  }, []);

  return (
    <canvas
      ref={canvas}
      width={854}
      height={760}
      className="orbital-art"
      aria-hidden="true"
    />
  );
}
