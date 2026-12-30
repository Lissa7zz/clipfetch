const token = document.querySelector('meta[name="clipfetch-token"]')?.content || "";
const state = {
  result: null,
  batchResults: [],
  jobs: new Map(),
  previousStatuses: new Map(),
  jobNodes: new Map(),
  jobHashes: new Map(),
  taskNodes: new Map(),
  taskHashes: new Map(),
  batchOutcomes: [],
  joinedJobs: new Map(),
  resultMode: "video",
  previewImages: [],
  previewIndex: 0,
  filter: "all",
  pollTimer: null,
  polling: false,
  pollInFlight: false,
  pollFailures: 0,
  lastSnapshotAt: 0,
  parsing: false,
  parseTasks: [],
  parsePollTimer: null,
  parseStartedAt: 0,
  parseCancelled: false,
  busyDownload: false,
  exited: false,
  settings: { save_dir: "", cookie_file: "", auto_open: false, notifications: true, max_workers: 2 },
  jobsTotal: 0,
  activeCount: 0,
};

const elements = {
  form: document.querySelector("#parse-form"),
  input: document.querySelector("#link-input"),
  parseButton: document.querySelector("#parse-button"),
  pasteButton: document.querySelector("#paste-button"),
  parseProgress: document.querySelector("#parse-progress"),
  parseStage: document.querySelector("#parse-stage"),
  parseElapsed: document.querySelector("#parse-elapsed"),
  parseCancel: document.querySelector("#parse-cancel"),
  message: document.querySelector("#parse-message"),
  batchTray: document.querySelector("#batch-tray"),
  parseSkeleton: document.querySelector("#parse-skeleton"),
  resultSection: document.querySelector("#result-section"),
  resultCard: document.querySelector("#result-card"),
  saveDir: document.querySelector("#save-dir"),
  chooseFolder: document.querySelector("#choose-folder"),
  quitButton: document.querySelector("#quit-button"),
  settingsButton: document.querySelector("#settings-button"),
  taskCenterButton: document.querySelector("#task-center-button"),
  topTaskBadge: document.querySelector("#top-task-badge"),
  moreButton: document.querySelector("#more-button"),
  morePopover: document.querySelector("#more-popover"),
  menuSettings: document.querySelector("#menu-settings"),
  diagnosticsButton: document.querySelector("#diagnostics-button"),
  menuUpdate: document.querySelector("#menu-update"),
  queueCount: document.querySelector("#queue-count"),
  queueEmpty: document.querySelector("#queue-empty"),
  jobList: document.querySelector("#job-list"),
  queueOverflow: document.querySelector("#queue-overflow"),
  openTaskCenter: document.querySelector("#open-task-center"),
  showAllRailJobs: document.querySelector("#show-all-rail-jobs"),
  toast: document.querySelector("#toast"),
  runtimeStatus: document.querySelector("#runtime-status"),
  statusDot: document.querySelector(".status-dot"),
  mobileProgress: document.querySelector("#mobile-progress"),
  mobileProgressTitle: document.querySelector("#mobile-progress-title"),
  mobileProgressStage: document.querySelector("#mobile-progress-stage"),
  mobileProgressPercent: document.querySelector("#mobile-progress-percent"),
  mobileProgressBar: document.querySelector("#mobile-progress-bar"),
  mobilePrimaryAction: document.querySelector("#mobile-primary-action"),
  settingsDialog: document.querySelector("#settings-dialog"),
  settingsForm: document.querySelector("#settings-form"),
  settingSaveDir: document.querySelector("#setting-save-dir"),
  settingCookieFile: document.querySelector("#setting-cookie-file"),
  settingAutoOpen: document.querySelector("#setting-auto-open"),
  settingNotifications: document.querySelector("#setting-notifications"),
  settingWorkers: document.querySelector("#setting-workers"),
  settingChooseFolder: document.querySelector("#setting-choose-folder"),
  chooseCookieFile: document.querySelector("#choose-cookie-file"),
  settingsVersion: document.querySelector("#settings-version"),
  settingsDiagnostics: document.querySelector("#settings-diagnostics"),
  settingsUpdate: document.querySelector("#settings-update"),
  settingsCancel: document.querySelector("#settings-cancel"),
  diagnosticsDialog: document.querySelector("#diagnostics-dialog"),
  diagnosticsContent: document.querySelector("#diagnostics-content"),
  diagnosticsClose: document.querySelector("#diagnostics-close"),
  diagnosticsCopy: document.querySelector("#diagnostics-copy"),
  diagnosticsLog: document.querySelector("#diagnostics-log"),
  updateCheck: document.querySelector("#update-check"),
  quitDialog: document.querySelector("#quit-dialog"),
  quitDialogCopy: document.querySelector("#quit-dialog-copy"),
  quitBack: document.querySelector("#quit-back"),
  taskCenterDialog: document.querySelector("#task-center-dialog"),
  taskCenterClose: document.querySelector("#task-center-close"),
  taskCenterList: document.querySelector("#task-center-list"),
  taskCenterEmpty: document.querySelector("#task-center-empty"),
  taskCenterCount: document.querySelector("#task-center-count"),
  lightboxDialog: document.querySelector("#lightbox-dialog"),
  lightboxImage: document.querySelector("#lightbox-image"),
  lightboxClose: document.querySelector("#lightbox-close"),
  lightboxPrev: document.querySelector("#lightbox-prev"),
  lightboxNext: document.querySelector("#lightbox-next"),
  lightboxCounter: document.querySelector("#lightbox-counter"),
};

const platformNames = { douyin: "抖音", bilibili: "哔哩哔哩" };
const ACTIVE_JOB_STATUSES = new Set(["queued", "running", "cancelling"]);
const POLL_INTERVAL_MS = 800;
const POLL_MAX_BACKOFF_MS = 5000;
const isActiveJob = (job) => ACTIVE_JOB_STATUSES.has(job.status);
const sleep = (ms) => new Promise((resolve) => window.setTimeout(resolve, ms));

const escapeHtml = (value) =>
  String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");

function icons() {
  if (window.lucide) window.lucide.createIcons({ attrs: { "aria-hidden": "true" } });
}

function showMessage(message, detail = "", tone = "error") {
  elements.message.replaceChildren();
  elements.message.hidden = !message;
  elements.message.dataset.tone = tone;
  if (!message) return;
  const text = document.createElement("strong");
  text.textContent = message;
  elements.message.append(text);
  if (detail) {
    const details = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = "技术详情";
    const pre = document.createElement("pre");
    pre.textContent = detail;
    details.append(summary, pre);
    elements.message.append(details);
  }
}

function setRuntimeStatus(label, offline = false) {
  if (elements.runtimeStatus) elements.runtimeStatus.textContent = label;
  elements.statusDot?.classList.toggle("offline", offline);
}

let toastTimer;
function showToast(message, duration = 2600) {
  elements.toast.textContent = message;
  elements.toast.classList.add("visible");
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => elements.toast.classList.remove("visible"), duration);
}

function formatDuration(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return "";
  const rounded = Math.round(seconds);
  const minutes = Math.floor(rounded / 60);
  const remainder = rounded % 60;
  return minutes >= 60
    ? `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}:${String(remainder).padStart(2, "0")}`
    : `${minutes}:${String(remainder).padStart(2, "0")}`;
}

function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return "";
  const units = ["B", "KB", "MB", "GB"];
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  const number = bytes / 1024 ** index;
  return `${number >= 10 || index === 0 ? number.toFixed(0) : number.toFixed(1)} ${units[index]}`;
}

const formatSpeed = (bytes) => (formatBytes(bytes) ? `${formatBytes(bytes)}/s` : "");
function formatEta(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return "";
  return seconds < 60 ? `剩余 ${Math.ceil(seconds)} 秒` : `剩余 ${Math.ceil(seconds / 60)} 分钟`;
}

async function requestJson(url, options = {}) {
  const controller = new AbortController();
  const timeoutMs = Number(options.timeoutMs || 45000);
  const timeout = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, {
      ...options,
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        "X-ClipFetch-Token": token,
        ...(options.headers || {}),
      },
    });
    let payload;
    try {
      payload = await response.json();
    } catch {
      throw new Error("程序返回了无法识别的数据。");
    }
    if (!response.ok || !payload.ok) {
      const error = new Error(payload.error || "请求失败，请稍后重试。");
      error.status = response.status;
      error.code = payload.code;
      error.detail = payload.detail;
      error.payload = payload;
      throw error;
    }
    return payload.data;
  } catch (error) {
    if (error.name === "AbortError") throw new Error("请求超时，请稍后重试。");
    throw error;
  } finally {
    window.clearTimeout(timeout);
  }
}

