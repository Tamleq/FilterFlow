const API = "/api/v1";

const DEFAULT_FILTER = {
  exposure: 0,
  contrast: 0,
  highlights: 0,
  shadows: 0,
  whites: 0,
  blacks: 0,
  temperature: 0,
  tint: 0,
  saturation: 0,
  vibrance: 0,
  clarity: 0,
  dehaze: 0,
  sharpen: 0,
  fade: 0,
  grain: 0,
  vignette: 0,
};

const CURVE_SLIDERS = [
  ["curve_blacks", "黑色色阶"],
  ["curve_shadows", "阴影色阶"],
  ["curve_midtones", "中间调"],
  ["curve_highlights", "高光色阶"],
  ["curve_whites", "白色色阶"],
];

const HSL_BANDS = [
  ["red", "红色", "#e45b5b"],
  ["orange", "橙色", "#eb9148"],
  ["yellow", "黄色", "#d8bd3f"],
  ["green", "绿色", "#4eaa72"],
  ["aqua", "青色", "#3caeb1"],
  ["blue", "蓝色", "#4e7fd1"],
  ["purple", "紫色", "#8d67c5"],
  ["magenta", "洋红", "#c85a9d"],
];

for (const [key] of CURVE_SLIDERS) DEFAULT_FILTER[key] = 0;
for (const [band] of HSL_BANDS) {
  DEFAULT_FILTER[`hsl_${band}_hue`] = 0;
  DEFAULT_FILTER[`hsl_${band}_saturation`] = 0;
  DEFAULT_FILTER[`hsl_${band}_luminance`] = 0;
}

const BASIC_SLIDERS = [
  ["exposure", "曝光"],
  ["contrast", "对比度"],
  ["highlights", "高光"],
  ["shadows", "阴影"],
  ["temperature", "色温"],
  ["tint", "色调"],
  ["saturation", "饱和度"],
  ["vibrance", "自然饱和"],
  ["clarity", "清晰度"],
  ["fade", "褪色"],
  ["grain", "颗粒"],
  ["vignette", "暗角"],
];

const makeHslSliders = (component) => HSL_BANDS.map(([band, label, color]) => [
  `hsl_${band}_${component}`,
  label,
  color,
]);

const SLIDER_GROUPS = {
  curve: { label: "曲线", sliders: CURVE_SLIDERS },
  hue: { label: "色相", sliders: makeHslSliders("hue") },
  saturation: { label: "饱和", sliders: makeHslSliders("saturation") },
  luminance: { label: "明度", sliders: makeHslSliders("luminance") },
  basic: { label: "基础", sliders: BASIC_SLIDERS },
};

const SLIDERS = Object.values(SLIDER_GROUPS).flatMap((group) => group.sliders);

const state = {
  projectId: null,
  image: null,
  filter: { ...DEFAULT_FILTER },
  versions: [],
  messages: [],
  analysis: null,
  candidates: [],
  showOriginal: false,
  sourceImage: null,
  renderQueued: false,
  llm: null,
  paramGroup: "curve",
  activeNav: "image",
};

const $ = (id) => document.getElementById(id);

const el = {
  apiStatus: $("apiStatus"),
  homeView: $("homeView"),
  myView: $("myView"),
  editorView: $("editorView"),
  myNavButton: $("myNavButton"),
  newNavButton: $("newNavButton"),
  imageNavButton: $("imageNavButton"),
  myNewButton: $("myNewButton"),
  projectList: $("projectList"),
  dropZone: $("dropZone"),
  uploadButton: $("uploadButton"),
  fileInput: $("fileInput"),
  useDemoButton: $("useDemoButton"),
  projectName: $("projectName"),
  imageMeta: $("imageMeta"),
  previewCanvas: $("previewCanvas"),
  renderBadge: $("renderBadge"),
  versionCount: $("versionCount"),
  versionList: $("versionList"),
  messageList: $("messageList"),
  chatStatus: $("chatStatus"),
  chatForm: $("chatForm"),
  chatInput: $("chatInput"),
  sliderList: $("sliderList"),
  paramTabs: $("paramTabs"),
  parameterGraph: $("parameterGraph"),
  sceneType: $("sceneType"),
  sceneGrid: $("sceneGrid"),
  candidateList: $("candidateList"),
  undoButton: $("undoButton"),
  redoButton: $("redoButton"),
  resetButton: $("resetButton"),
  newImageButton: $("newImageButton"),
  effectMode: $("effectMode"),
  originalMode: $("originalMode"),
  formatSelect: $("formatSelect"),
  qualityInput: $("qualityInput"),
  exportButton: $("exportButton"),
  exportStatus: $("exportStatus"),
  downloadLink: $("downloadLink"),
  toast: $("toast"),
};

