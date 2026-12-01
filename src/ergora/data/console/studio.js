// Ergora Obsidian Studio shell: Activity Rail, Cmd/Ctrl+K Palette, Slide-over Drawer,
// Character Micro-Animation Widget, and honest Supervisor Goal Mode HUD.
// All dynamic text enters the DOM exclusively through Text nodes (never innerHTML).
import { api } from "./api.js";
import { $, node, button, pre, badge, row, notify } from "./ui.js";
import { app } from "./state.js";

const ZONE_TABS = {
  workspace: ["overview", "tools", "memory", "research"],
  delivery: ["tasks", "issues", "workflow"],
  training: ["training", "skills", "retrospectives"],
  definitions: ["definitions"],
};

const TAB_LABELS = {
  overview: ["◈", "项目总览", "workspace"],
  tools: ["⌘", "工具绑定", "workspace"],
  memory: ["▤", "长期记忆", "workspace"],
  research: ["◎", "资料观察", "workspace"],
  tasks: ["▷", "正式任务", "delivery"],
  issues: ["▧", "工单来源", "delivery"],
  workflow: ["⌁", "工作流设计", "delivery"],
  training: ["△", "训练实验", "training"],
  skills: ["◇", "Skill 演进", "training"],
  retrospectives: ["↻", "复盘改进", "training"],
  definitions: ["⋈", "Agent 与组合库", "definitions"],
};

const FALLBACK_ANIMATIONS = [
  {
    id: "convergent-prism-idle",
    title: "Convergent Prism",
    category: "geometry",
    fps: 4,
    frames_plain: [
      "───╮\n──◈\n───╯",
      "───╮\n──◇\n───╯",
      "───╮\n──◈\n───╯",
    ],
    reduced_motion_frame: "───╮\n──◈\n───╯",
  },
  {
    id: "lattice-pulse-idle",
    title: "Hex Lattice",
    category: "geometry",
    fps: 4,
    frames_plain: [
      "  ◇  \n◇ ◈ ◇\n  ◇  ",
      "  ◈  \n◇ ◇ ◇\n  ◈  ",
    ],
    reduced_motion_frame: "  ◇  \n◇ ◈ ◇\n  ◇  ",
  },
];

const FALLBACK_KEYBINDINGS = [
  { action: "command_palette", keys: "Ctrl+K / Cmd+K", description: "打开命令与快捷跳转面板" },
  { action: "close_overlay", keys: "Esc", description: "关闭抽屉或命令面板" },
  { action: "refresh_workspace", keys: "Alt+R", description: "刷新当前工作空间状态" },
  { action: "toggle_theme", keys: "Alt+T", description: "切换 Obsidian 暗色 / 亮色主题" },
  { action: "goal_drawer", keys: "Alt+G", description: "打开监管者 Goal Mode 面板" },
];

