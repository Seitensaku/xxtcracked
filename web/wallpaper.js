/* ==================== 壁纸背景（Wallpaper Engine 视频 / 场景 / 静态） ==================== */
function createWallpaperState() {
  return {
    enabled: false, source: "we", custom: "", pane: "", id: "", item: {}, items: [], we: {},
    fit: "cover", scrim: 22, blur: 0, fps: 30, posX: 50, posY: 50,
    pauseOnTask: true, paused: false, mounted: false, mountedId: "", scene: null,
    fallback: false, loadedList: false, pickerOpen: false,
  };
}

function appearanceConfigFields(cfg) {
  return Object.fromEntries(Object.entries(cfg || {}).filter(([key]) =>
    key === "ui_material" || key.startsWith("wallpaper_")));
}

function acceptWallpaperConfig(cfg) {
  // A delayed wallpaper response must not revert a newer material/AI change.
  const fields = appearanceConfigFields(cfg);
  delete fields.ui_material;
  state.config = { ...state.config, ...fields };
}

function syncMaterialAppearance() {
  const root = document.documentElement;
  const glass = state.config.ui_material === "acrylic"
    && (root.dataset.mica === "on" || document.body.classList.contains("wp-on"));
  document.body.classList.toggle("acrylic-on", glass);
}

function applyAppearanceConfig(cfg) {
  const material = cfg.ui_material === "acrylic" ? "acrylic" : "mica";
  document.documentElement.dataset.material = material;
  document.querySelectorAll("button[data-material]").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.material === material));
  });
  syncMaterialAppearance();
}

function bindAppearanceEvents() {
  document.querySelectorAll("button[data-material]").forEach((button) => {
    button.addEventListener("click", async () => {
      if (button.dataset.material === (state.config.ui_material || "mica")) return;
      const buttons = document.querySelectorAll("button[data-material]");
      buttons.forEach((b) => { b.disabled = true; });
      try {
        const res = await api("/api/appearance", "POST", { material: button.dataset.material });
        state.config = { ...state.config, ui_material: res.config.ui_material };
        applyAppearanceConfig(state.config);
        flashAutoSaved();
      } catch (error) {
        showToast("主题保存失败：" + error.message);
      } finally {
        buttons.forEach((b) => { b.disabled = false; });
      }
    });
  });
}

function wpSyncPlayback() {
  const w = state.wallpaper;
  wpSetPaused(document.hidden || (state.solving && w.pauseOnTask), true);
}

let nativeWindowDragging = false;
let windowResizePending = false;

function syncWindowDragPause() {
  const active = nativeWindowDragging || windowResizePending;
  document.body.classList.toggle("wp-dragging", active);
  if (active) wpSetPaused(true, true);
  else wpSyncPlayback();
}

function setWindowDragging(active) {
  nativeWindowDragging = !!active;
  syncWindowDragPause();
}

window.__neoSetDragging = setWindowDragging;

const WP_DEFAULTS = { enabled: false, id: "", fit: "cover", scrim: 22, blur: 0, fps: 30, posX: 50, posY: 50 };
const WP_SCENE_TIMEOUT_MS = 20000;

function wpClamp(v, lo, hi, fallback) {
  const n = Number(v);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(lo, Math.min(hi, n));
}

function readWallpaperConfig(cfg) {
  const w = state.wallpaper;
  const src = cfg && typeof cfg === "object" ? cfg : {};
  w.enabled = !!src.wallpaper_enabled;
  w.id = String(src.wallpaper_id || "");
  w.fit = ["cover", "contain", "stretch"].includes(src.wallpaper_fit) ? src.wallpaper_fit : WP_DEFAULTS.fit;
  w.scrim = wpClamp(src.wallpaper_scrim, 0, 90, WP_DEFAULTS.scrim);
  w.blur = wpClamp(src.wallpaper_blur, 0, 30, WP_DEFAULTS.blur);
  w.fps = wpClamp(src.wallpaper_fps, 10, 60, WP_DEFAULTS.fps);
  w.posX = wpClamp(src.wallpaper_pos_x, 0, 100, WP_DEFAULTS.posX);
  w.posY = wpClamp(src.wallpaper_pos_y, 0, 100, WP_DEFAULTS.posY);
  w.pauseOnTask = src.wallpaper_pause_on_task !== false;
  w.source = src.wallpaper_source === "custom" ? "custom" : "we";
  w.custom = String(src.wallpaper_custom || "");
}