async function loadSettings() {
  try {
    state.settings = await requestJson("/api/settings");
    elements.saveDir.value = state.settings.save_dir;
  } catch {
    elements.saveDir.value = elements.saveDir.value || document.body.dataset.defaultSaveDir || "";
  }
}

function fillSettingsDialog() {
  elements.settingSaveDir.value = elements.saveDir.value || state.settings.save_dir;
  elements.settingCookieFile.value = state.settings.cookie_file || "";
  elements.settingAutoOpen.checked = Boolean(state.settings.auto_open);
  elements.settingNotifications.checked = state.settings.notifications !== false;
  elements.settingWorkers.value = state.settings.max_workers || 2;
  elements.settingsVersion.textContent = `ClipFetch v${document.body.dataset.version || state.settings.version || ""}`.trim();
}

function openSettings() {
  fillSettingsDialog();
  elements.settingsDialog.showModal();
}

async function saveSettings(event) {
  event.preventDefault();
  try {
    const updated = await requestJson("/api/settings", {
      method: "PATCH",
      body: JSON.stringify({
        save_dir: elements.settingSaveDir.value.trim(),
        cookie_file: elements.settingCookieFile.value.trim(),
        auto_open: elements.settingAutoOpen.checked,
        notifications: elements.settingNotifications.checked,
        max_workers: Number(elements.settingWorkers.value),
      }),
    });
    state.settings = updated;
    elements.saveDir.value = updated.save_dir;
    elements.settingsDialog.close();
    showToast("设置已保存");
    if (updated.notifications && "Notification" in window && Notification.permission === "default") {
      await Notification.requestPermission();
    }
  } catch (error) {
    showToast(error.message);
  }
}

function setParsing(active) {
  state.parsing = active;
  elements.parseButton.disabled = active;
  elements.pasteButton.disabled = active;
  elements.parseProgress.hidden = !active;
  elements.parseSkeleton.hidden = !active || Boolean(state.result);
  document.body.classList.toggle("is-parsing", active);
  const label = elements.parseButton.querySelector("span");
  label.textContent = active ? "正在解析" : "解析内容";
  const icon = elements.parseButton.querySelector("svg");
  if (icon) icon.classList.toggle("spin", active);
  if (active) {
    state.parseStartedAt = performance.now();
    window.clearInterval(state.parsePollTimer);
    state.parsePollTimer = window.setInterval(() => {
      elements.parseElapsed.textContent = `已用时 ${((performance.now() - state.parseStartedAt) / 1000).toFixed(1)} 秒`;
    }, 100);
  } else {
    window.clearInterval(state.parsePollTimer);
    state.parsePollTimer = null;
  }
}

function setParseStage(stage) {
  elements.parseStage.textContent = stage || "正在解析";
}

function inputLines(text) {
  return text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
}

async function pollParseTask(taskId) {
  while (!state.parseCancelled) {
    const task = await requestJson(`/api/parse/${encodeURIComponent(taskId)}`);
    setParseStage(task.stage || "正在解析");
    if (["completed", "failed", "cancelled"].includes(task.status)) return task;
    await sleep(320);
  }
  return { id: taskId, status: "cancelled", error: "解析已取消" };
}

async function parseLink(event) {
  event.preventDefault();
  if (state.parsing || state.exited) return;
  const text = elements.input.value.trim();
  showMessage("");
  if (!text) {
    showMessage("请先粘贴抖音或哔哩哔哩的分享链接。");
    elements.input.focus();
    return;
  }
  state.parseCancelled = false;
  state.parseTasks = [];
  state.batchOutcomes = [];
  setParsing(true);
  setParseStage("正在创建解析任务");
  try {
    const lines = inputLines(text);
    if (lines.length > 1) {
      const batch = await requestJson("/api/parse-batch", {
        method: "POST",
        body: JSON.stringify({ lines }),
      });
      state.parseTasks = (batch.tasks || []).map((task, index) => ({ ...task, input: lines[index] }));
    } else {
      const task = await requestJson("/api/parse/start", {
          method: "POST",
          body: JSON.stringify({ text }),
        });
      state.parseTasks = [{ ...task, input: text }];
    }
    const finished = [];
    for (let index = 0; index < state.parseTasks.length; index += 1) {
      if (state.parseCancelled) break;
      const prefix = state.parseTasks.length > 1 ? `批量 ${index + 1}/${state.parseTasks.length} · ` : "";
      setParseStage(`${prefix}${state.parseTasks[index].stage || "正在解析"}`);
      const task = await pollParseTask(state.parseTasks[index].id);
      finished.push({ ...task, input: state.parseTasks[index].input });
    }
    if (state.parseCancelled) {
      showMessage("解析已取消。当前结果会继续保留，可以修改链接后重新开始。", "", "info");
      return;
    }
    const completed = finished.filter((task) => task.status === "completed" && task.result);
    if (!completed.length) {
      const failed = finished.find((task) => task.error);
      const error = new Error(failed?.error || "没有解析到可下载内容。");
      error.detail = failed?.detail || "";
      throw error;
    }
    state.batchResults = completed.map((task) => task.result);
    state.batchOutcomes = finished;
    renderBatchTray();
    renderResult(state.batchResults[0], true);
  } catch (error) {
    if (error.message !== "解析已取消") showMessage(error.message, error.detail, "error");
  } finally {
    setParsing(false);
    icons();
  }
}

async function cancelParsing() {
  state.parseCancelled = true;
  setParseStage("正在取消解析");
  await Promise.allSettled(
    state.parseTasks
      .filter((task) => ["queued", "running"].includes(task.status))
      .map((task) => requestJson(`/api/parse/${encodeURIComponent(task.id)}/cancel`, { method: "POST", body: "{}" })),
  );
  setParsing(false);
  showMessage("解析已取消。当前结果会继续保留，可以修改链接后重新开始。", "", "info");
}

function qualityMeta(quality) {
  if (!quality) return [];
  return [
    quality.codec ? `编码 ${quality.codec}` : "",
    quality.fps ? `${quality.fps} FPS` : "",
    quality.size ? `约 ${formatBytes(quality.size)}` : "",
    quality.has_audio === false ? "无音轨" : "",
  ].filter(Boolean);
}

function selectedImageIndices() {
  return [...elements.resultCard.querySelectorAll("[data-image-index]:checked")].map((input) =>
    Number(input.dataset.imageIndex),
  );
}

function updateImageSelectionSummary() {
  const inputs = [...elements.resultCard.querySelectorAll("[data-image-index]")];
  const selected = inputs.filter((input) => input.checked).length;
  const summary = elements.resultCard.querySelector("#image-selection-summary");
  if (summary) summary.textContent = `已选 ${selected} / ${inputs.length} 张`;
  const button = elements.resultCard.querySelector('[data-download-mode="images"]');
  if (button) {
    if (!button.dataset.joinedJob) {
      button.disabled = selected === 0;
      button.innerHTML = `<i data-lucide="download"></i> 保存所选 ${selected} 张`;
      icons();
    }
  }
  if (typeof updateDestinationPreview === "function") updateDestinationPreview();
  if (typeof updateMobilePrimaryAction === "function") updateMobilePrimaryAction();
}

function setAllImages(selected) {
  elements.resultCard.querySelectorAll("[data-image-index]").forEach((input) => {
    input.checked = selected;
  });
  updateImageSelectionSummary();
}