async function api(path, options = {}) {
  const response = await fetch(`${API}${path}`, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const payload = await response.json();
  if (!response.ok) {
    throw new Error(payload.detail || payload.error || "请求失败");
  }
  return payload;
}

function toast(message) {
  el.toast.textContent = message;
  el.toast.classList.remove("hidden");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => el.toast.classList.add("hidden"), 2400);
}

function clamp(value, low = -1, high = 1) {
  const number = Number(value);
  if (Number.isNaN(number)) return 0;
  return Math.max(low, Math.min(high, number));
}

function fileToDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}

async function boot() {
  try {
    const health = await api("/health");
    state.llm = health.llm;
    const modelLabel = state.llm?.enabled
      ? `${state.llm.provider} · ${state.llm.model}`
      : state.llm?.provider === "local"
        ? "本地规则"
        : "模型未配置";
    el.apiStatus.textContent = `API 已连接 · ${modelLabel}`;
    el.apiStatus.classList.add("ok");
  } catch {
    el.apiStatus.textContent = "API 未连接";
  }
  renderSliders();
  if (window.location.hash === "#my") {
    showMyProjects();
  }
}

async function uploadAndCreate(file, projectName = "AI 照片滤镜") {
  if (!file || !file.type.startsWith("image/")) {
    toast("请选择图片文件");
    return;
  }
  toast("正在上传图片");
  const dataUrl = await fileToDataUrl(file);
  const image = await api("/images", {
    method: "POST",
    body: JSON.stringify({ filename: file.name, content_type: file.type, data_url: dataUrl }),
  });
  const project = await api("/projects", {
    method: "POST",
    body: JSON.stringify({ name: projectName, image_id: image.id }),
  });
  await enterProject(project.project, image, "项目已创建");
  analyzeCurrentProject();
}

async function enterProject(project, image, message = "项目已打开") {
  state.projectId = project.id;
  state.image = image || project.image;
  state.filter = { ...DEFAULT_FILTER, ...project.current_filter };
  state.versions = project.versions || [];
  state.messages = project.messages || [];
  state.analysis = project.analysis;
  state.candidates = project.candidates || [];
  state.showOriginal = false;

  el.homeView.classList.add("hidden");
  el.myView.classList.add("hidden");
  el.editorView.classList.remove("hidden");
  setActiveNav("image");
  window.location.hash = "editor";
  el.projectName.textContent = project.name || "编辑项目";
  el.imageMeta.textContent = `${state.image.width} × ${state.image.height}`;

  await loadSourceImage(state.image.url);
  renderAll();
  toast(message);
}

function setActiveNav(name) {
  state.activeNav = name;
  const buttons = {
    my: el.myNavButton,
    new: el.newNavButton,
    image: el.imageNavButton,
  };
  Object.entries(buttons).forEach(([key, button]) => button.classList.toggle("active", key === name));
}

function showHome(nav = "image") {
  el.editorView.classList.add("hidden");
  el.myView.classList.add("hidden");
  el.homeView.classList.remove("hidden");
  setActiveNav(nav);
  window.location.hash = nav;
  if (nav === "new") {
    requestAnimationFrame(() => el.uploadButton.focus());
  }
}