function wpPosLabel(v) {
  const n = Math.round(wpClamp(v, 0, 100, 50));
  return n === 50 ? "居中" : `${n}%`;
}

function isCustom() {
  return state.wallpaper.source === "custom" && !!state.wallpaper.custom;
}

function wpApplyVisuals() {
  const w = state.wallpaper;
  const media = $("wallpaperMedia");
  const scrim = $("wallpaperScrim");
  if (media) {
    media.style.setProperty("--wp-blur", `${w.blur}px`);
    media.style.setProperty("--wp-px", `${w.posX}%`);
    media.style.setProperty("--wp-py", `${w.posY}%`);
    media.classList.toggle("wp-blurred", w.blur > 0);
    if (!w.scene?.heldImage) {
      media.dataset.fit = w.fit;
      const layer = $("wallpaperLayer");
      if (layer) layer.classList.toggle("wp-contain", w.fit === "contain");
      const backdrop = $("wallpaperBackdrop");
      if (backdrop) {
        const src = isCustom()
          ? `/api/wallpaper/custom/${encodeURIComponent(w.custom)}`
          : w.id ? `/api/wallpaper/preview/${encodeURIComponent(w.id)}` : "";
        backdrop.style.backgroundImage = src ? `url("${src}")` : "";
      }
    }
    // 场景是 canvas：把 iframe 本身放大到 116%（画布按放大后的尺寸渲染，仍是 1:1 像素），
    // 再用 translate 做取景偏移——绝不 scale()，否则 canvas 被拉伸重采样，画面发糊
    const frame = media.querySelector("iframe");
    if (frame) {
      const grow = 16;
      frame.style.width = `${100 + grow}%`;
      frame.style.height = `${100 + grow}%`;
      frame.style.marginLeft = `${-grow / 2}%`;
      frame.style.marginTop = `${-grow / 2}%`;
      const dx = ((50 - w.posX) / 50) * (grow / 2 - 1);
      const dy = ((50 - w.posY) / 50) * (grow / 2 - 1);
      frame.style.transform = dx === 0 && dy === 0 ? "none" : `translate(${dx.toFixed(2)}%, ${dy.toFixed(2)}%)`;
    }
  }
  if (scrim) scrim.style.opacity = String(w.scrim / 100);
}

