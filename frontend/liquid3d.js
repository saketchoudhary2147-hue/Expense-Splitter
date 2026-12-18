(function () {
  const canvas = document.getElementById("liquid3dCanvas");
  if (!canvas) return;

  const gl =
    canvas.getContext("webgl", { alpha: true, antialias: false, powerPreference: "low-power" }) ||
    canvas.getContext("experimental-webgl", { alpha: true, antialias: false });

  if (!gl) {
    window.Liquid3D = { setTheme: function () {}, pulse: function () {} };
    return;
  }

  const VERT_SRC = `
    attribute vec2 a_pos;
    void main() {
      gl_Position = vec4(a_pos, 0.0, 1.0);
    }
  `;

  const FRAG_SRC = `
    precision highp float;
    uniform vec2 u_resolution;
    uniform float u_time;
    uniform vec2 u_pointer;
    uniform float u_scroll;
    uniform float u_theme;
    uniform float u_pulse;

    float waveHeight(vec2 p, float t) {
      float w1 = sin(p.x * 0.42 + t * 0.48) * cos(p.y * 0.36 - t * 0.38);
      float w2 = sin(p.x * 0.22 - p.y * 0.28 + t * 0.32) * 0.65;
      return (w1 + w2) * 0.24;
    }

    vec3 waveNormal(vec2 p, float t) {
      float e = 0.08;
      float hL = waveHeight(p - vec2(e, 0.0), t);
      float hR = waveHeight(p + vec2(e, 0.0), t);
      float hD = waveHeight(p - vec2(0.0, e), t);
      float hU = waveHeight(p + vec2(0.0, e), t);
      return normalize(vec3(hL - hR, 2.0 * e, hD - hU));
    }

    vec3 envSky(vec3 rd, float isLight, vec2 pointer, float pulse) {
      float h = clamp(rd.y * 0.55 + 0.45, 0.0, 1.0);
      vec3 darkLow = vec3(0.032, 0.052, 0.095);
      vec3 darkHigh = vec3(0.055, 0.105, 0.185);
      vec3 lightLow = vec3(0.84, 0.90, 0.96);
      vec3 lightHigh = vec3(0.94, 0.97, 0.99);

      vec3 darkSky = mix(darkLow, darkHigh, pow(h, 0.9));
      vec3 lightSky = mix(lightLow, lightHigh, pow(h, 0.9));
      vec3 base = mix(darkSky, lightSky, isLight);

      vec3 lightDir = normalize(vec3(pointer.x * 0.45 + 0.25, 0.28 - pointer.y * 0.15, -0.9));
      float glow = pow(max(dot(rd, lightDir), 0.0), 6.0);
      vec3 accent = mix(vec3(0.05, 0.40, 0.42), vec3(0.60, 0.88, 0.92), isLight);
      return base + accent * glow * (0.34 + 0.28 * pulse);
    }

    void main() {
      vec2 uv = (gl_FragCoord.xy - 0.5 * u_resolution) / min(u_resolution.x, u_resolution.y);
      float t = u_time;

      vec3 ro = vec3(u_pointer.x * 0.36, 0.55 - u_pointer.y * 0.20 - u_scroll * 0.28, 4.6);
      vec3 forward = normalize(vec3(-u_pointer.x * 0.10, -0.14 + u_pointer.y * 0.08, -1.0));
      vec3 right = normalize(cross(forward, vec3(0.0, 1.0, 0.0)));
      vec3 up = cross(right, forward);
      vec3 rd = normalize(forward * 1.55 + right * uv.x + up * uv.y);

      vec3 sky = envSky(rd, u_theme, u_pointer, u_pulse);
      vec3 col = sky;

      // Clean 3D Liquid Silk Wave Surface (zero bubbles)
      if (rd.y < -0.01) {
        float tPlane = (-1.15 - ro.y) / rd.y;
        if (tPlane > 0.1 && tPlane < 28.0) {
          vec3 p = ro + rd * tPlane;
          float h = waveHeight(p.xz, t);
          tPlane = (-1.15 + h - ro.y) / rd.y;
          p = ro + rd * tPlane;

          vec3 wn = waveNormal(p.xz, t);
          vec3 refl = reflect(rd, wn);
          vec3 reflCol = envSky(refl, u_theme, u_pointer, u_pulse);

          float fres = pow(1.0 - max(dot(wn, -rd), 0.0), 3.2);
          float crest = smoothstep(0.08, 0.36, h);
          vec3 silkTint = mix(vec3(0.05, 0.38, 0.42), vec3(0.48, 0.82, 0.86), u_theme);

          vec3 waterCol = mix(sky * 0.90, reflCol, 0.48 + 0.38 * fres);
          waterCol += silkTint * crest * (0.20 + 0.32 * u_pulse);

          float fog = exp(-0.105 * tPlane);
          col = mix(sky, waterCol, fog);
        }
      }

      // Soft horizon atmospheric blend
      float vig = smoothstep(1.45, 0.25, length(uv));
      col = mix(col * mix(0.88, 0.96, u_theme), col, vig);

      gl_FragColor = vec4(col, 1.0);
    }
  `;

  function compile(type, src) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, src);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
      gl.deleteShader(shader);
      return null;
    }
    return shader;
  }

  const vs = compile(gl.VERTEX_SHADER, VERT_SRC);
  const fs = compile(gl.FRAGMENT_SHADER, FRAG_SRC);
  if (!vs || !fs) {
    window.Liquid3D = { setTheme: function () {}, pulse: function () {} };
    return;
  }

  const program = gl.createProgram();
  gl.attachShader(program, vs);
  gl.attachShader(program, fs);
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    window.Liquid3D = { setTheme: function () {}, pulse: function () {} };
    return;
  }

  gl.useProgram(program);
  const buf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.bufferData(
    gl.ARRAY_BUFFER,
    new Float32Array([-1, -1, 1, -1, -1, 1, -1, 1, 1, -1, 1, 1]),
    gl.STATIC_DRAW
  );

  const posLoc = gl.getAttribLocation(program, "a_pos");
  gl.enableVertexAttribArray(posLoc);
  gl.vertexAttribPointer(posLoc, 2, gl.FLOAT, false, 0, 0);

  const uRes = gl.getUniformLocation(program, "u_resolution");
  const uTime = gl.getUniformLocation(program, "u_time");
  const uPointer = gl.getUniformLocation(program, "u_pointer");
  const uScroll = gl.getUniformLocation(program, "u_scroll");
  const uTheme = gl.getUniformLocation(program, "u_theme");
  const uPulse = gl.getUniformLocation(program, "u_pulse");

  let targetX = 0;
  let targetY = 0;
  let curX = 0;
  let curY = 0;
  let curScroll = 0;
  let targetTheme = document.documentElement.getAttribute("data-theme") === "light" ? 1.0 : 0.0;
  let curTheme = targetTheme;
  let pulseVal = 0.0;

  function resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 1.25);
    const w = Math.max(1, Math.floor(window.innerWidth * dpr));
    const h = Math.max(1, Math.floor(window.innerHeight * dpr));
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
      gl.viewport(0, 0, w, h);
    }
  }

  window.addEventListener("resize", resize, { passive: true });
  window.addEventListener(
    "pointermove",
    function (e) {
      targetX = (e.clientX / Math.max(1, window.innerWidth) - 0.5) * 2.0;
      targetY = (e.clientY / Math.max(1, window.innerHeight) - 0.5) * 2.0;
    },
    { passive: true }
  );

  resize();

  const reduceMotion =
    window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const startMs = performance.now();
  let rafId = null;

  function renderFrame(now) {
    curX += (targetX - curX) * 0.06;
    curY += (targetY - curY) * 0.06;
    const scrollTarget = Math.min(1.5, (window.scrollY || 0) / 600);
    curScroll += (scrollTarget - curScroll) * 0.08;
    curTheme += (targetTheme - curTheme) * 0.1;
    pulseVal *= 0.94;

    const elapsed = reduceMotion ? 1.2 : (now - startMs) * 0.001;
    gl.uniform2f(uRes, canvas.width, canvas.height);
    gl.uniform1f(uTime, elapsed);
    gl.uniform2f(uPointer, curX, curY);
    gl.uniform1f(uScroll, curScroll);
    gl.uniform1f(uTheme, curTheme);
    gl.uniform1f(uPulse, pulseVal);
    gl.drawArrays(gl.TRIANGLES, 0, 6);

    if (!reduceMotion && !document.hidden) {
      rafId = requestAnimationFrame(renderFrame);
    } else {
      rafId = null;
    }
  }

  document.addEventListener("visibilitychange", function () {
    if (!document.hidden && !reduceMotion && rafId === null) {
      rafId = requestAnimationFrame(renderFrame);
    }
  });

  rafId = requestAnimationFrame(renderFrame);

  window.Liquid3D = {
    setTheme: function (theme) {
      targetTheme = theme === "light" ? 1.0 : 0.0;
      if (reduceMotion && rafId === null) {
        requestAnimationFrame(renderFrame);
      }
    },
    pulse: function () {
      pulseVal = 1.0;
    },
  };
})();