function renderBatchTray() {
  const outcomes = state.batchOutcomes;
  if (outcomes.length <= 1) {
    elements.batchTray.hidden = true;
    elements.batchTray.innerHTML = "";
    return;
  }
  const completed = outcomes.filter((item) => item.status === "completed" && item.result);
  const failed = outcomes.filter((item) => !(item.status === "completed" && item.result));
  elements.batchTray.hidden = false;
  elements.batchTray.innerHTML = `
    <div class="batch-tray-summary">
      <div><strong>批量解析</strong><span>共 ${outcomes.length} 条 · 成功 ${completed.length} 条${failed.length ? ` · 失败 ${failed.length} 条` : ""}</span></div>
      <span class="batch-progress-pill ${failed.length ? "has-failure" : ""}">${completed.length}/${outcomes.length}</span>
    </div>
    ${failed.length ? `<div class="batch-failures">${failed
      .map((item, index) => {
        const originalIndex = outcomes.indexOf(item);
        const label = item.input?.replace(/^https?:\/\//, "").slice(0, 58) || `第 ${originalIndex + 1} 条`;
        return `<div class="batch-failure-row"><span><i data-lucide="circle-alert"></i><b>${escapeHtml(label)}</b><small>${escapeHtml(item.error || "解析失败")}</small></span><button type="button" class="text-button" data-batch-retry="${originalIndex}">重试</button></div>`;
      })
      .join("")}</div>` : ""}
  `;
  elements.batchTray.querySelectorAll("[data-batch-retry]").forEach((button) => {
    button.addEventListener("click", () => retryBatchOutcome(Number(button.dataset.batchRetry), button));
  });
  icons();
}

async function retryBatchOutcome(index, button) {
  const outcome = state.batchOutcomes[index];
  if (!outcome?.input || state.parsing) return;
  state.parsing = true;
  const previous = button.textContent;
  button.disabled = true;
  button.textContent = "重试中";
  try {
    const started = await requestJson("/api/parse/start", {
      method: "POST",
      body: JSON.stringify({ text: outcome.input }),
    });
    const finished = await pollParseTask(started.id);
    state.batchOutcomes[index] = { ...finished, input: outcome.input };
    if (finished.status === "completed" && finished.result) {
      state.batchResults.push(finished.result);
      renderResult(state.result || finished.result, true);
      showToast("这条链接解析成功，已加入批量结果");
    } else {
      showToast(finished.error || "重试仍未成功");
    }
  } catch (error) {
    showToast(error.message);
  } finally {
    state.parsing = false;
    if (button.isConnected) {
      button.disabled = false;
      button.textContent = previous;
    }
    renderBatchTray();
  }
}

function renderResultLegacy(result, preserveBatch = false) {
  state.result = result;
  if (!preserveBatch) state.batchResults = [result];
  const video = result.video;
  const images = result.images || [];
  const platform = platformNames[result.platform] || result.platform;
  const duration = formatDuration(result.duration);
  const thumbnail = result.thumbnail_proxy
    ? `<img src="${escapeHtml(result.thumbnail_proxy)}" alt="">`
    : "";
  const batchTabs = state.batchResults.length > 1
    ? `<div class="batch-tabs" role="tablist" aria-label="批量解析结果">${state.batchResults
        .map(
          (item, index) => `<button type="button" class="batch-tab ${item === result ? "active" : ""}" data-batch-index="${index}">${index + 1}. ${escapeHtml(item.title)}</button>`,
        )
        .join("")}</div>`
    : "";

  const pills = [];
  if (video) {
    const qualities = video.qualities || [];
    pills.push(`<span class="content-pill">视频 · 最高可用 ${escapeHtml(qualities[0]?.label || "公开画质")}</span>`);
  }
  if (images.length) {
    const coverOnly = images.every((image) => image.role === "article_cover");
    pills.push(`<span class="content-pill images">${coverOnly ? "图文封面" : "图片"} · ${images.length} 张</span>`);
  }

  let options = "";
  if (video) {
    const qualities = video.qualities || [];
    const pages = video.pages || [];
    const qualityOptions = qualities
      .map((quality, index) => {
        const meta = qualityMeta(quality);
        const suffix = meta.length ? ` · ${meta.join(" · ")}` : "";
        return `<option value="${escapeHtml(quality.value)}">${escapeHtml(quality.label)}${escapeHtml(suffix)}</option>`;
      })
      .join("");
    const pageSelector = pages.length > 1
      ? `<div class="page-row"><label for="page-select">分 P</label><select id="page-select" class="page-select">${pages
          .map((page) => `<option value="${page.index}" ${page.index === (video.selected_page || 1) ? "selected" : ""}>P${page.index} · ${escapeHtml(page.title)}</option>`)
          .join("")}</select></div>`
      : "";
    options += `
      <div class="download-row">
        <div class="option-icon"><i data-lucide="clapperboard"></i></div>
        <div class="option-copy">
          <strong>视频</strong>
          <span>合并为 MP4，不重新编码</span>
        </div>
        <select class="quality-select" id="quality-select" aria-label="视频画质">${qualityOptions}</select>
        <button class="download-button" type="button" data-download-mode="video">
          <i data-lucide="download"></i>下载视频
        </button>
      </div>
      ${pageSelector}
      <div class="spec-grid" id="quality-specs"></div>
    `;
  }
  if (images.length) {
    const tiles = images
      .map(
        (image, index) => `
          <label class="image-tile" title="选择第 ${index + 1} 张图片">
            <input type="checkbox" data-image-index="${index}" checked aria-label="选择第 ${index + 1} 张图片">
            <span class="image-placeholder"><i data-lucide="image"></i></span>
            ${image.proxy_url ? `<img src="${escapeHtml(image.proxy_url)}" alt="">` : ""}
            <span class="image-number">${index + 1}</span>
            ${image.role === "article_cover" ? '<span class="image-role">封面</span>' : ""}
          </label>`,
      )
      .join("");
    options += `
      <div class="image-selection-head">
        <div class="option-copy"><strong>图片</strong><span id="image-selection-summary">已选 ${images.length} / ${images.length} 张</span></div>
        <div class="image-selection-actions">
          <button type="button" class="text-button" data-image-select="all">全选</button>
          <button type="button" class="text-button" data-image-select="none">全不选</button>
        </div>
      </div>
      <div class="image-grid">${tiles}</div>
      <button class="download-button images" type="button" data-download-mode="images">
        <i data-lucide="images"></i>保存所选 ${images.length} 张
      </button>
    `;
  }

  elements.resultCard.innerHTML = `
    ${batchTabs}
    <article class="result-card">
      <div class="result-main">
        <div class="cover-wrap">
          ${thumbnail}
          <div class="cover-fallback"><i data-lucide="image"></i></div>
          <span class="source-badge"><i data-lucide="${result.platform === "douyin" ? "music-2" : "tv-minimal-play"}"></i>${escapeHtml(platform)}</span>
        </div>
        <div class="result-info">
          <div class="result-meta">
            ${result.author ? `<span><i data-lucide="user-round"></i>${escapeHtml(result.author)}</span>` : ""}
            ${duration ? `<span><i data-lucide="clock-3"></i>${escapeHtml(duration)}</span>` : ""}
          </div>
          <h2>${escapeHtml(result.title)}</h2>
          <div class="content-pills">${pills.join("")}</div>
        </div>
      </div>
      <div class="download-options">${options}</div>
    </article>
  `;
  elements.resultSection.hidden = false;

  elements.resultCard.querySelectorAll("img").forEach((image) => {
    const removeBroken = () => image.remove();
    image.addEventListener("error", removeBroken);
    if (image.complete && image.naturalWidth === 0) removeBroken();
  });
  elements.resultCard.querySelectorAll("[data-download-mode]").forEach((button) => {
    button.addEventListener("click", () => startDownload(button.dataset.downloadMode, button));
  });
  elements.resultCard.querySelectorAll("[data-image-index]").forEach((input) => {
    input.addEventListener("change", updateImageSelectionSummary);
  });
  elements.resultCard.querySelectorAll("[data-image-select]").forEach((button) => {
    button.addEventListener("click", () => setAllImages(button.dataset.imageSelect === "all"));
  });
  elements.resultCard.querySelectorAll("[data-batch-index]").forEach((button) => {
    button.addEventListener("click", () => renderResult(state.batchResults[Number(button.dataset.batchIndex)], true));
  });
  const qualitySelect = elements.resultCard.querySelector("#quality-select");
  const specs = elements.resultCard.querySelector("#quality-specs");
  const updateSpecs = () => {
    const qualities = video?.qualities || [];
    const selected = qualities.find((item) => String(item.value) === qualitySelect?.value) || qualities[0];
    const resolved = [selected?.width && selected?.height ? `${selected.width}×${selected.height}` : "", ...qualityMeta(selected)];
    specs.innerHTML = resolved.filter(Boolean).map((value) => `<span class="spec-chip">${escapeHtml(value)}</span>`).join("");
  };
  qualitySelect?.addEventListener("change", updateSpecs);
  updateSpecs();
  updateImageSelectionSummary();
  icons();
}

function safePreviewName(value) {
  return String(value || "未命名作品").replace(/[<>:"/\\|?*\u0000-\u001f]/g, "_").trim().slice(0, 64) || "未命名作品";
}

function currentResultMode(result) {
  if (result?.video && result?.images?.length) return state.resultMode === "images" ? "images" : "video";
  return result?.images?.length ? "images" : "video";
}

function joinedKey(result, mode) {
  return `${result?.result_id || "result"}:${mode}`;
}

function selectedImageCount() {
  return elements.resultCard.querySelectorAll("[data-image-index]:checked").length;
}

function updateMobilePrimaryAction() {
  if (!state.result || state.exited || !window.matchMedia("(max-width: 600px)").matches) {
    elements.mobilePrimaryAction.hidden = true;
    return;
  }
  const mode = currentResultMode(state.result);
  const jobId = state.joinedJobs.get(joinedKey(state.result, mode));
  const activeJob = jobId ? state.jobs.get(jobId) : null;
  elements.mobilePrimaryAction.hidden = false;
  elements.mobilePrimaryAction.dataset.mode = mode;
  elements.mobilePrimaryAction.dataset.joinedJob = activeJob ? activeJob.id : "";
  if (activeJob && isActiveJob(activeJob)) {
    elements.mobilePrimaryAction.innerHTML = '<i data-lucide="list-checks"></i><span>已加入队列 · 查看进度</span>';
  } else if (mode === "images") {
    const count = selectedImageCount();
    elements.mobilePrimaryAction.innerHTML = `<i data-lucide="download"></i><span>保存所选 ${count} 张</span>`;
  } else {
    const quality = elements.resultCard.querySelector("#quality-select");
    const label = quality?.selectedOptions?.[0]?.textContent?.split(" · ")[0] || state.result.video?.qualities?.[0]?.label || "最高可用";
    elements.mobilePrimaryAction.innerHTML = `<i data-lucide="download"></i><span>下载 ${escapeHtml(label)}</span>`;
  }
  icons();
}

function openLightbox(index) {
  if (!state.previewImages.length) return;
  state.previewIndex = Math.max(0, Math.min(index, state.previewImages.length - 1));
  elements.lightboxImage.src = state.previewImages[state.previewIndex].proxy_url || "";
  elements.lightboxCounter.textContent = `${state.previewIndex + 1} / ${state.previewImages.length}`;
  elements.lightboxPrev.disabled = state.previewImages.length < 2;
  elements.lightboxNext.disabled = state.previewImages.length < 2;
  if (!elements.lightboxDialog.open) elements.lightboxDialog.showModal();
}

function renderResult(result, preserveBatch = false) {
  state.result = result;
  state.resultMode = currentResultMode(result);
  if (!preserveBatch) state.batchResults = [result];
  state.previewImages = result.images || [];
  const video = result.video;
  const images = result.images || [];
  const mixed = Boolean(video && images.length);
  const mode = state.resultMode;
  const platform = platformNames[result.platform] || result.platform;
  const duration = formatDuration(result.duration);
  const thumbnail = result.thumbnail_proxy ? `<img src="${escapeHtml(result.thumbnail_proxy)}" alt="">` : "";
  const batchTabs = state.batchResults.length > 1
    ? `<div class="batch-tabs" role="tablist" aria-label="批量解析结果">${state.batchResults
        .map((item, index) => `<button type="button" role="tab" aria-selected="${item === result}" class="batch-tab ${item === result ? "active" : ""}" data-batch-index="${index}"><span>${index + 1}</span>${escapeHtml(item.title)}</button>`)
        .join("")}</div>`
    : "";
  const pills = [];
  if (video) pills.push('<span class="content-pill video-type">视频</span>');
  if (images.length) {
    const coverOnly = images.every((image) => image.role === "article_cover");
    pills.push(`<span class="content-pill images">${coverOnly ? "图文封面" : "图片"} · ${images.length}</span>`);
  }
  const modeSwitch = mixed
    ? `<div class="mode-switch" role="tablist" aria-label="选择下载内容"><button type="button" role="tab" aria-selected="${mode === "video"}" class="${mode === "video" ? "active" : ""}" data-result-mode="video"><i data-lucide="clapperboard"></i>视频</button><button type="button" role="tab" aria-selected="${mode === "images"}" class="${mode === "images" ? "active" : ""}" data-result-mode="images"><i data-lucide="images"></i>图片 ${images.length}</button></div>`
    : "";

  let videoPanel = "";
  if (video) {
    const qualities = video.qualities || [];
    const pages = video.pages || [];
    const joinedJobId = state.joinedJobs.get(joinedKey(result, "video"));
    const joinedJob = joinedJobId ? state.jobs.get(joinedJobId) : null;
    const joinedActive = joinedJob && isActiveJob(joinedJob);
    videoPanel = `
      <div class="mode-panel" data-mode-panel="video" ${mode === "video" ? "" : "hidden"}>
        <div class="confirm-row">
          <div class="option-icon"><i data-lucide="clapperboard"></i></div>
          <div class="option-copy"><strong>视频</strong><span>FFmpeg 流复制合并，不重新编码</span></div>
          <select class="quality-select" id="quality-select" aria-label="视频画质">${qualities.map((quality) => `<option value="${escapeHtml(quality.value)}">${escapeHtml(quality.label)}${qualityMeta(quality).length ? ` · ${escapeHtml(qualityMeta(quality).join(" · "))}` : ""}</option>`).join("")}</select>
        </div>
        ${pages.length > 1 ? `<div class="page-row"><label for="page-select">分 P</label><select id="page-select" class="page-select">${pages.map((page) => `<option value="${page.index}" ${page.index === (video.selected_page || 1) ? "selected" : ""}>P${page.index} · ${escapeHtml(page.title)}</option>`).join("")}</select></div>` : ""}
        <div class="selected-spec" id="selected-quality-summary"></div>
        <button class="download-button primary-download ${joinedActive ? "joined" : ""}" type="button" data-download-mode="video" ${joinedActive ? `data-joined-job="${joinedJob.id}"` : ""}>
          <i data-lucide="${joinedActive ? "list-checks" : "download"}"></i>${joinedActive ? "已加入队列 · 查看进度" : "下载视频"}
        </button>
      </div>`;
  }

  let imagePanel = "";
  if (images.length) {
    const joinedJobId = state.joinedJobs.get(joinedKey(result, "images"));
    const joinedJob = joinedJobId ? state.jobs.get(joinedJobId) : null;
    const joinedActive = joinedJob && isActiveJob(joinedJob);
    const tiles = images.map((image, index) => `
      <div class="image-tile">
        <input type="checkbox" data-image-index="${index}" checked aria-label="选择第 ${index + 1} 张图片">
        <button type="button" class="image-preview-button" data-preview-index="${index}" aria-label="预览第 ${index + 1} 张图片">
          <span class="image-placeholder"><i data-lucide="image"></i></span>
          ${image.proxy_url ? `<img loading="lazy" src="${escapeHtml(image.proxy_url)}" alt="">` : ""}
          <span class="image-zoom-hint"><i data-lucide="maximize-2"></i>预览</span>
        </button>
        <span class="image-number">${index + 1}</span>
        ${image.role === "article_cover" ? '<span class="image-role">封面</span>' : ""}
      </div>`).join("");
    imagePanel = `
      <div class="mode-panel" data-mode-panel="images" ${mode === "images" ? "" : "hidden"}>
        <div class="image-selection-head">
          <div class="option-copy"><strong>图片</strong><span id="image-selection-summary">已选 ${images.length} / ${images.length} 张</span></div>
          <div class="image-selection-actions"><button type="button" class="text-button" data-image-select="all">全选</button><button type="button" class="text-button" data-image-select="none">全不选</button></div>
        </div>
        <div class="image-grid">${tiles}</div>
        <button class="download-button primary-download ${joinedActive ? "joined" : ""}" type="button" data-download-mode="images" ${joinedActive ? `data-joined-job="${joinedJob.id}"` : ""}>
          <i data-lucide="${joinedActive ? "list-checks" : "download"}"></i>${joinedActive ? "已加入队列 · 查看进度" : `保存所选 ${images.length} 张`}
        </button>
      </div>`;
  }

  const predicted = mode === "images"
    ? `${safePreviewName(result.title)} [${result.content_id || "images"}] · 已选 ${images.length} 张`
    : `${safePreviewName(result.title)} [${result.content_id || "video"}] ${video?.qualities?.[0]?.label || ""}.mp4`;
  elements.resultCard.innerHTML = `
    ${batchTabs}
    <article class="result-card delivery-card">
      <div class="result-main">
        <div class="cover-wrap">
          ${thumbnail}<div class="cover-fallback"><i data-lucide="image"></i></div>
          <span class="source-badge"><i data-lucide="${result.platform === "douyin" ? "music-2" : "tv-minimal-play"}"></i>${escapeHtml(platform)}</span>
        </div>
        <div class="result-info">
          <div class="result-meta">${result.author ? `<span><i data-lucide="user-round"></i>${escapeHtml(result.author)}</span>` : ""}${duration ? `<span><i data-lucide="clock-3"></i>${escapeHtml(duration)}</span>` : ""}</div>
          <h2>${escapeHtml(result.title)}</h2>
          <div class="content-pills">${pills.join("")}</div>
        </div>
      </div>
      <div class="download-options">${modeSwitch}${videoPanel}${imagePanel}</div>
      <div class="destination-strip">
        <div class="destination-icon"><i data-lucide="folder-check"></i></div>
        <div class="destination-copy"><span>保存到</span><strong id="destination-path">${escapeHtml(elements.saveDir.value || state.settings.save_dir)}</strong><small id="destination-preview">将保存为 ${escapeHtml(predicted)}</small></div>
        <button type="button" class="secondary-button" data-choose-folder><i data-lucide="folder-open"></i>更改</button>
      </div>
    </article>`;
  elements.resultSection.hidden = false;
  document.body.classList.add("has-result");

  elements.resultCard.querySelectorAll("img").forEach((image) => {
    const removeBroken = () => image.remove();
    image.addEventListener("error", removeBroken);
    if (image.complete && image.naturalWidth === 0) removeBroken();
  });
  elements.resultCard.querySelectorAll("[data-batch-index]").forEach((button) => button.addEventListener("click", () => renderResult(state.batchResults[Number(button.dataset.batchIndex)], true)));
  elements.resultCard.querySelectorAll("[data-result-mode]").forEach((button) => button.addEventListener("click", () => {
    state.resultMode = button.dataset.resultMode;
    elements.resultCard.querySelectorAll("[data-result-mode]").forEach((item) => {
      const active = item === button;
      item.classList.toggle("active", active);
      item.setAttribute("aria-selected", String(active));
    });
    elements.resultCard.querySelectorAll("[data-mode-panel]").forEach((panel) => {
      panel.hidden = panel.dataset.modePanel !== state.resultMode;
    });
    updateImageSelectionSummary();
    updateMobilePrimaryAction();
  }));
  elements.resultCard.querySelectorAll("[data-download-mode]").forEach((button) => button.addEventListener("click", () => {
    const joinedId = button.dataset.joinedJob;
    if (joinedId) introTaskCenter(joinedId);
    else startDownload(button.dataset.downloadMode, button);
  }));
  elements.resultCard.querySelectorAll("[data-image-index]").forEach((input) => input.addEventListener("change", () => {
    updateImageSelectionSummary();
    updateDestinationPreview();
  }));
  elements.resultCard.querySelectorAll("[data-image-select]").forEach((button) => button.addEventListener("click", () => setAllImages(button.dataset.imageSelect === "all")));
  elements.resultCard.querySelectorAll("[data-preview-index]").forEach((button) => button.addEventListener("click", () => openLightbox(Number(button.dataset.previewIndex))));
  elements.resultCard.querySelectorAll("[data-choose-folder]").forEach((button) => button.addEventListener("click", chooseFolder));
  const qualitySelect = elements.resultCard.querySelector("#quality-select");
  const updateSelectedSpec = () => {
    const summary = elements.resultCard.querySelector("#selected-quality-summary");
    if (!summary || !qualitySelect) return;
    const selected = (video?.qualities || []).find((item) => String(item.value) === qualitySelect.value) || video?.qualities?.[0];
    const values = [selected?.width && selected?.height ? `${selected.width}×${selected.height}` : "", ...qualityMeta(selected)].filter(Boolean);
    summary.textContent = values.join(" · ") || "使用当前公开接口提供的画质";
    updateDestinationPreview();
    updateMobilePrimaryAction();
  };
  qualitySelect?.addEventListener("change", updateSelectedSpec);
  updateSelectedSpec();
  updateImageSelectionSummary();
  icons();
  updateMobilePrimaryAction();
}

function updateDestinationPreview() {
  if (!state.result) return;
  const preview = elements.resultCard.querySelector("#destination-preview");
  const path = elements.resultCard.querySelector("#destination-path");
  if (path) path.textContent = elements.saveDir.value || state.settings.save_dir;
  if (!preview) return;
  const mode = currentResultMode(state.result);
  if (mode === "images") {
    preview.textContent = `将保存为 ${safePreviewName(state.result.title)} [${state.result.content_id || "images"}] 文件夹 · 已选 ${selectedImageCount()} 张`;
  } else {
    const selected = elements.resultCard.querySelector("#quality-select")?.selectedOptions?.[0];
    const label = selected?.textContent?.split(" · ")[0] || "最佳画质";
    preview.textContent = `将保存为 ${safePreviewName(state.result.title)} [${state.result.content_id || "video"}] ${label}.mp4`;
  }
}

async function pasteFromClipboard() {
  try {
    const text = await navigator.clipboard.readText();
    if (!text) return showToast("剪贴板里没有文字");
    elements.input.value = text;
    elements.input.focus();
  } catch {
    showToast("浏览器没有剪贴板权限，请直接粘贴到输入框");
  }
}

async function chooseFolder() {
  const previous = elements.chooseFolder.innerHTML;
  elements.chooseFolder.disabled = true;
  elements.chooseFolder.innerHTML = '<i data-lucide="loader-circle" class="spin"></i> 选择中';
  icons();
  try {
    const data = await requestJson("/api/choose-folder", {
      method: "POST",
      body: JSON.stringify({ initial: elements.saveDir.value }),
      timeoutMs: 125000,
    });
    if (!data.cancelled && data.path) {
      elements.saveDir.value = data.path;
      state.settings.save_dir = data.path;
      updateDestinationPreview();
    }
  } catch (error) {
    showToast(error.message || "文件夹选择失败，可以直接输入保存路径");
  } finally {
    elements.chooseFolder.disabled = false;
    elements.chooseFolder.innerHTML = previous;
    icons();
  }
}

async function chooseCookieFile() {
  const previous = elements.chooseCookieFile.innerHTML;
  elements.chooseCookieFile.disabled = true;
  elements.chooseCookieFile.innerHTML = '<i data-lucide="loader-circle" class="spin"></i> 选择中';
  icons();
  try {
    const data = await requestJson("/api/choose-cookie-file", { method: "POST", body: "{}", timeoutMs: 125000 });
    if (!data.cancelled && data.path) elements.settingCookieFile.value = data.path;
  } catch (error) {
    showToast(error.message);
  } finally {
    elements.chooseCookieFile.disabled = false;
    elements.chooseCookieFile.innerHTML = previous;
    icons();
  }
}

function broadcastJobsChanged() {
  const channel = state.broadcast;
  channel?.postMessage({ type: "jobs-changed" });
}

async function startDownload(mode, button) {
  if (!state.result || state.busyDownload || state.exited) return;
  const saveDir = elements.saveDir.value.trim();
  if (!saveDir) {
    showToast("请先设置保存位置");
    elements.saveDir.focus();
    return;
  }
  const imageIndices = mode === "images" ? selectedImageIndices() : undefined;
  if (mode === "images" && !imageIndices.length) return showToast("请至少选择一张图片");
  state.busyDownload = true;
  const previous = button.innerHTML;
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  button.innerHTML = '<i data-lucide="loader-circle" class="spin"></i> 正在加入';
  icons();
  try {
    if (state.settings.notifications && "Notification" in window && Notification.permission === "default") {
      Notification.requestPermission().catch(() => {});
    }
    const job = await requestJson("/api/download", {
      method: "POST",
      body: JSON.stringify({
        result_id: state.result.result_id,
        mode,
        quality: elements.resultCard.querySelector("#quality-select")?.value || "best",
        page: Number(elements.resultCard.querySelector("#page-select")?.value || 1),
        save_dir: saveDir,
        image_indices: imageIndices,
      }),
    });
    state.jobs.set(job.id, job);
    state.joinedJobs.set(joinedKey(state.result, mode), job.id);
    state.lastSnapshotAt = 0;
    broadcastJobsChanged();
    await refreshJobs(true);
    startPolling();
    showToast("已加入下载队列");
    button.disabled = false;
    button.removeAttribute("aria-busy");
    button.dataset.joinedJob = job.id;
    button.classList.add("joined");
    button.innerHTML = '<i data-lucide="list-checks"></i> 已加入队列 · 查看进度';
    updateMobilePrimaryAction();
    icons();
  } catch (error) {
    button.disabled = false;
    button.removeAttribute("aria-busy");
    button.innerHTML = previous;
    showToast(error.message);
    icons();
  } finally {
    state.busyDownload = false;
  }
}

function jobIcon(job) {
  if (job.status === "completed") return "check";
  if (job.status === "failed" || job.status === "interrupted") return "circle-alert";
  if (job.status === "cancelled") return "ban";
  if (job.status === "queued") return "clock-3";
  if (job.status === "cancelling") return "loader-circle";
  if (job.mode === "images") return "images";
  return "arrow-down";
}

function jobActionButton(action, label, icon, extraClass = "") {
  return `<button type="button" class="job-action ${extraClass}" data-job-action="${action}"><i data-lucide="${icon}"></i>${label}</button>`;
}

function renderJob(job) {
  const percent = Math.max(0, Math.min(Number(job.percent) || 0, 100));
  let detail = "";
  if (job.status === "running" || job.status === "cancelling") {
    const parts = [];
    if (job.speed) parts.push(formatSpeed(job.speed));
    if (job.eta !== null && job.eta !== undefined) parts.push(formatEta(job.eta));
    if (job.total) parts.push(`共 ${formatBytes(job.total)}`);
    if (job.mode === "images" && job.total_items) {
      parts.push(`${job.downloaded_items || 0}/${job.total_items} 张`);
    }
    detail = parts.join(" · ");
  } else if (job.status === "queued" && job.queue_position) {
    detail = `队列第 ${job.queue_position} 位`;
  }
  let primary = "";
  if (["queued", "running", "cancelling"].includes(job.status)) primary = jobActionButton("cancel", "取消任务", "x", "primary");
  else if (["failed", "cancelled", "interrupted"].includes(job.status)) primary = jobActionButton("retry", "重新尝试", "rotate-ccw", "primary");
  else if (job.output_path) primary = jobActionButton("open-folder", "打开文件夹", "folder-open", "primary");
  const more = [];
  if (job.output_path && job.status !== "queued" && !primary.includes('data-job-action="open-folder"')) more.push(jobActionButton("open-folder", "打开文件夹", "folder-open"));
  if (job.output_path && ["completed", "failed", "cancelled", "interrupted"].includes(job.status)) more.push(jobActionButton("copy-path", "复制路径", "copy"));
  if (!isActiveJob(job)) more.push(jobActionButton("remove", "移除记录", "trash-2", "danger"));
  const errorDetail = job.error_detail
    ? `<details class="job-error-detail"><summary>技术详情${job.error_code ? ` · ${escapeHtml(job.error_code)}` : ""}</summary><pre>${escapeHtml(job.error_detail)}</pre></details>`
    : "";
  return `
    <article class="job-item ${escapeHtml(job.status)} ${escapeHtml(job.mode)}" data-job-id="${escapeHtml(job.id)}" data-status="${escapeHtml(job.status)}">
      <div class="job-top">
        <div class="job-icon ${escapeHtml(job.status)} ${escapeHtml(job.mode)}"><i data-lucide="${jobIcon(job)}"></i></div>
        <div class="job-copy">
          <p class="job-title">${escapeHtml(job.title)}</p>
          <div class="job-status-line"><span class="job-stage">${escapeHtml(job.stage)}</span></div>
        </div>
        <span class="job-percent">${Math.round(percent)}%</span>
      </div>
      <div class="progress-track" role="progressbar" aria-label="${escapeHtml(job.title)}下载进度" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(percent)}"><div class="progress-bar" style="width:${percent}%"></div></div>
      ${job.error ? `<div class="job-detail job-error">${escapeHtml(job.error)}</div>` : detail ? `<div class="job-detail">${escapeHtml(detail)}</div>` : ""}
      ${errorDetail}
      ${job.status === "completed" && job.output_path ? `<div class="job-detail-path">${escapeHtml(job.output_path)}</div>` : ""}
      <div class="job-footer">${primary}${more.length ? `<details class="job-more"><summary aria-label="更多操作"><i data-lucide="ellipsis"></i></summary><div class="job-more-menu">${more.join("")}</div></details>` : ""}</div>
    </article>`;
}

function matchesFilter(job) {
  if (state.filter === "active") return isActiveJob(job);
  if (state.filter === "completed") return job.status === "completed";
  if (state.filter === "failed") return ["failed", "cancelled", "interrupted"].includes(job.status);
  return true;
}

function jobHash(job) {
  return JSON.stringify([
    job.status, job.stage, job.percent, job.speed, job.eta, job.total, job.error,
    job.error_code, job.error_detail, job.output_path, job.downloaded_items,
    job.total_items, job.queue_position,
  ]);
}

function renderJobsLegacy() {
  const all = [...state.jobs.values()].sort((a, b) => {
    const activeDelta = Number(isActiveJob(b)) - Number(isActiveJob(a));
    return activeDelta || Number(b.created_at) - Number(a.created_at);
  });
  const visible = all.filter(matchesFilter);
  const visibleIds = new Set(visible.map((job) => job.id));
  let changed = false;
  for (const [jobId, node] of state.jobNodes) {
    if (!visibleIds.has(jobId)) {
      node.remove();
      state.jobNodes.delete(jobId);
      state.jobHashes.delete(jobId);
    }
  }
  for (const job of visible) {
    const hash = jobHash(job);
    let node = state.jobNodes.get(job.id);
    if (!node || state.jobHashes.get(job.id) !== hash) {
      const template = document.createElement("template");
      template.innerHTML = renderJob(job).trim();
      const next = template.content.firstElementChild;
      if (node) node.replaceWith(next);
      node = next;
      state.jobNodes.set(job.id, node);
      state.jobHashes.set(job.id, hash);
      changed = true;
    }
    elements.jobList.append(node);
  }
  elements.queueCount.textContent = String(state.jobsTotal);
  elements.queueCount.title = `共 ${state.jobsTotal} 个任务，${state.activeCount} 个进行中`;
  const noVisible = visible.length === 0;
  elements.queueEmpty.hidden = !noVisible;
  if (noVisible) {
    const filtered = state.jobsTotal > 0;
    elements.queueEmpty.innerHTML = filtered
      ? '<div class="empty-icon"><i data-lucide="list-filter"></i></div><p>当前筛选没有任务</p><span>切换上方筛选查看其他任务。</span>'
      : '<div class="empty-icon"><i data-lucide="inbox"></i></div><p>还没有下载任务</p><span>解析链接后，选择画质或图片即可开始。</span>';
    changed = true;
  }
  if (changed) icons();
  document.body.classList.toggle("has-active-job", state.activeCount > 0);
  updateMobileProgress(all);
}

function updateMobileProgressLegacy(jobs) {
  const active = jobs.find((job) => ["running", "cancelling"].includes(job.status)) || jobs.find((job) => job.status === "queued");
  const show = Boolean(active) && window.matchMedia("(max-width: 900px)").matches && !state.exited;
  elements.mobileProgress.hidden = !show;
  if (!active) return;
  const percent = Math.max(0, Math.min(Number(active.percent) || 0, 100));
  elements.mobileProgressTitle.textContent = active.title;
  elements.mobileProgressStage.textContent = active.stage;
  elements.mobileProgressPercent.textContent = `${Math.round(percent)}%`;
  elements.mobileProgressBar.style.width = `${percent}%`;
}

function renderJobCollection(container, nodes, hashes, jobs) {
  const ids = new Set(jobs.map((job) => job.id));
  let changed = false;
  for (const [jobId, node] of nodes) {
    if (!ids.has(jobId)) {
      node.remove();
      nodes.delete(jobId);
      hashes.delete(jobId);
    }
  }
  for (const job of jobs) {
    const hash = jobHash(job);
    let node = nodes.get(job.id);
    if (!node || hashes.get(job.id) !== hash) {
      const template = document.createElement("template");
      template.innerHTML = renderJob(job).trim();
      const next = template.content.firstElementChild;
      if (node) node.replaceWith(next);
      node = next;
      nodes.set(job.id, node);
      hashes.set(job.id, hash);
      changed = true;
    }
    container.append(node);
  }
  return changed;
}

function renderJobs() {
  const all = [...state.jobs.values()].sort((a, b) => {
    const activeDelta = Number(isActiveJob(b)) - Number(isActiveJob(a));
    return activeDelta || Number(b.updated_at || b.created_at) - Number(a.updated_at || a.created_at);
  });
  const activeJobs = all.filter(isActiveJob);
  const recentFinished = all.filter((job) => !isActiveJob(job)).slice(0, 3);
  const railJobs = [...activeJobs.slice(0, 2), ...recentFinished].slice(0, 5);
  const railChanged = renderJobCollection(elements.jobList, state.jobNodes, state.jobHashes, railJobs);
  elements.queueEmpty.hidden = railJobs.length > 0;
  elements.queueOverflow.hidden = all.length <= railJobs.length;
  elements.queueCount.textContent = String(state.jobsTotal);
  elements.queueCount.title = `共 ${state.jobsTotal} 个任务，${state.activeCount} 个进行中`;
  const badgeValue = state.activeCount > 0 ? state.activeCount : state.jobsTotal;
  elements.topTaskBadge.textContent = String(badgeValue);
  elements.topTaskBadge.hidden = state.jobsTotal === 0;
  const visible = all.filter(matchesFilter);
  const taskChanged = renderJobCollection(elements.taskCenterList, state.taskNodes, state.taskHashes, visible);
  elements.taskCenterEmpty.hidden = visible.length > 0;
  elements.taskCenterCount.textContent = `${visible.length} / ${state.jobsTotal} 个任务`;
  if (railChanged || taskChanged) icons();
  document.body.classList.toggle("has-active-job", state.activeCount > 0);
  updateMobileProgress(all);
  updateMobilePrimaryAction();
}

function updateMobileProgress(jobs) {
  const active = jobs.find((job) => ["running", "cancelling"].includes(job.status)) || jobs.find((job) => job.status === "queued");
  const recentFailure = !active
    ? jobs.find((job) => job.status === "failed" && Date.now() / 1000 - Number(job.updated_at || 0) < 12)
    : null;
  const show = Boolean(active || recentFailure) && window.matchMedia("(max-width: 900px)").matches && !state.exited;
  elements.mobileProgress.hidden = !show;
  elements.mobileProgress.classList.toggle("failed", Boolean(recentFailure));
  if (recentFailure) {
    elements.mobileProgressTitle.textContent = "下载失败 · 点击查看";
    elements.mobileProgressStage.textContent = recentFailure.title;
    elements.mobileProgressPercent.textContent = "查看";
    elements.mobileProgressBar.style.width = "100%";
    return;
  }
  if (!active) return;
  const percent = Math.max(0, Math.min(Number(active.percent) || 0, 100));
  elements.mobileProgressTitle.textContent = active.title;
  elements.mobileProgressStage.textContent = active.stage;
  elements.mobileProgressPercent.textContent = `${Math.round(percent)}%`;
  elements.mobileProgressBar.style.width = `${percent}%`;
}

async function copyText(value) {
  try {
    await navigator.clipboard.writeText(value);
    showToast("已复制路径");
  } catch {
    showToast("剪贴板不可用，请手动复制");
  }
}

async function handleJobAction(jobId, action, button) {
  const job = state.jobs.get(jobId);
  if (!job) return;
  if (action === "copy-path") {
    await copyText(job.output_path || "");
    return;
  }
  button.disabled = true;
  try {
    if (action === "cancel") {
      const updated = await requestJson(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST", body: "{}" });
      state.jobs.set(jobId, updated);
      showToast("正在取消任务");
    } else if (action === "retry") {
      const created = await requestJson(`/api/jobs/${encodeURIComponent(jobId)}/retry`, { method: "POST", body: "{}" });
      state.jobs.set(created.id, created);
      state.jobsTotal += 1;
      showToast("已创建重试任务");
    } else if (action === "remove") {
      await requestJson(`/api/jobs/${encodeURIComponent(jobId)}/remove`, { method: "POST", body: "{}" });
      state.jobs.delete(jobId);
      state.jobsTotal = Math.max(0, state.jobsTotal - 1);
      showToast("任务已移除");
    } else if (action === "open-folder") {
      await requestJson(`/api/jobs/${encodeURIComponent(jobId)}/open-folder`, { method: "POST", body: "{}" });
    }
    state.lastSnapshotAt = 0;
    broadcastJobsChanged();
    await refreshJobs(true);
    if (["retry", "cancel"].includes(action)) startPolling();
  } catch (error) {
    showToast(error.message);
    button.disabled = false;
  }
}

function notifyJobFinished(job) {
  if (state.settings.notifications === false || !("Notification" in window) || Notification.permission !== "granted") return;
  const title = job.status === "completed" ? "净取下载完成" : "净取下载失败";
  try {
    new Notification(title, { body: job.title, tag: `clipfetch-${job.id}` });
  } catch {
    // Browser notifications are best-effort.
  }
}

async function refreshJobs(forceFull = false) {
  if (state.pollInFlight || state.exited) return;
  state.pollInFlight = true;
  let active = false;
  try {
    const query = forceFull || !state.lastSnapshotAt ? "?since=0&limit=200" : `?since=${encodeURIComponent(state.lastSnapshotAt)}&limit=200`;
    const snapshot = await requestJson(`/api/jobs${query}`, { timeoutMs: 8000 });
    if (state.exited) return;
    if (forceFull || !state.lastSnapshotAt) state.jobs.clear();
    for (const job of snapshot.jobs || []) {
      const oldStatus = state.previousStatuses.get(job.id);
      state.jobs.set(job.id, job);
      if (oldStatus && isActiveJob({ status: oldStatus }) && !isActiveJob(job)) {
        notifyJobFinished(job);
        if (job.status === "completed" && state.settings.auto_open && job.output_path) {
          requestJson(`/api/jobs/${encodeURIComponent(job.id)}/open-folder`, { method: "POST", body: "{}" }).catch(() => {});
        }
      }
      state.previousStatuses.set(job.id, job.status);
    }
    state.jobsTotal = snapshot.total;
    state.activeCount = snapshot.active;
    state.lastSnapshotAt = snapshot.server_time;
    state.pollFailures = 0;
    renderJobs();
    setRuntimeStatus("仅本机 · 已连接", false);
    active = state.activeCount > 0;
    if (!active) stopPolling();
  } catch {
    state.pollFailures += 1;
    setRuntimeStatus("正在重连…", true);
  } finally {
    state.pollInFlight = false;
  }
  if (state.polling && active) {
    const delay = state.pollFailures
      ? Math.min(POLL_MAX_BACKOFF_MS, POLL_INTERVAL_MS * 2 ** Math.min(state.pollFailures - 1, 3))
      : POLL_INTERVAL_MS;
    scheduleNextPoll(delay);
  }
}

function scheduleNextPoll(delay) {
  if (!state.polling || state.exited) return;
  window.clearTimeout(state.pollTimer);
  if (document.hidden) {
    state.pollTimer = null;
    return;
  }
  state.pollTimer = window.setTimeout(() => {
    state.pollTimer = null;
    refreshJobs(false);
  }, delay);
}

function startPolling() {
  if (state.polling || state.exited) return;
  state.polling = true;
  state.pollFailures = 0;
  if (!document.hidden) refreshJobs(false);
}

function stopPolling() {
  state.polling = false;
  window.clearTimeout(state.pollTimer);
  state.pollTimer = null;
}

function markExited() {
  state.exited = true;
  stopPolling();
  setRuntimeStatus("已退出", true);
  elements.parseButton.disabled = true;
  elements.pasteButton.disabled = true;
  elements.chooseFolder.disabled = true;
  elements.settingsButton.disabled = true;
  elements.diagnosticsButton.disabled = true;
  elements.moreButton.disabled = true;
  elements.taskCenterButton.disabled = true;
  elements.mobilePrimaryAction.disabled = true;
  elements.mobileProgress.disabled = true;
  closeMoreMenu();
  elements.resultCard.querySelectorAll("button, input, select").forEach((control) => {
    control.disabled = true;
  });
  elements.quitButton.innerHTML = '<i data-lucide="power"></i> 已退出';
  showToast("程序已退出，现在可以关闭此页面", 5000);
  icons();
}

async function quitApplication() {
  if (state.exited) return;
  elements.quitButton.disabled = true;
  try {
    await requestJson("/api/quit", { method: "POST", body: JSON.stringify({}) });
    markExited();
  } catch (error) {
    elements.quitButton.disabled = false;
    if (error.status === 409 && error.code === "active_jobs") {
      elements.quitDialogCopy.textContent = error.message;
      elements.quitDialog.showModal();
    } else {
      showToast(error.message || "退出失败，请稍后重试");
    }
  }
}

async function finishQuit(mode) {
  elements.quitDialog.querySelectorAll("button").forEach((button) => {
    button.disabled = true;
  });
  try {
    await requestJson("/api/quit", {
      method: "POST",
      body: JSON.stringify({ mode }),
      timeoutMs: 15000,
    });
    elements.quitDialog.close();
    markExited();
  } catch (error) {
    showToast(error.message);
    elements.quitDialog.querySelectorAll("button").forEach((button) => {
      button.disabled = false;
    });
  }
}

async function openDiagnostics() {
  elements.diagnosticsContent.textContent = "正在读取…";
  elements.diagnosticsDialog.showModal();
  try {
    const data = await requestJson("/api/diagnostics");
    state.diagnostics = data;
    elements.diagnosticsContent.textContent = JSON.stringify(data, null, 2);
  } catch (error) {
    elements.diagnosticsContent.textContent = `读取失败：${error.message}`;
  }
  icons();
}

async function copyDiagnostics() {
  if (!state.diagnostics) return showToast("诊断信息尚未加载完成");
  try {
    await navigator.clipboard.writeText(JSON.stringify(state.diagnostics, null, 2));
    showToast("诊断信息已复制");
  } catch {
    showToast("剪贴板不可用");
  }
}

async function downloadDiagnosticsLog() {
  try {
    const response = await fetch("/api/diagnostics/log", {
      headers: { "X-ClipFetch-Token": token },
    });
    if (!response.ok) throw new Error("日志导出失败");
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "clipfetch-diagnostics.log";
    document.body.append(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    showToast("诊断日志已导出");
  } catch (error) {
    showToast(error.message);
  }
}

async function checkForUpdates() {
  const original = elements.updateCheck.innerHTML;
  elements.updateCheck.disabled = true;
  elements.updateCheck.innerHTML = '<i data-lucide="loader-circle" class="spin"></i> 正在检查';
  icons();
  try {
    const data = await requestJson("/api/update-check", { timeoutMs: 12000 });
    if (data.update_available) {
      showToast(`发现新版本 ${data.latest}，正在打开 Release 页面`, 4000);
      window.open(data.url, "_blank", "noopener,noreferrer");
    } else {
      showToast(`当前已是最新版本 ${data.current}`);
    }
  } catch (error) {
    showToast(error.message);
  } finally {
    elements.updateCheck.disabled = false;
    elements.updateCheck.innerHTML = original;
    icons();
  }
}

function closeMoreMenu() {
  elements.morePopover.hidden = true;
  elements.moreButton.setAttribute("aria-expanded", "false");
}

function toggleMoreMenu() {
  const opening = elements.morePopover.hidden;
  elements.morePopover.hidden = !opening;
  elements.moreButton.setAttribute("aria-expanded", String(opening));
}

function openTaskCenter(jobId = "") {
  closeMoreMenu();
  if (!elements.taskCenterDialog.open) elements.taskCenterDialog.showModal();
  if (jobId) {
    window.setTimeout(() => {
      const item = elements.taskCenterList.querySelector(`[data-job-id="${CSS.escape(jobId)}"]`);
      if (item) {
        item.scrollIntoView({ block: "center", behavior: "smooth" });
        item.classList.add("job-focus");
        window.setTimeout(() => item.classList.remove("job-focus"), 1500);
      }
    }, 60);
  }
  icons();
}

async function chooseSettingFolder() {
  try {
    const data = await requestJson("/api/choose-folder", {
      method: "POST",
      body: JSON.stringify({ initial: elements.settingSaveDir.value || elements.saveDir.value }),
      timeoutMs: 125000,
    });
    if (!data.cancelled && data.path) elements.settingSaveDir.value = data.path;
  } catch (error) {
    showToast(error.message);
  }
}

function handleJobListClick(event) {
  const button = event.target.closest("[data-job-action]");
  const jobElement = event.target.closest("[data-job-id]");
  if (button && jobElement) handleJobAction(jobElement.dataset.jobId, button.dataset.jobAction, button);
}

function setupBroadcast() {
  if (!("BroadcastChannel" in window)) return;
  state.broadcast = new BroadcastChannel("clipfetch-local");
  state.broadcast.addEventListener("message", (event) => {
    if (event.data?.type !== "jobs-changed" || state.exited) return;
    state.jobs.clear();
    state.lastSnapshotAt = 0;
    refreshJobs(true).then(() => {
      if (state.activeCount > 0) startPolling();
    });
  });
}

elements.form.addEventListener("submit", parseLink);
elements.pasteButton.addEventListener("click", pasteFromClipboard);
elements.parseCancel.addEventListener("click", cancelParsing);
elements.chooseFolder.addEventListener("click", chooseFolder);
elements.settingChooseFolder.addEventListener("click", chooseSettingFolder);
elements.chooseCookieFile.addEventListener("click", chooseCookieFile);
elements.quitButton.addEventListener("click", quitApplication);
elements.settingsButton.addEventListener("click", openSettings);
elements.menuSettings.addEventListener("click", () => { closeMoreMenu(); openSettings(); });
elements.moreButton.addEventListener("click", toggleMoreMenu);
elements.taskCenterButton.addEventListener("click", () => openTaskCenter());
elements.openTaskCenter.addEventListener("click", () => openTaskCenter());
elements.showAllRailJobs.addEventListener("click", () => openTaskCenter());
elements.mobileProgress.addEventListener("click", () => openTaskCenter());
elements.taskCenterClose.addEventListener("click", () => elements.taskCenterDialog.close());
elements.settingsForm.addEventListener("submit", saveSettings);
elements.settingsCancel.addEventListener("click", () => elements.settingsDialog.close());
elements.diagnosticsButton.addEventListener("click", () => { closeMoreMenu(); openDiagnostics(); });
elements.menuUpdate.addEventListener("click", () => { closeMoreMenu(); checkForUpdates(); });
elements.settingsDiagnostics.addEventListener("click", () => { elements.settingsDialog.close(); openDiagnostics(); });
elements.settingsUpdate.addEventListener("click", () => { elements.settingsDialog.close(); checkForUpdates(); });
elements.diagnosticsClose.addEventListener("click", () => elements.diagnosticsDialog.close());
elements.diagnosticsCopy.addEventListener("click", copyDiagnostics);
elements.diagnosticsLog.addEventListener("click", downloadDiagnosticsLog);
elements.updateCheck.addEventListener("click", checkForUpdates);
elements.quitBack.addEventListener("click", () => elements.quitDialog.close());
elements.quitDialog.addEventListener("click", (event) => {
  const button = event.target.closest("[data-quit-mode]");
  if (button) finishQuit(button.dataset.quitMode);
});
elements.jobList.addEventListener("click", handleJobListClick);
elements.taskCenterList.addEventListener("click", handleJobListClick);
elements.mobilePrimaryAction.addEventListener("click", () => {
  const joinedId = elements.mobilePrimaryAction.dataset.joinedJob;
  if (joinedId) return openTaskCenter(joinedId);
  const mode = elements.mobilePrimaryAction.dataset.mode || currentResultMode(state.result);
  elements.resultCard.querySelector(`[data-download-mode="${mode}"]`)?.click();
});
elements.lightboxClose.addEventListener("click", () => elements.lightboxDialog.close());
elements.lightboxPrev.addEventListener("click", () => openLightbox(state.previewIndex - 1));
elements.lightboxNext.addEventListener("click", () => openLightbox(state.previewIndex + 1));
elements.lightboxDialog.addEventListener("click", (event) => {
  if (event.target === elements.lightboxDialog) elements.lightboxDialog.close();
});
document.querySelectorAll("[data-job-filter]").forEach((button) => {
  button.addEventListener("click", () => {
    state.filter = button.dataset.jobFilter;
    document.querySelectorAll("[data-job-filter]").forEach((item) => item.classList.toggle("active", item === button));
    renderJobs();
  });
});
elements.input.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") elements.form.requestSubmit();
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    window.clearTimeout(state.pollTimer);
    state.pollTimer = null;
    return;
  }
  if (state.polling && !state.exited && !state.pollInFlight) refreshJobs(false);
});
document.addEventListener("click", (event) => {
  if (!event.target.closest(".more-menu")) closeMoreMenu();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeMoreMenu();
  if (!elements.lightboxDialog.open) return;
  if (event.key === "ArrowLeft") openLightbox(state.previewIndex - 1);
  if (event.key === "ArrowRight") openLightbox(state.previewIndex + 1);
});
window.addEventListener("resize", () => updateMobileProgress([...state.jobs.values()]));

setupBroadcast();
icons();
loadSettings();
refreshJobs(true).then(() => {
  if (state.activeCount > 0) startPolling();
});