function wpSetUi() {
  const w = state.wallpaper;
  const enabledEl = $("chkWpEnabled");
  if (enabledEl) enabledEl.checked = !!w.enabled;

  document.body.classList.toggle("wp-on", !!w.enabled && (isCustom() || !!w.item.id));
  syncMaterialAppearance();

  if (!w.pane) w.pane = w.source === "custom" ? "custom" : "we";
  const customSource = w.source === "custom";
  const paneCustom = w.pane === "custom";
  const badge = $("wallpaperSourceBadge");
  if (badge) {
    if (customSource || paneCustom) badge.textContent = w.custom ? "我的图片" : "未上传";
    else {
      const we = w.we || {};
      if (we.installed) badge.textContent = `WE ${we.count || 0} 张`;
      else badge.textContent = "未检测到";
    }
  }

  const wePane = $("wpWePane");
  if (wePane) wePane.classList.toggle("hidden", paneCustom);
  const customPane = $("wpCustomPane");
  if (customPane) customPane.classList.toggle("hidden", !paneCustom);
  document.querySelectorAll("[data-wp-src]").forEach((b) => {
    b.classList.toggle("is-active", (b.dataset.wpSrc === "custom") === paneCustom);
    b.setAttribute("aria-selected", String((b.dataset.wpSrc === "custom") === paneCustom));
  });

  const customThumb = $("wpCustomThumb");
  if (customThumb) {
    if (w.custom) {
      customThumb.style.backgroundImage = `url("/api/wallpaper/custom/${encodeURIComponent(w.custom)}")`;
      customThumb.style.display = "";
    } else {
      customThumb.style.backgroundImage = "none";
      customThumb.style.display = "";
    }
  }
  if ($("wpCustomTitle")) $("wpCustomTitle").textContent = w.custom ? "我的图片" : "还没有上传图片";
  if ($("wpCustomSub")) {
    $("wpCustomSub").textContent = w.custom
      ? "支持拖拽或 Ctrl+V 更换"
      : "JPG/PNG/WebP · 也可拖进来或 Ctrl+V";
  }

  const item = w.item || {};
  const row = $("wpCurrentRow");
  if (row) row.classList.toggle("hidden", !item.id);
  if (item.id) {
    if ($("wpCurrentTitle")) $("wpCurrentTitle").textContent = item.title || item.id;
    if ($("wpCurrentSub")) {
      const bits = [item.kindLabel || "壁纸"];
      if (item.sizeMB) bits.push(`${item.sizeMB} MB`);
      if (item.heavy) bits.push("较重");
      $("wpCurrentSub").textContent = bits.join(" · ");
    }
    const thumb = $("wpCurrentThumb");
    if (thumb) {
      thumb.style.backgroundImage = `url("/api/wallpaper/preview/${encodeURIComponent(item.id)}")`;
      thumb.style.display = item.hasPreview === false ? "none" : "";
    }
  }

  const hint = $("wpEmptyHint");
  if (hint) {
    const we = w.we || {};
    const noLibrary = w.loadedList && !(we.count > 0);
    hint.classList.toggle("hidden", !noLibrary);
    hint.textContent = noLibrary
      ? "未检测到 Wallpaper Engine 壁纸库。需要 Steam 里安装过 Wallpaper Engine，并在创意工坊订阅过壁纸。"
      : "";
  }

  const controls = $("wpControls");
  if (controls) controls.classList.toggle("hidden", !(item.id || w.custom));
  const fpsRow = $("wpFpsRow");
  if (fpsRow) fpsRow.classList.toggle("hidden", customSource);
  const fitIsScene = w.source !== "custom" && (w.item || {}).type === "scene";
  if (fitIsScene && w.fit === "contain") w.fit = "cover";
  document.querySelectorAll("[data-wp-fit]").forEach((b) => {
    if (b.dataset.wpFit === "contain") b.classList.toggle("hidden", !!fitIsScene);
    b.classList.toggle("is-active", b.dataset.wpFit === w.fit);
  });

  const setRange = (id, val, label, suffix) => {
    const el = $(id);
    if (el) el.value = String(val);
    const lab = $(label);
    if (lab) lab.textContent = `${val}${suffix}`;
  };
  setRange("wpScrimRange", w.scrim, "wpScrimVal", "%");
  setRange("wpPosXRange", w.posX, "wpPosXVal", "");
  setRange("wpPosYRange", w.posY, "wpPosYVal", "");
  if ($("wpPosXVal")) $("wpPosXVal").textContent = wpPosLabel(w.posX);
  if ($("wpPosYVal")) $("wpPosYVal").textContent = wpPosLabel(w.posY);
  setRange("wpBlurRange", w.blur, "wpBlurVal", "px");
  setRange("wpFpsRange", w.fps, "wpFpsVal", "fps");

  const pauseEl = $("chkWpPause");
  if (pauseEl) pauseEl.checked = !!w.pauseOnTask;

  const countEl = $("wpPickerCount");
  if (countEl) countEl.textContent = `${w.items.length} 张`;
}

function wpTeardown() {
  const w = state.wallpaper;
  const media = $("wallpaperMedia");
  const video = media?.querySelector("video");
  if (video) {
    video.pause();
    video.removeAttribute("src");
    video.load();
  }
  try { w.scene?.frame.contentWindow.__wp?.release(); } catch (_) {}
  if (w.scene) window.clearTimeout(w.scene.timer);
  w.scene = null;
  $("wpSceneStatus").textContent = "";
  if (media) media.replaceChildren();
  w.mounted = false;
  w.mountedId = "";
  w.fallback = false;
  w.paused = false;
}

function wpPreviewUrl(item) {
  return item.hasPreview && item.id ? `/api/wallpaper/preview/${encodeURIComponent(item.id)}` : "";
}

function wpFallback(reason) {
  const w = state.wallpaper;
  const media = $("wallpaperMedia");
  if (!media || w.fallback) return;
  w.fallback = true;
  const scene = w.scene;
  if (scene) {
    window.clearTimeout(scene.timer);
    scene.frame.remove();
    w.scene = null;
  } else {
    media.replaceChildren();
  }
  const previousImage = media.querySelector("img");
  const preview = wpPreviewUrl(w.item || {});
  const fallback = preview ? "已回退为静态预览图" : previousImage ? "已保留上一张图片" : "无可用预览图";
  if (preview && previousImage?.getAttribute("src") !== preview) {
    const img = document.createElement("img");
    img.alt = "";
    if (previousImage) {
      img.addEventListener("load", () => {
        if (img.parentNode !== media) return;
        previousImage.remove();
        wpApplyVisuals();
      }, { once: true });
    }
    media.prepend(img);
    img.src = preview;
  }
  if (scene) {
    $("wpSceneStatus").textContent =
      `${reason === "场景壁纸加载超时" ? reason : "场景壁纸加载失败"}，${fallback}`;
  }
  appendLogLine("--:--:--", `[壁纸] ${reason}，${fallback}`, "warning");
}