// Matches 7-bit & 8-bit ANSI escape sequences (OSC, DCS/SOS/PM/APC, CSI, 2-byte ESC).
// Capture group 1 isolates complete 7-bit CSI bodies so only valid SGR color codes apply.
const ESC_SEQ_RE =
  /\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\|$)|[PX^_][^\x1b]*(?:\x1b\\|$)|\[([0-9:;<=>?]*[ -/]*[@-~])|\[[0-9:;<=>?]*[ -/]*$|[@-Z\\-_])|\x9b[0-9:;<=>?]*[ -/]*[@-~]|\x9d[^\x07\x9c\x1b]*(?:\x07|\x9c|\x1b\\|$)|[\x90\x98\x9e\x9f][^\x9c\x1b]*(?:\x9c|\x1b\\|$)/g;
const SGR_PARAMS_RE = /^([0-9;]*)m$/;
const CONTROL_CHAR_RE = /[\x00-\x09\x0b-\x1f\x7f-\x9f]/g;
const RGB_BYTE_RE = /^\d{1,3}$/;
const SAFE_SVG_ASSET_RE = /^\/assets\/[A-Za-z0-9._-]+\.svg$/;

let callbacks = { refresh: null, render: null, helpDialog: null, projectDialog: null };
let paletteItems = [];
let paletteIndex = 0;
let cachedKeybindings = null;
let charCatalog = [...FALLBACK_ANIMATIONS];
let charIndex = 0;
let charFrame = 0;
let charTimer = null;
let charPaused = false;
let activeDrawer = null;
let lastDrawerTrigger = null;
let goalGeneration = 0;
let goalSnapshot = {
  state: "idle",
  project: null,
  controlHome: null,
  active: null,
  httpStatus: null,
  error: "",
};

const prefersReducedMotion = () =>
  typeof window.matchMedia === "function" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function isComposingEvent(event) {
  return Boolean(event?.isComposing || event?.keyCode === 229);
}

function isEditableTarget(target) {
  if (!target || typeof target !== "object") return false;
  if (target.isContentEditable) return true;
  if (typeof target.closest === "function") {
    return Boolean(
      target.closest("input, textarea, select, [contenteditable=''], [contenteditable='true']"),
    );
  }
  const tag = String(target.tagName || "").toLowerCase();
  return tag === "input" || tag === "textarea" || tag === "select";
}

function isPrimaryDialogOpen() {
  return Boolean($("#dialog")?.open);
}

export function currentTheme() {
  return document.documentElement.dataset.theme === "light" ? "light" : "obsidian";
}

export function applyTheme(theme, { persist = true, notifyRender = false } = {}) {
  const next = theme === "light" ? "light" : "obsidian";
  document.documentElement.dataset.theme = next;
  if (persist) {
    try {
      localStorage.setItem("ergora-theme", next);
    } catch {
      // Ignore storage quota or private-mode errors.
    }
  }
  const label = next === "obsidian" ? "切换为亮色对比主题" : "切换为 Obsidian 暗色主题";
  for (const selector of ["#theme-toggle", "#rail-theme-btn"]) {
    const el = $(selector);
    if (el) el.title = label;
  }
  if (notifyRender && callbacks.render) callbacks.render();
}

export function openDrawer({ title, subtitle = "", content, kind = "custom" }) {
  const drawer = $("#drawer");
  const backdrop = $("#drawer-backdrop");
  if (!drawer || !backdrop) return;
  if (drawer.hidden && document.activeElement instanceof HTMLElement) {
    const ownerDialog =
      typeof document.activeElement.closest === "function"
        ? document.activeElement.closest("dialog")
        : null;
    lastDrawerTrigger = ownerDialog && !ownerDialog.open ? null : document.activeElement;
  }
  activeDrawer = kind;
  $("#drawer-title").textContent = title;
  $("#drawer-subtitle").textContent = subtitle;
  const body = $("#drawer-body");
  body.replaceChildren(...(Array.isArray(content) ? content : [content]).filter(Boolean));
  backdrop.hidden = false;
  drawer.hidden = false;
  $("#drawer-close")?.focus();
}

export function closeDrawer() {
  const drawer = $("#drawer");
  const backdrop = $("#drawer-backdrop");
  const wasOpen = Boolean(drawer && !drawer.hidden);
  if (drawer) drawer.hidden = true;
  if (backdrop) backdrop.hidden = true;
  activeDrawer = null;
  if (wasOpen && lastDrawerTrigger && lastDrawerTrigger.isConnected) {
    lastDrawerTrigger.focus();
  }
  lastDrawerTrigger = null;
}

function parseRgbByte(part) {
  if (typeof part !== "string" || !RGB_BYTE_RE.test(part)) return null;
  const value = Number.parseInt(part, 10);
  return value >= 0 && value <= 255 ? value : null;
}

function applySgrCodes(paramStr, state) {
  if (!paramStr) {
    state.fg = null;
    state.bg = null;
    return;
  }
  const parts = paramStr.split(";");
  let i = 0;
  while (i < parts.length) {
    const code = parts[i];
    if (code === "" || code === "0") {
      state.fg = null;
      state.bg = null;
      i += 1;
    } else if (code === "39") {
      state.fg = null;
      i += 1;
    } else if (code === "49") {
      state.bg = null;
      i += 1;
    } else if ((code === "38" || code === "48") && parts[i + 1] === "2") {
      if (i + 4 < parts.length) {
        const r = parseRgbByte(parts[i + 2]);
        const g = parseRgbByte(parts[i + 3]);
        const b = parseRgbByte(parts[i + 4]);
        if (r !== null && g !== null && b !== null) {
          const color = `rgb(${r},${g},${b})`;
          if (code === "38") state.fg = color;
          else state.bg = color;
        }
      }
      i += 5;
    } else if ((code === "38" || code === "48") && parts[i + 1] === "5") {
      i += 3;
    } else {
      i += 1;
    }
  }
}

function appendSanitizedChunk(stage, rawChunk, state) {
  const clean = rawChunk.replace(CONTROL_CHAR_RE, "");
  if (!clean) return;
  const styles = [];
  if (state.fg) styles.push(`color:${state.fg}`);
  if (state.bg) styles.push(`background-color:${state.bg}`);
  stage.append(
    styles.length ? node("span", { style: styles.join(";") }, clean) : document.createTextNode(clean),
  );
}

function renderSafeAnsiFrame(stage, frameText) {
  stage.replaceChildren();
  const text = String(frameText ?? "");
  const state = { fg: null, bg: null };
  let last = 0;
  ESC_SEQ_RE.lastIndex = 0;
  let match;
  while ((match = ESC_SEQ_RE.exec(text)) !== null) {
    if (match.index > last) {
      appendSanitizedChunk(stage, text.slice(last, match.index), state);
    }
    if (match[1] !== undefined) {
      const sgr = SGR_PARAMS_RE.exec(match[1]);
      if (sgr) applySgrCodes(sgr[1], state);
    }
    last = ESC_SEQ_RE.lastIndex;
  }
  if (last < text.length) {
    appendSanitizedChunk(stage, text.slice(last), state);
  }
}

function renderCharFrame() {
  const stage = $("#char-widget-stage");
  const titleEl = $("#char-widget-title");
  if (!stage || !charCatalog.length) return;
  const pack = charCatalog[charIndex % charCatalog.length];
  if (titleEl) titleEl.textContent = pack.title || pack.id || "Ergora";
  const fallbackFrame =
    pack.reduced_motion_frame ||
    (Array.isArray(pack.frames_plain) && pack.frames_plain.length ? pack.frames_plain[0] : "") ||
    "◈";
  if (prefersReducedMotion() || charPaused) {
    renderSafeAnsiFrame(stage, fallbackFrame);
    return;
  }
  const useAnsi =
    currentTheme() === "obsidian" && Array.isArray(pack.frames_ansi) && pack.frames_ansi.length > 0;
  const candidate = useAnsi ? pack.frames_ansi : pack.frames_plain;
  const frames = Array.isArray(candidate) && candidate.length > 0 ? candidate : [fallbackFrame];
  renderSafeAnsiFrame(stage, frames[charFrame % frames.length]);
}

function restartCharTimer() {
  clearInterval(charTimer);
  charTimer = null;
  renderCharFrame();
  if (prefersReducedMotion() || charPaused || !charCatalog.length) return;
  const pack = charCatalog[charIndex % charCatalog.length];
  const fps = Math.max(1, Math.min(12, Number(pack.fps) || 4));
  charTimer = setInterval(() => {
    charFrame += 1;
    renderCharFrame();
  }, Math.round(1000 / fps));
}

function cycleCharAnimation() {
  if (!charCatalog.length) return;
  charIndex = (charIndex + 1) % charCatalog.length;
  charFrame = 0;
  restartCharTimer();
}

function toggleCharPause() {
  charPaused = !charPaused;
  const btn = $("#char-toggle-btn");
  if (btn) btn.textContent = charPaused ? "▶" : "⏸";
  restartCharTimer();
}

async function hydrateOptionalUiAssets() {
  const brandImg = $("#brand-icon-img");
  if (brandImg && !prefersReducedMotion()) {
    try {
      const brand = await api("/api/ui/brand");
      const animatedUrl = brand?.assets?.animated_icon_url;
      if (
        typeof animatedUrl === "string" &&
        SAFE_SVG_ASSET_RE.test(animatedUrl) &&
        animatedUrl !== "/assets/favicon.svg"
      ) {
        brandImg.dataset.upgraded = "1";
        brandImg.hidden = false;
        const fallback = brandImg.parentElement?.querySelector(".brand-fallback");
        if (fallback) fallback.hidden = true;
        brandImg.src = animatedUrl;
      }
    } catch {
      // B-ERG-UI-01A /api/ui/brand is optional; keep static /assets/favicon.svg.
    }
  }
  try {
    const selected = await api("/api/ui/animations/select?scene=idle&mode=default");
    const catalog = await api("/api/ui/animations?scene=idle");
    const list = Array.isArray(catalog?.animations) ? catalog.animations : [];
    const merged = [];
    if (selected?.animation) merged.push(selected.animation);
    for (const item of list) {
      if (item && !merged.some((existing) => existing.id === item.id)) merged.push(item);
    }
    if (merged.length) {
      charCatalog = merged;
      charIndex = 0;
      charFrame = 0;
      restartCharTimer();
    }
  } catch {
    // B-ERG-UI-01A /api/ui/animations routes are optional; keep pure-Unicode fallback.
  }
  try {
    const kb = await api("/api/ui/keybindings");
    if (kb && typeof kb === "object") cachedKeybindings = kb;
  } catch {
    cachedKeybindings = null;
  }
}

function hasMatchingGoalScope(project, controlHome) {
  return goalSnapshot.project === project && goalSnapshot.controlHome === controlHome;
}

function scopedGoalView(project, controlHome) {
  if (hasMatchingGoalScope(project, controlHome)) return goalSnapshot;
  return { state: "idle", project, controlHome, active: null, httpStatus: null, error: "" };
}

function updateGoalHudPill() {
  const pill = $("#goal-hud-btn");
  const label = $("#goal-hud-label");
  if (!pill || !label) return;
  const scoped = scopedGoalView(app.project || null, app.bootstrap?.state_directory || null);
  if (scoped.state === "available" && scoped.active) {
    pill.classList.add("active");
    label.textContent = `Goal Mode · ${scoped.active.status || "locked"}`;
    pill.title = "当前项目已锁定监管者 Goal Mode 目标";
  } else if (scoped.state === "available") {
    pill.classList.remove("active");
    label.textContent = "Goal Mode · 待锁定";
    pill.title = "监管者 /api/goals 已启用，当前项目暂无锁定目标";
  } else if (scoped.state === "unmounted") {
    pill.classList.remove("active");
    label.textContent = "Goal Mode · 未挂载";
    pill.title = "当前服务端尚未挂载 /api/goals（等待 ERG-GOAL-01）";
  } else if (scoped.state === "error") {
    pill.classList.remove("active");
    label.textContent = "Goal Mode · 状态异常";
    pill.title = scoped.httpStatus
      ? `/api/goals 请求异常（HTTP ${scoped.httpStatus}）`
      : `/api/goals 请求异常：${scoped.error || "网络错误"}`;
  } else {
    pill.classList.remove("active");
    label.textContent = "Goal Mode · 只读";
    pill.title = "查看监管者 Goal Mode 只读契约与后端状态";
  }
}

export function invalidateGoalStatus() {
  goalGeneration += 1;
  goalSnapshot = {
    state: "idle",
    project: app.project || null,
    controlHome: app.bootstrap?.state_directory || null,
    active: null,
    httpStatus: null,
    error: "",
  };
  updateGoalHudPill();
  if (activeDrawer === "goal" && !$("#drawer")?.hidden) {
    closeDrawer();
  }
}

export async function syncGoalStatus() {
  const controlHome = app.bootstrap?.state_directory || null;
  const project = app.project || null;
  const generation = ++goalGeneration;
  goalSnapshot = {
    state: "idle",
    project,
    controlHome,
    active: null,
    httpStatus: null,
    error: "",
  };
  updateGoalHudPill();
  if (!project || !controlHome) {
    return { updated: true, snapshot: goalSnapshot };
  }
  const isCurrentScope = () =>
    generation === goalGeneration &&
    (app.project || null) === project &&
    (app.bootstrap?.state_directory || null) === controlHome;
  try {
    const response = await api(`/api/goals?project=${encodeURIComponent(project)}`);
    if (!isCurrentScope()) return { updated: false, snapshot: null };
    const active =
      response?.active ||
      (Array.isArray(response?.goals) ? response.goals.find((g) => g.status === "locked") : null);
    goalSnapshot = {
      state: "available",
      project,
      controlHome,
      active: active || null,
      httpStatus: 200,
      error: "",
    };
  } catch (error) {
    if (!isCurrentScope()) return { updated: false, snapshot: null };
    const httpStatus = Number.isInteger(error?.status) ? error.status : null;
    goalSnapshot = {
      state: httpStatus === 404 ? "unmounted" : "error",
      project,
      controlHome,
      active: null,
      httpStatus,
      error: error?.message || "",
    };
  }
  updateGoalHudPill();
  return { updated: true, snapshot: goalSnapshot };
}

function openGoalDrawer() {
  const currentProject = app.project || null;
  const currentControlHome = app.bootstrap?.state_directory || null;
  const projectLabel = currentProject || "未选择项目";
  const controlHomeLabel = currentControlHome || "未加载";
  const scoped = scopedGoalView(currentProject, currentControlHome);
  const cards = [];

  if (scoped.state === "available") {
    const active = scoped.active;
    cards.push(
      node(
        "div",
        { className: `goal-card${active ? " locked" : ""}` },
        row(
          badge(active ? `已锁定 · ${active.status || "locked"}` : "未锁定", active ? "purple" : "gray"),
          badge(`项目：${projectLabel}`, "gray"),
        ),
        node("p", { className: "form-note" }, `控制目录：${controlHomeLabel}`),
        active
          ? pre(active)
          : node("p", {}, "当前项目尚未锁定活跃监管者目标。请使用后端预览与二次确认契约提交冻结目标。"),
      ),
    );
  } else if (scoped.state === "unmounted") {
    cards.push(
      node(
        "div",
        { className: "goal-card" },
        row(
          badge("契约视图（只读）", "purple"),
          badge("未挂载 /api/goals（等待 ERG-GOAL-01）", "amber"),
        ),
        node(
          "p",
          {},
          "当前服务端返回 HTTP 404，尚未挂载 /api/goals 监管者运行时端点。控制台遵循单一真相原则，绝不在浏览器侧伪造后台调度或虚假 Goal Mode 执行状态。",
        ),
        node(
          "p",
          { className: "form-note" },
          `绑定作用域：project=${projectLabel} · control_home=${controlHomeLabel}`,
        ),
      ),
    );
  } else if (scoped.state === "error") {
    const statusBadge = scoped.httpStatus ? `HTTP ${scoped.httpStatus}` : "网络或请求异常";
    cards.push(
      node(
        "div",
        { className: "goal-card" },
        row(
          badge("状态同步失败", "red"),
          badge(statusBadge, "amber"),
        ),
        node(
          "p",
          {},
          `查询 /api/goals 时服务端返回异常（${statusBadge}），当前无法确认监管者 Goal Mode 状态，控制台不会将其误判为未挂载。`,
        ),
        scoped.error ? pre(scoped.error) : null,
        node(
          "p",
          { className: "form-note" },
          `绑定作用域：project=${projectLabel} · control_home=${controlHomeLabel}`,
        ),
      ),
    );
  } else {
    cards.push(
      node(
        "div",
        { className: "goal-card" },
        row(
          badge("只读视图", "purple"),
          badge("尚未完成当前作用域同步", "gray"),
        ),
        node(
          "p",
          {},
          "当前项目作用域尚未完成 /api/goals 同步，或工作空间正在切换。控制台不会复用上一项目或旧控制目录的缓存状态。",
        ),
        node(
          "p",
          { className: "form-note" },
          `绑定作用域：project=${projectLabel} · control_home=${controlHomeLabel}`,
        ),
      ),
    );
  }

  cards.push(
    node(
      "div",
      { className: "goal-card" },
      node("h3", {}, "两步锁定契约（模板与监管者通用）"),
      node(
        "p",
        {},
        "1. 预览阶段冻结目标正文、验收标准、预算上限与不可擅停规则（计算 contract_sha256 与 expected_revision）；",
      ),
      node(
        "p",
        {},
        "2. 显式确认后由后端监管者进入 goal_mode 并向下游专家与子 Agent 透传目标契约，直至独立验证门禁通过或触发无进展熔断。",
      ),
      node(
        "p",
        { className: "form-note" },
        "说明：当前 ergora tui 内的 /goal 命令仅维护本地会话草稿与锁定提示，后端监管者强制执行与 /api/goals 运行时接入将随 ERG-GOAL-01 交付。",
      ),
      pre("ergora tui\n/goal <明确且可验证的目标>\n/goal confirm"),
      row(
        button("刷新后端状态", async () => {
          const reqProject = app.project || null;
          const reqControlHome = app.bootstrap?.state_directory || null;
          const result = await syncGoalStatus();
          if (!result.updated) return;
          const sameScope =
            (app.project || null) === reqProject &&
            (app.bootstrap?.state_directory || null) === reqControlHome;
          if (!sameScope) return;
          if (activeDrawer === "goal" && !$("#drawer")?.hidden) {
            openGoalDrawer();
          }
          if (result.snapshot.state === "available") {
            notify("已同步监管者 Goal Mode 状态");
          } else if (result.snapshot.state === "unmounted") {
            notify("当前服务端未挂载 /api/goals（HTTP 404）");
          } else if (result.snapshot.state === "error") {
            const code = result.snapshot.httpStatus ? `HTTP ${result.snapshot.httpStatus}` : "请求失败";
            notify(`同步 /api/goals 失败（${code}）：${result.snapshot.error || "未知错误"}`, true);
          } else {
            notify("请先选择项目后再同步 Goal Mode 状态");
          }
        }),
      ),
    ),
  );

  openDrawer({
    title: "监管者 Goal Mode",
    subtitle: `${projectLabel} · 异步视图代际 #${goalGeneration}`,
    content: cards,
    kind: "goal",
  });
}

function buildPaletteEntries() {
  const entries = [];
  for (const [tab, [icon, title, zone]] of Object.entries(TAB_LABELS)) {
    entries.push({
      icon,
      title: `跳转到：${title}`,
      meta: `${zone} · ${tab}`,
      keywords: `${tab} ${title} ${zone}`,
      run: () => {
        app.tab = tab;
        callbacks.render?.();
      },
    });
  }
  const projects = app.bootstrap?.projects || [];
  for (const project of projects) {
    entries.push({
      icon: "▤",
      title: `切换项目：${project.id}`,
      meta: project.id === app.project ? "当前项目" : "项目",
      keywords: `project 项目 ${project.id}`,
      run: () => {
        const select = $("#project-select");
        if (select) {
          select.value = project.id;
          select.dispatchEvent(new Event("change"));
        }
      },
    });
  }
  entries.push(
    {
      icon: "◎",
      title: "打开监管者 Goal Mode 抽屉",
      meta: "Alt+G",
      keywords: "goal mode 监管者 目标模式",
      run: openGoalDrawer,
    },
    {
      icon: "↻",
      title: "刷新工作空间状态",
      meta: "Alt+R",
      keywords: "refresh 刷新 reload",
      run: () =>
        callbacks.refresh?.()
          .then(() => notify("已读取最新状态"))
          .catch((error) => notify(error.message, true)),
    },
    {
      icon: "◐",
      title: currentTheme() === "obsidian" ? "切换为亮色对比主题" : "切换为 Obsidian 暗色主题",
      meta: "Alt+T",
      keywords: "theme dark light obsidian 暗色 亮色 主题",
      run: () => applyTheme(currentTheme() === "obsidian" ? "light" : "obsidian", { notifyRender: true }),
    },
    {
      icon: "✦",
      title: "切换左下角字符微动画",
      meta: "animation",
      keywords: "animation 动画 字符 pet",
      run: cycleCharAnimation,
    },
    {
      icon: "⇄",
      title: "切换角色后端与模型矩阵",
      meta: "tools · routing",
      keywords: "model backend routing profile matrix gemini claude codex 切换 模型 后端 矩阵 路由",
      run: () => {
        app.tab = "tools";
        callbacks.render?.();
        const matrix = $("#role-matrix-panel");
        if (matrix) {
          if (typeof matrix.scrollIntoView === "function") matrix.scrollIntoView({ block: "start" });
          if (typeof matrix.focus === "function") matrix.focus();
        }
      },
    },
    {
      icon: "＋",
      title: "注册新项目",
      meta: "project",
      keywords: "new add project 注册 新建项目",
      run: () => callbacks.projectDialog?.(callbacks.refresh),
    },
    {
      icon: "?",
      title: "查看快捷键与使用指南",
      meta: "help",
      keywords: "help shortcuts keybindings 快捷键 指南",
      run: openShortcutsDrawer,
    },
  );
  return entries;
}

function formatKeyChord(keys) {
  if (Array.isArray(keys)) return keys.map((item) => String(item)).join(" / ");
  if (keys && typeof keys === "object") {
    if (keys.keys !== undefined) return formatKeyChord(keys.keys);
    return JSON.stringify(keys);
  }
  return String(keys ?? "");
}

function openShortcutsDrawer() {
  const rows = [];
  const rawBindings = cachedKeybindings?.bindings;
  if (Array.isArray(rawBindings)) {
    for (const item of rawBindings) {
      if (!item || typeof item !== "object") continue;
      const action = String(item.action || "action");
      const description = String(item.description || action);
      const meta = [action];
      if (item.scope) meta.push(String(item.scope));
      if (item.source && item.source !== "default") meta.push(String(item.source));
      rows.push(
        node(
          "div",
          { className: "list-item row-between" },
          node(
            "div",
            {},
            node("strong", {}, description),
            node("small", { className: "muted" }, ` · ${meta.join(" · ")}`),
          ),
          node("kbd", {}, formatKeyChord(item.keys)),
        ),
      );
    }
  } else if (rawBindings && typeof rawBindings === "object") {
    for (const [action, raw] of Object.entries(rawBindings)) {
      const description =
        raw && typeof raw === "object" && raw.description ? String(raw.description) : "";
      rows.push(
        node(
          "div",
          { className: "list-item row-between" },
          description
            ? node(
                "div",
                {},
                node("strong", {}, description),
                node("small", { className: "muted" }, ` · ${action}`),
              )
            : node("span", { className: "mono" }, action),
          node("kbd", {}, formatKeyChord(raw)),
        ),
      );
    }
  }
  const usingServerBindings = rows.length > 0;
  if (!usingServerBindings) {
    for (const item of FALLBACK_KEYBINDINGS) {
      rows.push(
        node(
          "div",
          { className: "list-item row-between" },
          node(
            "div",
            {},
            node("strong", {}, item.description),
            node("small", { className: "muted" }, ` · ${item.action}`),
          ),
          node("kbd", {}, item.keys),
        ),
      );
    }
  }
  openDrawer({
    title: "快捷键与控制台说明",
    subtitle: usingServerBindings ? "来源：/api/ui/keybindings" : "本地内置默认键位",
    content: [
      node("div", { className: "goal-card" }, ...rows),
      row(
        button(
          "打开完整使用指南",
          () => {
            closeDrawer();
            callbacks.helpDialog?.();
          },
          "secondary",
        ),
      ),
    ],
    kind: "shortcuts",
  });
}

function renderPaletteList() {
  const input = $("#command-input");
  const list = $("#command-list");
  if (!input || !list) return;
  const query = input.value.trim().toLowerCase();
  const all = buildPaletteEntries();
  paletteItems = query
    ? all.filter((item) => `${item.title} ${item.keywords} ${item.meta}`.toLowerCase().includes(query))
    : all;
  paletteIndex = Math.max(0, Math.min(paletteIndex, Math.max(0, paletteItems.length - 1)));
  if (!paletteItems.length) {
    list.replaceChildren(node("div", { className: "inline-empty" }, "没有匹配的命令或视图。"));
    return;
  }
  list.replaceChildren(
    ...paletteItems.map((item, idx) =>
      node(
        "button",
        {
          type: "button",
          role: "option",
          className: `palette-item${idx === paletteIndex ? " selected" : ""}`,
          "aria-selected": String(idx === paletteIndex),
          onclick: () => executePaletteItem(idx),
        },
        node(
          "span",
          { className: "palette-item-main" },
          node("span", { className: "palette-item-icon" }, item.icon),
          node("span", {}, item.title),
        ),
        node("span", { className: "palette-item-meta" }, item.meta),
      ),
    ),
  );
}

function executePaletteItem(index) {
  const item = paletteItems[index];
  const dialog = $("#command-palette");
  if (dialog?.open) dialog.close();
  if (item) item.run();
}

export function openCommandPalette() {
  if (isPrimaryDialogOpen()) return;
  const dialog = $("#command-palette");
  const input = $("#command-input");
  if (!dialog || !input) return;
  input.value = "";
  paletteIndex = 0;
  renderPaletteList();
  if (!dialog.open) dialog.showModal();
  input.focus();
}

export function syncStudioNavigation() {
  const activeZone = TAB_LABELS[app.tab]?.[2] || "workspace";
  document.querySelectorAll(".rail-item[data-zone]").forEach((btn) => {
    const active = btn.dataset.zone === activeZone;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
}

export function initStudio(hooks) {
  callbacks = { ...callbacks, ...hooks };

  // Default to Obsidian Dark; honor persisted user toggle cleanly.
  let initial = "obsidian";
  try {
    const saved = localStorage.getItem("ergora-theme");
    if (saved === "light" || saved === "obsidian") initial = saved;
  } catch {
    initial = "obsidian";
  }
  applyTheme(initial, { persist: false, notifyRender: false });

  // Safe CSP-compliant fallback for SVG brand icon (never inline onerror, handles pre-init load failures).
  const brandImg = $("#brand-icon-img");
  const handleBrandImageError = () => {
    if (!brandImg) return;
    if (brandImg.dataset.upgraded === "1") {
      brandImg.dataset.upgraded = "0";
      brandImg.src = "/assets/favicon.svg";
    } else {
      brandImg.hidden = true;
      const fallback = brandImg.parentElement?.querySelector(".brand-fallback");
      if (fallback) fallback.hidden = false;
    }
  };
  if (brandImg) {
    brandImg.addEventListener("error", handleBrandImageError);
    if (brandImg.complete && brandImg.naturalWidth === 0) {
      handleBrandImageError();
    }
  }

  // Activity Rail zone jumps.
  document.querySelectorAll(".rail-item[data-zone]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const zone = btn.dataset.zone;
      const tabs = ZONE_TABS[zone] || ["overview"];
      if (!tabs.includes(app.tab)) {
        app.tab = tabs[0];
        callbacks.render?.();
      } else {
        syncStudioNavigation();
      }
    });
  });

  $("#cmd-palette-btn")?.addEventListener("click", openCommandPalette);
  $("#rail-cmd-btn")?.addEventListener("click", openCommandPalette);
  $("#goal-hud-btn")?.addEventListener("click", openGoalDrawer);
  $("#rail-goal-btn")?.addEventListener("click", openGoalDrawer);
  $("#theme-toggle")?.addEventListener("click", () =>
    applyTheme(currentTheme() === "obsidian" ? "light" : "obsidian", { notifyRender: true }),
  );
  $("#rail-theme-btn")?.addEventListener("click", () =>
    applyTheme(currentTheme() === "obsidian" ? "light" : "obsidian", { notifyRender: true }),
  );
  $("#drawer-close")?.addEventListener("click", closeDrawer);
  $("#drawer-backdrop")?.addEventListener("click", closeDrawer);
  $("#char-cycle-btn")?.addEventListener("click", cycleCharAnimation);
  $("#char-toggle-btn")?.addEventListener("click", toggleCharPause);

  // Command palette input & keyboard handling (IME-safe).
  const paletteDialog = $("#command-palette");
  const paletteInput = $("#command-input");
  paletteInput?.addEventListener("input", () => {
    paletteIndex = 0;
    renderPaletteList();
  });
  paletteInput?.addEventListener("keydown", (event) => {
    if (isComposingEvent(event)) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (paletteItems.length) {
        paletteIndex = (paletteIndex + 1) % paletteItems.length;
        renderPaletteList();
      }
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      if (paletteItems.length) {
        paletteIndex = (paletteIndex - 1 + paletteItems.length) % paletteItems.length;
        renderPaletteList();
      }
    } else if (event.key === "Enter") {
      event.preventDefault();
      executePaletteItem(paletteIndex);
    }
  });
  paletteDialog?.addEventListener("click", (event) => {
    if (event.target === paletteDialog) paletteDialog.close();
  });

  // Global keyboard shortcuts (IME-safe, editable-safe, top-layer dialog-safe).
  window.addEventListener("keydown", (event) => {
    if (isComposingEvent(event)) return;
    if ((event.metaKey || event.ctrlKey) && !event.altKey && event.key.toLowerCase() === "k") {
      if (isPrimaryDialogOpen()) return;
      if (isEditableTarget(event.target) && event.target !== paletteInput) return;
      event.preventDefault();
      if (paletteDialog?.open) paletteDialog.close();
      else openCommandPalette();
      return;
    }
    if (event.key === "Escape") {
      if (isPrimaryDialogOpen() || paletteDialog?.open) return;
      if (!$("#drawer")?.hidden) {
        event.preventDefault();
        closeDrawer();
      }
      return;
    }
    if (event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
      if (isPrimaryDialogOpen() || paletteDialog?.open || isEditableTarget(event.target)) return;
      const key = event.key.toLowerCase();
      if (key === "g") {
        event.preventDefault();
        openGoalDrawer();
      } else if (key === "t") {
        event.preventDefault();
        applyTheme(currentTheme() === "obsidian" ? "light" : "obsidian", { notifyRender: true });
      } else if (key === "r") {
        event.preventDefault();
        callbacks.refresh?.()
          .then(() => notify("已读取最新状态"))
          .catch((error) => notify(error.message, true));
      }
    }
  });

  restartCharTimer();
  syncStudioNavigation();
  updateGoalHudPill();
  hydrateOptionalUiAssets();
}