async function showMyProjects() {
  el.homeView.classList.add("hidden");
  el.editorView.classList.add("hidden");
  el.myView.classList.remove("hidden");
  setActiveNav("my");
  window.location.hash = "my";
  el.projectList.innerHTML = `<div class="project-empty"><b>正在读取项目</b><small>请稍候</small></div>`;
  try {
    const result = await api("/projects");
    renderProjectList(result.projects || []);
  } catch (error) {
    el.projectList.innerHTML = `<div class="project-empty"><b>项目读取失败</b><small>${escapeHtml(error.message)}</small></div>`;
  }
}

function renderProjectList(projects) {
  if (!projects.length) {
    el.projectList.innerHTML = `<div class="project-empty"><b>还没有项目</b><small>从“新的”上传第一张图片</small></div>`;
    return;
  }
  el.projectList.innerHTML = projects.map((project) => {
    const updated = new Intl.DateTimeFormat("zh-CN", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })
      .format(new Date(project.updated_at));
    return `<button class="project-item" data-project-id="${escapeHtml(project.id)}">
      <img src="${escapeHtml(project.image.url)}" alt="" />
      <span class="project-info"><b>${escapeHtml(project.name)}</b><small>${project.version_count} 个版本 · ${updated}</small></span>
      <span class="project-arrow" aria-hidden="true">›</span>
    </button>`;
  }).join("");
}

async function openProject(projectId) {
  try {
    const result = await api(`/projects/${projectId}`);
    await enterProject(result.project, result.project.image);
  } catch (error) {
    toast(error.message);
  }
}

function loadSourceImage(url) {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.crossOrigin = "anonymous";
    image.onload = () => {
      state.sourceImage = image;
      resolve();
    };
    image.onerror = reject;
    image.src = `${url}?t=${Date.now()}`;
  });
}

async function analyzeCurrentProject() {
  if (!state.projectId) return;
  try {
    const result = await api(`/projects/${state.projectId}/analyze`, {
      method: "POST",
      body: JSON.stringify({ usage_context: "social_post", generate_candidates: true }),
    });
    state.analysis = result.analysis;
    state.candidates = result.candidates || [];
    renderScene();
  } catch (error) {
    toast(error.message);
  }
}

function renderAll() {
  renderVersions();
  renderMessages();
  renderScene();
  renderSliders();
  queueRender();
}

function renderVersions() {
  el.versionCount.textContent = String(state.versions.length);
  const activeNumber = state.versions.length ? state.versions[state.versions.length - 1].version_number : 0;
  el.versionList.innerHTML = state.versions
    .map((version) => {
      const active = version.parameters && shallowEqual(version.parameters, state.filter);
      return `<button class="version-item ${active ? "active" : ""}" data-version="${version.version_number}">
        <b>V${version.version_number} · ${escapeHtml(version.source)}</b>
        <small>${escapeHtml(version.summary || "参数版本")}</small>
      </button>`;
    })
    .join("");
  if (!state.versions.length && activeNumber === 0) {
    el.versionList.innerHTML = `<div class="version-item"><b>暂无版本</b><small>上传图片后自动创建</small></div>`;
  }
}

function shallowEqual(a, b) {
  return Object.keys(DEFAULT_FILTER).every((key) => Math.abs((a[key] || 0) - (b[key] || 0)) < 0.0001);
}

function renderMessages() {
  el.messageList.innerHTML = state.messages
    .map((message) => `<div class="message ${message.role === "user" ? "user" : ""}">${escapeHtml(message.content)}</div>`)
    .join("");
  el.messageList.scrollTop = el.messageList.scrollHeight;
}