function wpMount() {
  const w = state.wallpaper;
  const media = $("wallpaperMedia");
  const layer = $("wallpaperLayer");
  if (!media || !layer) return;

  const isCustom = w.source === "custom" && !!w.custom;
  const mountKey = isCustom ? `custom:${w.custom}` : w.id;

  if (!w.enabled || !mountKey) {
    layer.classList.add("hidden");
    wpTeardown();
    return;
  }

  if (w.mounted && w.mountedId === mountKey) {
    layer.classList.remove("hidden");
    return;
  }

  const item = w.item && w.item.id === w.id ? w.item : {};
  const type = item.type || "";
  const entry = item.entry || "";
  const dirUrl = `/api/wallpaper/dir/${encodeURIComponent(w.id)}`;
  const previousImage = !isCustom && type === "scene" ? media.querySelector("img") : null;
  wpTeardown();

  if (isCustom) {
    const img = document.createElement("img");
    img.alt = "";
    img.src = `/api/wallpaper/custom/${encodeURIComponent(w.custom)}`;
    media.appendChild(img);
    layer.classList.remove("hidden");
    w.mounted = true;
    w.mountedId = mountKey;
    w.paused = false;
    wpApplyVisuals();
    wpSyncPlayback();
    return;
  }

  if (type === "video" && entry) {
    const video = document.createElement("video");
    video.autoplay = true;
    video.loop = true;
    video.muted = true;
    video.playsInline = true;
    video.preload = "auto";
    video.src = `${dirUrl}/${encodeURIComponent(entry)}`;
    video.addEventListener("error", () => {
      if (video.parentNode === media) wpFallback("视频无法解码（可能是 HEVC/不支持的编码）");
    });
    media.appendChild(video);
    video.play().catch(() => {});
  } else if (type === "scene") {
    if (previousImage?.naturalWidth) {
      media.appendChild(previousImage);
    } else {
      const preview = wpPreviewUrl(item);
      if (preview) {
        const img = document.createElement("img");
        img.alt = "";
        img.src = preview;
        media.appendChild(img);
      }
    }
    const frame = document.createElement("iframe");
    frame.className = "wp-scene-pending";
    frame.setAttribute("scrolling", "no");
    frame.setAttribute("title", "wallpaper");
    const sceneDpr = Math.min(2, Math.max(1, Number(window.devicePixelRatio) || 1));
    frame.src = `/wallpaper.html?id=${encodeURIComponent(w.id)}&fit=${encodeURIComponent(w.fit)}&fps=${w.fps}&dpr=${sceneDpr}`;
    const scene = { frame, timer: 0, heldImage: previousImage?.naturalWidth ? previousImage : null };
    w.scene = scene;
    $("wpSceneStatus").textContent = "正在加载场景壁纸…";
    scene.timer = window.setTimeout(() => {
      if (w.scene === scene) wpFallback("场景壁纸加载超时");
    }, WP_SCENE_TIMEOUT_MS);
    media.appendChild(frame);
  } else if (type === "image" && entry) {
    const img = document.createElement("img");
    img.alt = "";
    img.src = `${dirUrl}/${encodeURIComponent(entry)}`;
    media.appendChild(img);
  } else {
    wpFallback("该壁纸类型暂不支持动态渲染");
  }

  layer.classList.remove("hidden");
  w.mounted = true;
  w.mountedId = mountKey;
  w.paused = false;
  wpApplyVisuals();
  wpSyncPlayback();
}

