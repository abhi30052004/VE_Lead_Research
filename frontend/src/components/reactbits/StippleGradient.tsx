import React, { useEffect, useRef } from "react";

interface StippleGradientProps {
  topLeftColor?: string;
  bottomRightColor?: string;
  backgroundColor?: string;
  levels?: number;
  pixelSize?: number;
  warp?: number;
  speed?: number;
  interactive?: boolean;
  className?: string;
}

const VERT_SRC = `
  attribute vec2 a_pos;
  void main() {
    gl_Position = vec4(a_pos, 0.0, 1.0);
  }
`;

const FRAG_SRC = `
  precision highp float;
  uniform vec2 u_res;
  uniform float u_time;
  uniform vec2 u_mouse;
  uniform vec3 u_topLeft;
  uniform vec3 u_bottomRight;
  uniform vec3 u_bg;
  uniform float u_levels;
  uniform float u_pixelSize;
  uniform float u_warp;

  float interleavedNoise(vec2 p) {
    vec3 magic = vec3(0.06711056, 0.00583715, 52.9829189);
    return fract(magic.z * fract(dot(p, magic.xy)));
  }

  float wave(vec2 p, float t) {
    float v = sin(p.x * 1.4 + t * 0.55) * cos(p.y * 1.2 - t * 0.42);
    v += 0.5 * sin((p.x + p.y) * 2.1 - t * 0.35);
    v += 0.25 * cos((p.x - p.y) * 3.1 + t * 0.5);
    return v * 0.5 + 0.5;
  }

  void main() {
    vec2 cell = floor(gl_FragCoord.xy / max(u_pixelSize, 1.0));
    vec2 uv = (cell * max(u_pixelSize, 1.0)) / u_res;

    vec2 p = uv * 1.2 - 0.1;
    p += (u_mouse - 0.5) * 0.18;
    float w1 = wave(p, u_time);
    float w2 = wave(p + vec2(w1 * u_warp * 0.65, -w1 * u_warp * 0.45), u_time * 0.85);

    float diag = clamp(1.0 - uv.x * 0.55 - (1.0 - uv.y) * 0.55 + (w2 - 0.5) * 0.75, 0.0, 1.0);
    float bgMix = smoothstep(0.12, 0.95, diag);

    vec3 grad = mix(u_bottomRight, u_topLeft, clamp(1.0 - uv.x * 0.5 + (1.0 - uv.y) * 0.35 + (w1 - 0.5) * 0.45, 0.0, 1.0));
    vec3 col = mix(u_bg, grad, bgMix);

    float n = interleavedNoise(cell) - 0.5;
    float lv = max(u_levels, 2.0);
    vec3 dithered = floor(col * lv + n + 0.5) / lv;
    gl_FragColor = vec4(clamp(dithered, 0.0, 1.0), 1.0);
  }
`;

function hexToRgb01(hex: string): [number, number, number] {
  const clean = hex.replace("#", "").trim();
  const full = clean.length === 3 ? clean.split("").map((c) => c + c).join("") : clean;
  const num = Number.parseInt(full, 16);
  if (Number.isNaN(num)) return [0.22, 0.74, 0.97];
  return [((num >> 16) & 255) / 255, ((num >> 8) & 255) / 255, (num & 255) / 255];
}