function renderScene() {
  if (!state.analysis) {
    el.sceneType.textContent = "待分析";
    el.sceneGrid.innerHTML = `<div class="scene-card"><small>状态</small><b>等待图片</b></div>`;
    el.candidateList.innerHTML = "";
    return;
  }
  const qa = state.analysis.quality_analysis || {};
  el.sceneType.textContent = labelValue(state.analysis.content_type);
  el.sceneGrid.innerHTML = [
    ["内容", state.analysis.content_type],
    ["环境", state.analysis.environment],
    ["光照", state.analysis.lighting],
    ["白平衡", qa.white_balance],
  ]
    .map(([label, value]) => `<div class="scene-card"><small>${label}</small><b>${labelValue(value)}</b></div>`)
    .join("");
  el.candidateList.innerHTML = state.candidates
    .map(
      (candidate) => `<button class="candidate" data-candidate="${candidate.id}">
        <span><b>${escapeHtml(candidate.name)}</b><small>强度 ${Math.round(candidate.strength * 100)}%</small></span>
      </button>`,
    )
    .join("");
}

function renderSliders() {
  const group = SLIDER_GROUPS[state.paramGroup];
  el.paramTabs.querySelectorAll("button").forEach((button) => {
    button.classList.toggle("active", button.dataset.group === state.paramGroup);
  });
  el.sliderList.innerHTML = group.sliders.map(([key, label, color]) => {
    const value = state.filter[key] ?? 0;
    return `<label class="slider-control">
      <span class="slider-label"><span>${color ? `<i class="color-swatch" style="--swatch:${color}"></i>` : ""}${label}</span><span id="value-${key}">${formatValue(value)}</span></span>
      <input type="range" min="-1" max="1" step="0.01" value="${value}" data-param="${key}" />
    </label>`;
  }).join("");
  renderParameterGraph();
}

function updateSliderLabels() {
  for (const [key] of SLIDERS) {
    const valueNode = $(`value-${key}`);
    if (valueNode) valueNode.textContent = formatValue(state.filter[key] || 0);
    const input = el.sliderList.querySelector(`[data-param="${key}"]`);
    if (input && Number(input.value) !== state.filter[key]) input.value = state.filter[key];
  }
  renderParameterGraph();
}

function toneCurvePoints() {
  const x = [0, 0.08, 0.25, 0.5, 0.75, 0.92, 1];
  const values = CURVE_SLIDERS.map(([key]) => state.filter[key] || 0);
  const y = [0, ...x.slice(1, -1).map((base, index) => clamp(base + values[index] * 0.14, 0, 1)), 1];
  for (let index = 1; index < y.length; index += 1) y[index] = Math.max(y[index], y[index - 1] + 0.002);
  y[y.length - 1] = 1;
  return { x, y };
}