function wpSetPaused(paused, silent) {
  const w = state.wallpaper;
  if (!w) return;
  // A task-state update must not restart animation during a resize gesture.
  const next = !!paused || document.body.classList.contains("wp-dragging");
  if (w.paused === next) return;
  w.paused = next;
  const media = $("wallpaperMedia");
  if (!media) return;
  const video = media.querySelector("video");
  if (video) {
    if (next) video.pause();
    else video.play().catch(() => {});
  }
  const frame = media.querySelector("iframe");
  if (frame && !frame.classList.contains("wp-scene-pending")) {
    try {
      const api = frame.contentWindow && frame.contentWindow.__wp;
      if (api) (next ? api.pause() : api.resume());
    } catch (_) {}
  }
  if (!silent) showToast(next ? "壁纸已暂停" : "壁纸已恢复");
}

async function wpLoadList(force = false) {
  const w = state.wallpaper;
  try {
    const res = await api("/api/wallpaper/list" + (force ? "?refresh=1" : ""));
    w.items = Array.isArray(res.items) ? res.items : [];
    w.we = res.we && typeof res.we === "object" ? res.we : {};
    w.loadedList = true;
    if (!w.item || !w.item.id) {
      const found = w.items.find((it) => it.id === w.id) || null;
      if (found) w.item = found;
    } else {
      const fresh = w.items.find((it) => it.id === w.item.id);
      if (fresh) w.item = fresh;
    }
    if (w.enabled && w.source === "we" && (!w.item || !w.item.id) && w.items.length) {
      const fallback = w.items[0];
      w.id = fallback.id;
      w.item = fallback;
      wpMount();
    }
    wpRenderGrid();
    wpSetUi();
    return res;
  } catch (e) {
    w.loadedList = true;
    showToast("壁纸列表加载失败：" + e.message);
    wpSetUi();
    return null;
  }
}

function wpRenderGrid() {
  const grid = $("wpGrid");
  if (!grid) return;
  const w = state.wallpaper;
  grid.innerHTML = "";
  for (const it of w.items) {
    const tile = document.createElement("button");
    tile.type = "button";
    tile.className = "wp-tile" + (it.id === w.id ? " active" : "");
    tile.dataset.wpId = it.id;
    tile.title = `${it.title || it.id}（${it.kindLabel || "壁纸"}${it.sizeMB ? ` · ${it.sizeMB} MB` : ""}）`;

    const shot = document.createElement("div");
    shot.className = "wp-tile-shot";
    if (it.hasPreview) {
      const img = document.createElement("img");
      img.loading = "lazy";
      img.alt = "";
      img.src = `/api/wallpaper/preview/${encodeURIComponent(it.id)}`;
      shot.appendChild(img);
    } else {
      shot.textContent = it.kindLabel || "壁纸";
    }

    const name = document.createElement("div");
    name.className = "wp-tile-name";
    name.textContent = it.title || it.id;

    const sub = document.createElement("div");
    sub.className = "wp-tile-sub";
    const bits = [it.kindLabel || "壁纸"];
    if (it.sizeMB) bits.push(`${it.sizeMB} MB`);
    if (it.current) bits.push("桌面在用");
    if (it.heavy) bits.push("较重");
    sub.textContent = bits.join(" · ");

    tile.appendChild(shot);
    tile.appendChild(name);
    tile.appendChild(sub);
    grid.appendChild(tile);
  }
  const countEl = $("wpPickerCount");
  if (countEl) countEl.textContent = `${w.items.length} 张`;
}

async function wpSelect(id) {
  const w = state.wallpaper;
  if (!id) return;
  try {
    const res = await api("/api/wallpaper/select", "POST", { id, enabled: true });
    if (res.config) {
      acceptWallpaperConfig(res.config);
      readWallpaperConfig(res.config);
    }
    w.enabled = true;
    w.source = "we";
    w.pane = "we";
    w.id = id;
    w.item = res.item && res.item.id ? res.item : (w.items.find((it) => it.id === id) || {});
    w.mountedId = "";
    wpSetUi();
    wpMount();
    wpApplyVisuals();
    wpRenderGrid();
    showToast(`壁纸已切换：${w.item.title || id}`);
  } catch (e) {
    showToast("切换壁纸失败：" + e.message);
  }
}

async function wpToggleEnabled(on) {
  const w = state.wallpaper;
  const want = !!on;
  if (want && !w.id && !isCustom()) {
    if (!w.items.length) await wpLoadList(false);
    const first = w.items[0];
    if (!first) {
      showToast("没有可用的壁纸：未检测到 Wallpaper Engine 壁纸库");
      if ($("chkWpEnabled")) $("chkWpEnabled").checked = false;
      return;
    }
    await wpSelect(first.id);
    return;
  }
  w.enabled = want;
  wpSetUi();
  if (want) {
    wpMount();
  } else {
    wpSetPaused(true, true);
    wpTeardown();
    const layer = $("wallpaperLayer");
    if (layer) layer.classList.add("hidden");
  }
  await wpSaveConfig({ enabled: want });
  wpApplyVisuals();
  wpSyncPlayback();
}