export const StippleGradient: React.FC<StippleGradientProps> = ({
  topLeftColor = "#38BDF8",
  bottomRightColor = "#1E40AF",
  backgroundColor = "#0A0A0A",
  levels = 5,
  pixelSize = 1.0,
  warp = 0.8,
  speed = 0.5,
  interactive = true,
  className = "",
}) => {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const isTestEnv =
      (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent)) ||
      import.meta.env.MODE === "test";
    const canvas = canvasRef.current;
    if (isTestEnv || !canvas) return;

    const gl = canvas.getContext("webgl", { antialias: false, powerPreference: "low-power" });
    if (!gl) return;

    const compile = (type: number, src: string) => {
      const sh = gl.createShader(type);
      if (!sh) return null;
      gl.shaderSource(sh, src);
      gl.compileShader(sh);
      return gl.getShaderParameter(sh, gl.COMPILE_STATUS) ? sh : null;
    };

    const vs = compile(gl.VERTEX_SHADER, VERT_SRC);
    const fs = compile(gl.FRAGMENT_SHADER, FRAG_SRC);
    if (!vs || !fs) return;

    const prog = gl.createProgram();
    if (!prog) return;
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return;

    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);

    const posLoc = gl.getAttribLocation(prog, "a_pos");
    gl.enableVertexAttribArray(posLoc);
    gl.vertexAttribPointer(posLoc, 2, gl.FLOAT, false, 0, 0);

    const uRes = gl.getUniformLocation(prog, "u_res");
    const uTime = gl.getUniformLocation(prog, "u_time");
    const uMouse = gl.getUniformLocation(prog, "u_mouse");
    const uTopLeft = gl.getUniformLocation(prog, "u_topLeft");
    const uBottomRight = gl.getUniformLocation(prog, "u_bottomRight");
    const uBg = gl.getUniformLocation(prog, "u_bg");
    const uLevels = gl.getUniformLocation(prog, "u_levels");
    const uPixelSize = gl.getUniformLocation(prog, "u_pixelSize");
    const uWarp = gl.getUniformLocation(prog, "u_warp");

    const mouse = { x: 0.5, y: 0.5, tx: 0.5, ty: 0.5 };
    const onMove = (e: MouseEvent) => {
      if (!interactive) return;
      mouse.tx = e.clientX / Math.max(window.innerWidth, 1);
      mouse.ty = 1.0 - e.clientY / Math.max(window.innerHeight, 1);
    };
    window.addEventListener("mousemove", onMove, { passive: true });

    const resize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.max(1, Math.floor(canvas.clientWidth * dpr));
      canvas.height = Math.max(1, Math.floor(canvas.clientHeight * dpr));
      gl.viewport(0, 0, canvas.width, canvas.height);
    };
    resize();
    window.addEventListener("resize", resize);

    const reducedMotion =
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    let rafId = 0;
    const t0 = performance.now();
    const tl = hexToRgb01(topLeftColor);
    const br = hexToRgb01(bottomRightColor);
    const bg = hexToRgb01(backgroundColor);

    const render = (now: number) => {
      mouse.x += (mouse.tx - mouse.x) * 0.05;
      mouse.y += (mouse.ty - mouse.y) * 0.05;

      gl.useProgram(prog);
      gl.uniform2f(uRes, canvas.width, canvas.height);
      gl.uniform1f(uTime, reducedMotion ? 0 : ((now - t0) / 1000) * speed);
      gl.uniform2f(uMouse, mouse.x, mouse.y);
      gl.uniform3f(uTopLeft, tl[0], tl[1], tl[2]);
      gl.uniform3f(uBottomRight, br[0], br[1], br[2]);
      gl.uniform3f(uBg, bg[0], bg[1], bg[2]);
      gl.uniform1f(uLevels, levels);
      gl.uniform1f(uPixelSize, pixelSize * (Math.min(window.devicePixelRatio || 1, 2)));
      gl.uniform1f(uWarp, warp);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

      if (!reducedMotion) {
        rafId = requestAnimationFrame(render);
      }
    };

    rafId = requestAnimationFrame(render);
    return () => {
      cancelAnimationFrame(rafId);
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("resize", resize);
    };
  }, [topLeftColor, bottomRightColor, backgroundColor, levels, pixelSize, warp, speed, interactive]);

  return (
    <div
      aria-hidden="true"
      className={`pointer-events-none absolute inset-0 overflow-hidden ${className}`}
      style={{
        background: `radial-gradient(circle at 18% 20%, ${topLeftColor}33, transparent 55%), radial-gradient(circle at 82% 85%, ${bottomRightColor}66, transparent 60%), ${backgroundColor}`,
      }}
    >
      <canvas ref={canvasRef} className="h-full w-full block" />
    </div>
  );
};