function renderParameterGraph() {
  const canvas = el.parameterGraph;
  if (!canvas) return;
  const rect = canvas.getBoundingClientRect();
  const width = Math.max(240, Math.round(rect.width || 280));
  const height = 108;
  const scale = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const ctx = canvas.getContext("2d");
  ctx.scale(scale, scale);
  ctx.clearRect(0, 0, width, height);
  ctx.strokeStyle = "#e5e9ee";
  ctx.lineWidth = 1;
  for (let index = 1; index < 4; index += 1) {
    const px = (width * index) / 4;
    const py = (height * index) / 4;
    ctx.beginPath(); ctx.moveTo(px, 0); ctx.lineTo(px, height); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(0, py); ctx.lineTo(width, py); ctx.stroke();
  }
  if (state.paramGroup === "curve") {
    const points = toneCurvePoints();
    ctx.strokeStyle = "#00a98f";
    ctx.lineWidth = 2;
    ctx.beginPath();
    points.x.forEach((value, index) => {
      const px = value * width;
      const py = (1 - points.y[index]) * height;
      if (index === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    });
    ctx.stroke();
    ctx.fillStyle = "#087e6b";
    points.x.slice(1, -1).forEach((value, index) => {
      ctx.beginPath();
      ctx.arc(value * width, (1 - points.y[index + 1]) * height, 3, 0, Math.PI * 2);
      ctx.fill();
    });
    return;
  }
  if (["hue", "saturation", "luminance"].includes(state.paramGroup)) {
    const component = state.paramGroup;
    ctx.lineWidth = 2;
    HSL_BANDS.forEach(([band, , color], index) => {
      const value = state.filter[`hsl_${band}_${component}`] || 0;
      const x = ((index + 0.5) / HSL_BANDS.length) * width;
      const middle = height / 2;
      ctx.strokeStyle = color;
      ctx.beginPath(); ctx.moveTo(x, middle); ctx.lineTo(x, middle - value * (height * 0.42)); ctx.stroke();
      ctx.fillStyle = color;
      ctx.beginPath(); ctx.arc(x, middle - value * (height * 0.42), 3, 0, Math.PI * 2); ctx.fill();
    });
  }
}

function queueRender() {
  if (state.renderQueued) return;
  state.renderQueued = true;
  requestAnimationFrame(() => {
    state.renderQueued = false;
    renderCanvas();
  });
}

function interpolateTone(value, points) {
  const normalized = clamp(value / 255, 0, 1);
  let index = 0;
  while (index < points.x.length - 2 && normalized > points.x[index + 1]) index += 1;
  const range = points.x[index + 1] - points.x[index] || 1;
  const amount = (normalized - points.x[index]) / range;
  return (points.y[index] + (points.y[index + 1] - points.y[index]) * amount) * 255;
}

function rgbToHslPixel(r, g, b) {
  const red = clamp(r, 0, 255) / 255;
  const green = clamp(g, 0, 255) / 255;
  const blue = clamp(b, 0, 255) / 255;
  const maximum = Math.max(red, green, blue);
  const minimum = Math.min(red, green, blue);
  const delta = maximum - minimum;
  const lightness = (maximum + minimum) / 2;
  let hue = 0;
  let saturation = 0;
  if (delta > 0.000001) {
    saturation = delta / Math.max(0.000001, 1 - Math.abs(2 * lightness - 1));
    if (maximum === red) hue = ((green - blue) / delta) % 6;
    else if (maximum === green) hue = (blue - red) / delta + 2;
    else hue = (red - green) / delta + 4;
    hue = ((hue / 6) % 1 + 1) % 1;
  }
  return [hue, saturation, lightness];
}

function hslToRgbPixel(hue, saturation, lightness) {
  const chroma = (1 - Math.abs(2 * lightness - 1)) * saturation;
  const sector = ((hue * 6) % 6 + 6) % 6;
  const second = chroma * (1 - Math.abs((sector % 2) - 1));
  let red = 0; let green = 0; let blue = 0;
  if (sector < 1) [red, green] = [chroma, second];
  else if (sector < 2) [red, green] = [second, chroma];
  else if (sector < 3) [green, blue] = [chroma, second];
  else if (sector < 4) [green, blue] = [second, chroma];
  else if (sector < 5) [red, blue] = [second, chroma];
  else [red, blue] = [chroma, second];
  const match = lightness - chroma / 2;
  return [(red + match) * 255, (green + match) * 255, (blue + match) * 255];
}

function applyHslPixel(r, g, b, params) {
  const [originalHue, originalSaturation, originalLightness] = rgbToHslPixel(r, g, b);
  const centers = [0, 30, 60, 120, 180, 240, 280, 320];
  const widths = [48, 38, 48, 72, 62, 68, 48, 52];
  const degrees = originalHue * 360;
  let weightSum = 0;
  let hueShift = 0;
  let saturationShift = 0;
  let luminanceShift = 0;
  HSL_BANDS.forEach(([band], index) => {
    const direct = Math.abs(degrees - centers[index]);
    const distance = Math.min(direct, 360 - direct);
    const weight = Math.max(0, 1 - distance / widths[index]);
    weightSum += weight;
    hueShift += weight * (params[`hsl_${band}_hue`] || 0);
    saturationShift += weight * (params[`hsl_${band}_saturation`] || 0);
    luminanceShift += weight * (params[`hsl_${band}_luminance`] || 0);
  });
  if (weightSum < 0.000001) return [r, g, b];
  const hue = ((originalHue + (hueShift / weightSum) * 0.1) % 1 + 1) % 1;
  const saturation = clamp(originalSaturation + (saturationShift / weightSum) * 0.42, 0, 1);
  const lightness = clamp(originalLightness + (luminanceShift / weightSum) * 0.28, 0, 1);
  return hslToRgbPixel(hue, saturation, lightness);
}

function renderCanvas() {
  if (!state.sourceImage) return;
  const canvas = el.previewCanvas;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  const maxSide = 1280;
  const scale = Math.min(1, maxSide / Math.max(state.sourceImage.naturalWidth, state.sourceImage.naturalHeight));
  const width = Math.max(1, Math.round(state.sourceImage.naturalWidth * scale));
  const height = Math.max(1, Math.round(state.sourceImage.naturalHeight * scale));
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
  ctx.drawImage(state.sourceImage, 0, 0, width, height);
  if (state.showOriginal) {
    el.renderBadge.textContent = "原图预览";
    return;
  }

  const imageData = ctx.getImageData(0, 0, width, height);
  const data = imageData.data;
  const p = state.filter;
  const contrast = Math.max(0.15, 1 + (p.contrast || 0) * 0.75 + (p.dehaze || 0) * 0.3);
  const brightness = (p.exposure || 0) * 58;
  let sat = Math.max(0, 1 + (p.saturation || 0) * 0.72 + (p.vibrance || 0) * 0.45);
  if ((p.saturation || 0) <= -0.95 && (p.vibrance || 0) <= -0.95) sat = 0;
  const temp = p.temperature || 0;
  const tint = p.tint || 0;
  const fade = Math.max(0, p.fade || 0);
  const grain = Math.max(0, p.grain || 0);
  const vignette = Math.max(0, p.vignette || 0);
  const curvePoints = toneCurvePoints();
  const hasCurve = CURVE_SLIDERS.some(([key]) => Math.abs(p[key] || 0) > 0.0001);
  const hasHsl = HSL_BANDS.some(([band]) => ["hue", "saturation", "luminance"].some(
    (component) => Math.abs(p[`hsl_${band}_${component}`] || 0) > 0.0001,
  ));

  for (let y = 0; y < height; y += 1) {
    const ny = (y / height) * 2 - 1;
    for (let x = 0; x < width; x += 1) {
      const i = (y * width + x) * 4;
      let r = data[i];
      let g = data[i + 1];
      let b = data[i + 2];
      const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
      const highMask = Math.max(0, Math.min(1, (lum / 255 - 0.55) / 0.45));
      const shadowMask = Math.max(0, Math.min(1, (0.48 - lum / 255) / 0.48));

      r += brightness + highMask * (p.highlights || 0) * 96 + shadowMask * (p.shadows || 0) * 84;
      g += brightness + highMask * (p.highlights || 0) * 96 + shadowMask * (p.shadows || 0) * 84;
      b += brightness + highMask * (p.highlights || 0) * 96 + shadowMask * (p.shadows || 0) * 84;

      r = (r - 128) * contrast + 128;
      g = (g - 128) * contrast + 128;
      b = (b - 128) * contrast + 128;

      r *= 1 + temp * 0.26 + tint * 0.08;
      g *= 1 - tint * 0.12;
      b *= 1 - temp * 0.26 + tint * 0.08;

      if (hasCurve) {
        const currentLum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
        const toneDelta = interpolateTone(currentLum, curvePoints) - currentLum;
        r += toneDelta;
        g += toneDelta;
        b += toneDelta;
      }

      const gray = 0.299 * r + 0.587 * g + 0.114 * b;
      r = gray + (r - gray) * sat;
      g = gray + (g - gray) * sat;
      b = gray + (b - gray) * sat;

      if (hasHsl) [r, g, b] = applyHslPixel(r, g, b, p);

      if (fade > 0) {
        r = r * (1 - fade * 0.2) + 238 * fade * 0.2;
        g = g * (1 - fade * 0.2) + 236 * fade * 0.2;
        b = b * (1 - fade * 0.2) + 228 * fade * 0.2;
      }

      if (vignette > 0) {
        const nx = (x / width) * 2 - 1;
        const mask = Math.max(0.55, 1 - (nx * nx + ny * ny) * vignette * 0.55);
        r *= mask;
        g *= mask;
        b *= mask;
      }

      if (grain > 0) {
        let hash = Math.imul(x + 1, 374761393) ^ Math.imul(y + 1, 668265263);
        hash = Math.imul(hash ^ (hash >>> 13), 1274126177);
        hash ^= hash >>> 16;
        const noise = ((hash >>> 0) / 4294967295 - 0.5) * grain * 24;
        r += noise;
        g += noise;
        b += noise;
      }

      data[i] = clamp(r, 0, 255);
      data[i + 1] = clamp(g, 0, 255);
      data[i + 2] = clamp(b, 0, 255);
    }
  }
  ctx.putImageData(imageData, 0, 0);
  el.renderBadge.textContent = "Canvas 实时预览";
}

async function sendChat(message) {
  if (!state.projectId || !message.trim()) return;
  el.chatStatus.textContent = state.llm?.enabled ? "模型生成中" : "本地生成中";
  try {
    const result = await api(`/projects/${state.projectId}/chat`, {
      method: "POST",
      body: JSON.stringify({ message, current_version: state.versions.length }),
    });
    state.filter = { ...DEFAULT_FILTER, ...result.filter };
    state.versions = result.versions || state.versions;
    state.messages = result.messages || state.messages;
    if (result.provider) {
      el.chatStatus.textContent = result.provider === "local" ? "本地策略" : result.provider;
    }
    if (result.provider_error) {
      toast("大模型调用失败，已回退本地策略。请检查 API Key 或模型配置");
    }
    updateSliderLabels();
    renderVersions();
    renderMessages();
    queueRender();
  } catch (error) {
    toast(error.message);
  } finally {
    setTimeout(() => {
      el.chatStatus.textContent = state.llm?.enabled ? "模型就绪" : "本地就绪";
    }, 800);
  }
}

async function patchFilter(changes, summary = "手动调节") {
  if (!state.projectId) return;
  const result = await api(`/projects/${state.projectId}/filter`, {
    method: "PATCH",
    body: JSON.stringify({ changes, create_version: true, summary }),
  });
  state.filter = { ...DEFAULT_FILTER, ...result.filter };
  state.versions = result.versions || state.versions;
  renderVersions();
  updateSliderLabels();
  queueRender();
}

async function moveHistory(direction) {
  if (!state.projectId) return;
  const result = await api(`/projects/${state.projectId}/${direction}`, { method: "POST", body: "{}" });
  state.filter = { ...DEFAULT_FILTER, ...result.filter };
  state.versions = result.versions || state.versions;
  renderVersions();
  updateSliderLabels();
  queueRender();
}

async function createExport() {
  if (!state.projectId) return;
  el.exportButton.disabled = true;
  el.exportStatus.textContent = "处理中";
  el.downloadLink.classList.add("hidden");
  try {
    const job = await api(`/projects/${state.projectId}/exports`, {
      method: "POST",
      body: JSON.stringify({
        format: el.formatSelect.value,
        quality: Number(el.qualityInput.value || 94),
        keep_exif: true,
        keep_icc: true,
        resolution: "original",
      }),
    });
    el.exportStatus.textContent = job.status === "completed" ? "已完成" : job.status;
    if (job.file_url) {
      el.downloadLink.href = job.file_url;
      el.downloadLink.classList.remove("hidden");
    }
  } catch (error) {
    el.exportStatus.textContent = "失败";
    toast(error.message);
  } finally {
    el.exportButton.disabled = false;
  }
}

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function labelValue(value) {
  const map = {
    food: "美食",
    lifestyle: "生活方式",
    indoor: "室内",
    mixed: "混合",
    high_key: "明亮",
    low_light: "低照度",
    balanced: "均衡",
    warm: "偏暖",
    cool: "偏冷",
    neutral: "中性",
  };
  return map[value] || value || "待定";
}

function formatValue(value) {
  const n = Number(value || 0);
  return n > 0 ? `+${n.toFixed(2)}` : n.toFixed(2);
}

el.uploadButton.addEventListener("click", () => el.fileInput.click());
el.fileInput.addEventListener("change", (event) => uploadAndCreate(event.target.files[0]));
el.myNavButton.addEventListener("click", showMyProjects);
el.newNavButton.addEventListener("click", () => showHome("new"));
el.imageNavButton.addEventListener("click", () => showHome("image"));
el.myNewButton.addEventListener("click", () => showHome("new"));
el.newImageButton.addEventListener("click", () => showHome("new"));
el.projectList.addEventListener("click", (event) => {
  const button = event.target.closest("[data-project-id]");
  if (button) openProject(button.dataset.projectId);
});

el.dropZone.addEventListener("dragover", (event) => {
  event.preventDefault();
  el.dropZone.classList.add("dragover");
});
el.dropZone.addEventListener("dragleave", () => el.dropZone.classList.remove("dragover"));
el.dropZone.addEventListener("drop", (event) => {
  event.preventDefault();
  el.dropZone.classList.remove("dragover");
  uploadAndCreate(event.dataTransfer.files[0]);
});

el.useDemoButton.addEventListener("click", async () => {
  const response = await fetch("/assets/sample-still-life.png");
  const blob = await response.blob();
  const file = new File([blob], "filterflow-demo.png", { type: "image/png" });
  uploadAndCreate(file, "静物样张");
});

el.chatForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const message = el.chatInput.value;
  el.chatInput.value = "";
  sendChat(message);
});