let wpConfigSaveQueue = Promise.resolve();

function wpSaveConfig(patch) {
  wpConfigSaveQueue = wpConfigSaveQueue.then(async () => {
    try {
      const res = await api("/api/wallpaper/config", "POST", patch);
      if (res.config) acceptWallpaperConfig(res.config);
      flashAutoSaved();
      return res;
    } catch (e) {
      showToast("壁纸设置保存失败：" + e.message);
      return null;
    }
  });
  return wpConfigSaveQueue;
}

async function wpSetFitMode(fit) {
  const w = state.wallpaper;
  const next = ["cover", "contain", "stretch"].includes(String(fit)) ? String(fit) : "cover";
  if (next === w.fit) return;
  w.fit = next;
  w.mountedId = "";
  wpSetUi();
  wpMount();
  wpApplyVisuals();
  await wpSaveConfig({ fit: next });
}

async function wpSwitchSource(source) {
  const w = state.wallpaper;
  const want = source === "custom" ? "custom" : "we";

  // 先切"界面面板"，与"当前用的是谁"解耦：
  // 没传过图时也必须能进「我的图片」面板，否则上传按钮永远看不到（鸡生蛋问题）
  w.pane = want;
  if (want === "custom" && !w.custom) {
    wpSetUi();
    showToast("点「上传图片」选一张，或直接把图拖进来 / Ctrl+V 粘贴");
    return;
  }

  if (want === "we") {
    if (!w.id) {
      if (!w.items.length) await wpLoadList(false);
      if (w.pane !== want) return;
      const first = w.items[0];
      if (!first) {
        wpSetUi();
        showToast("未检测到 Wallpaper Engine 壁纸库，用「我的图片」吧");
        return;
      }
      w.id = first.id;
      w.item = first;
    } else if (!w.item || w.item.id !== w.id) {
      const found = w.items.find((it) => it.id === w.id);
      if (found) w.item = found;
    }
  }

  w.source = want;
  w.enabled = true;
  w.mountedId = "";
  wpSetUi();
  wpMount();
  wpApplyVisuals();
  await wpSaveConfig({ source: want, id: w.id, custom: w.custom });
}

async function wpUploadFile(file) {
  const uploadBtn = $("btnWpUpload");
  if (!file) return;
  if (uploadBtn?.disabled) return;
  if (!file.name || !/\.(png|jpe?g|webp|gif|bmp|avif)$/i.test(file.name)) {
    const ext = (String(file.type || "image/png").split("/")[1] || "png").replace("jpeg", "jpg");
    file = new File([file], `pasted_${Date.now()}.${ext}`, { type: file.type || "image/png" });
  }
  if (file.size > 30 * 1024 * 1024) {
    showToast("图片太大（上限 30MB）");
    return;
  }
  if (uploadBtn) {
    uploadBtn.disabled = true;
    uploadBtn.textContent = "上传中…";
  }
  try {
    const dataUrl = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(new Error("读取文件失败"));
      reader.readAsDataURL(file);
    });
    const res = await api("/api/wallpaper/upload", "POST", { name: file.name, data: dataUrl });
    if (res && res.config) {
      acceptWallpaperConfig(res.config);
      readWallpaperConfig(res.config);
    }
    const w = state.wallpaper;
    w.enabled = true;
    w.pane = "custom";
    w.mountedId = "";
    // 照片默认「完整显示」：面板又窄又高，横图用铺满只会看到一条缝
    w.fit = "contain";
    wpSetUi();
    wpMount();
    wpApplyVisuals();
    await wpSaveConfig({ fit: "contain" });
    showToast("背景已换成你自己的图片（完整显示，可在「适配」里改成铺满）");
  } catch (e) {
    showToast("上传失败：" + e.message);
  } finally {
    if (uploadBtn) {
      uploadBtn.disabled = false;
      uploadBtn.textContent = "上传图片";
    }
  }
}

function wpSetPickerOpen(open) {
  const w = state.wallpaper;
  const picker = $("wpPicker");
  const btn = $("btnWpOpenPicker");
  const txt = $("btnWpOpenPickerText");
  w.pickerOpen = !!open;
  if (picker) picker.classList.toggle("open", !!open);
  if (btn) btn.setAttribute("aria-expanded", open ? "true" : "false");
  if (txt) txt.textContent = open ? "收起" : "更换";
}

function bindWallpaperEvents() {
  const card = $("wallpaperCard");
  const cardHead = $("wpCardHeader");
  if (card && cardHead) {
    new MutationObserver(() => {
      cardHead.setAttribute("aria-expanded", String(!card.classList.contains("collapsed")));
    }).observe(card, { attributes: true, attributeFilter: ["class"] });
    cardHead.addEventListener("click", () => {
      card.classList.toggle("collapsed");
      cardHead.setAttribute("aria-expanded", String(!card.classList.contains("collapsed")));
      if (!card.classList.contains("collapsed") && !state.wallpaper.loadedList) wpLoadList(false);
    });
  }

  document.querySelectorAll("[data-wp-fit]").forEach((btn) => {
    btn.addEventListener("click", () => wpSetFitMode(btn.dataset.wpFit));
  });

  document.querySelectorAll("[data-wp-src]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.wpSrc === "custom" ? "custom" : "we";
      // 比 pane（界面选中的面板），不是 source（当前在用的背景）：
      // 没传图时 source 仍是 we，若比 source 就会卡在「我的图片」切不回来
      const current = state.wallpaper.pane || state.wallpaper.source;
      if (next !== current) wpSwitchSource(next);
    });
  });

  // 拖拽 / 粘贴：系统选择框打不开时也能换背景
  const shell = document.querySelector(".app-shell");
  const dropHint = $("wpDropHint");
  let dragDepth = 0;
  const pickImage = (list) => Array.prototype.find.call(list || [], (f) => f && /^image\//.test(f.type || ""));
  if (shell) {
    shell.addEventListener("dragenter", (e) => {
      if (modalStateIsOpen()) return;
      if (!e.dataTransfer || !Array.prototype.includes.call(e.dataTransfer.types || [], "Files")) return;
      dragDepth += 1;
      if (dropHint) dropHint.classList.add("show");
    });
    shell.addEventListener("dragover", (e) => {
      if (modalStateIsOpen() || !Array.from(e.dataTransfer?.types || []).includes("Files")) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "copy";
    });
    shell.addEventListener("dragleave", () => {
      dragDepth = Math.max(0, dragDepth - 1);
      if (!dragDepth && dropHint) dropHint.classList.remove("show");
    });
    shell.addEventListener("drop", (e) => {
      if (modalStateIsOpen() || !Array.from(e.dataTransfer?.types || []).includes("Files")) return;
      e.preventDefault();
      dragDepth = 0;
      if (dropHint) dropHint.classList.remove("show");
      const file = pickImage(e.dataTransfer.files);
      if (file) wpUploadFile(file);
      else showToast("拖进来的得是图片（JPG/PNG/WebP/GIF）");
    });
  }
  document.addEventListener("paste", (e) => {
    // QR dialogs and editable fields own their clipboard contents.
    if (!$("tab-settings")?.classList.contains("active") || card?.classList.contains("collapsed")) return;
    if (e.target.closest?.("input, textarea, [contenteditable=true]") || modalStateIsOpen()) return;
    const items = (e.clipboardData && e.clipboardData.items) || [];
    for (const item of items) {
      if (item.type && item.type.indexOf("image/") === 0) {
        const file = item.getAsFile && item.getAsFile();
        if (file) {
          e.preventDefault();
          wpUploadFile(file);
          return;
        }
      }
    }
  });

  const uploadBtn = $("btnWpUpload");
  const fileInput = $("wpFileInput");
  if (uploadBtn && fileInput) {
    uploadBtn.addEventListener("click", () => fileInput.click());
    fileInput.addEventListener("change", () => {
      const file = fileInput.files && fileInput.files[0];
      fileInput.value = "";
      if (file) wpUploadFile(file);
    });
  }

  const enabledEl = $("chkWpEnabled");
  if (enabledEl) enabledEl.addEventListener("change", () => wpToggleEnabled(enabledEl.checked));

  const openBtn = $("btnWpOpenPicker");
  if (openBtn) {
    openBtn.addEventListener("click", async () => {
      const next = !state.wallpaper.pickerOpen;
      wpSetPickerOpen(next);
      if (!next) return;
      if (!state.wallpaper.loadedList) await wpLoadList(false);
      else wpRenderGrid();
    });
  }
  const refreshBtn = $("btnWpRefresh");
  if (refreshBtn) {
    refreshBtn.addEventListener("click", async () => {
      refreshBtn.disabled = true;
      await wpLoadList(true);
      refreshBtn.disabled = false;
      showToast(`已刷新，共 ${state.wallpaper.items.length} 张壁纸`);
    });
  }

  const grid = $("wpGrid");
  if (grid) {
    grid.addEventListener("click", (ev) => {
      const tile = ev.target && ev.target.closest ? ev.target.closest(".wp-tile") : null;
      if (!tile) return;
      const id = tile.dataset.wpId;
      if (id) wpSelect(id);
    });
  }

  const bindRange = (id, key, labelId, suffix, lo, hi, saveKey, fmt) => {
    const el = $(id);
    if (!el) return;
    const label = (val) => (fmt ? fmt(val) : `${val}${suffix}`);
    el.addEventListener("input", () => {
      const val = wpClamp(el.value, lo, hi, state.wallpaper[key]);
      state.wallpaper[key] = val;
      const lab = $(labelId);
      if (lab) lab.textContent = label(val);
      wpApplyVisuals();
    });
    el.addEventListener("change", () => {
      const patch = {};
      patch[saveKey || key] = state.wallpaper[key];
      wpSaveConfig(patch);
      if (key === "fps") {
        try { state.wallpaper.scene?.frame.contentWindow.__wp?.setFps(state.wallpaper.fps); } catch (_) {}
      }
    });
  };
  bindRange("wpScrimRange", "scrim", "wpScrimVal", "%", 0, 90);
  bindRange("wpPosXRange", "posX", "wpPosXVal", "", 0, 100, "pos_x", wpPosLabel);
  bindRange("wpPosYRange", "posY", "wpPosYVal", "", 0, 100, "pos_y", wpPosLabel);
  bindRange("wpBlurRange", "blur", "wpBlurVal", "px", 0, 30);
  bindRange("wpFpsRange", "fps", "wpFpsVal", "fps", 10, 60);

  const pauseEl = $("chkWpPause");
  if (pauseEl) {
    pauseEl.addEventListener("change", async () => {
      state.wallpaper.pauseOnTask = !!pauseEl.checked;
      await wpSaveConfig({ pause_on_task: state.wallpaper.pauseOnTask });
      wpSyncPlayback();
    });
  }

  window.addEventListener("message", (ev) => {
    if (ev.origin !== location.origin) return;
    const data = ev.data || {};
    const w = state.wallpaper;
    const scene = w.scene;
    if (!w.enabled || !scene || ev.source !== scene.frame.contentWindow || data.id !== w.id) return;
    if (data.type === "wp-ready") {
      if (!scene.frame.classList.contains("wp-scene-pending")) return;
      window.clearTimeout(scene.timer);
      if (w.paused) scene.frame.contentWindow.__wp?.pause();
      scene.frame.parentElement.querySelector("img")?.remove();
      scene.heldImage = null;
      wpApplyVisuals();
      scene.frame.classList.remove("wp-scene-pending");
      $("wpSceneStatus").textContent = "";
    } else if (data.type === "wp-error") {
      wpFallback(data.message || "场景渲染失败");
    }
  });
  document.addEventListener("visibilitychange", wpSyncPlayback);
  let resizeTimer;
  window.addEventListener("resize", () => {
    windowResizePending = true;
    syncWindowDragPause();
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      windowResizePending = false;
      syncWindowDragPause();
    }, 150);
  });
}

function modalStateIsOpen() {
  return Array.from(document.querySelectorAll(".modal, .modal-overlay"))
    .some((modal) => !modal.classList.contains("hidden"));
}

function initWallpaper(bootstrap) {
  const data = bootstrap || {};
  readWallpaperConfig(data.config || {});
  const cur = data.wallpaper_current;
  state.wallpaper.item = cur && cur.id && cur.source !== "custom" ? cur : {};
  state.wallpaper.we = data.wallpaper_we && typeof data.wallpaper_we === "object" ? data.wallpaper_we : {};
  wpSetUi();
  wpApplyVisuals();
  if (isCustom() || cur?.id) wpMount();
  if (state.wallpaper.enabled && state.wallpaper.source === "we") wpLoadList(false).then(wpMount);
}