document.querySelectorAll(".quick-prompts button").forEach((button) => {
  button.addEventListener("click", () => sendChat(button.dataset.prompt));
});

el.sliderList.addEventListener("input", (event) => {
  const key = event.target.dataset.param;
  if (!key) return;
  state.filter[key] = clamp(event.target.value);
  updateSliderLabels();
  queueRender();
});

el.sliderList.addEventListener("change", (event) => {
  const key = event.target.dataset.param;
  if (!key) return;
  patchFilter({ [key]: clamp(event.target.value) }, `调整 ${key}`);
});

el.paramTabs.addEventListener("click", (event) => {
  const button = event.target.closest("[data-group]");
  if (!button || !SLIDER_GROUPS[button.dataset.group]) return;
  state.paramGroup = button.dataset.group;
  renderSliders();
});

el.candidateList.addEventListener("click", (event) => {
  const button = event.target.closest("[data-candidate]");
  if (!button) return;
  const candidate = state.candidates.find((item) => item.id === button.dataset.candidate);
  if (!candidate) return;
  state.filter = { ...DEFAULT_FILTER, ...candidate.parameters };
  updateSliderLabels();
  queueRender();
  patchFilter(candidate.parameters, `应用 ${candidate.name}`);
});

el.undoButton.addEventListener("click", () => moveHistory("undo"));
el.redoButton.addEventListener("click", () => moveHistory("redo"));
el.resetButton.addEventListener("click", () => patchFilter(DEFAULT_FILTER, "恢复原图"));
el.exportButton.addEventListener("click", createExport);

el.effectMode.addEventListener("click", () => {
  state.showOriginal = false;
  el.effectMode.classList.add("active");
  el.originalMode.classList.remove("active");
  queueRender();
});

el.originalMode.addEventListener("click", () => {
  state.showOriginal = true;
  el.originalMode.classList.add("active");
  el.effectMode.classList.remove("active");
  queueRender();
});

window.addEventListener("resize", () => renderParameterGraph());

window.addEventListener("resize", queueRender);

boot();
