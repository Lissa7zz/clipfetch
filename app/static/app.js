const state = {
  result: null,
  jobs: new Map(),
  pollTimer: null,
  busyDownload: false,
};

const elements = {
  form: document.querySelector("#parse-form"),
  input: document.querySelector("#link-input"),
  parseButton: document.querySelector("#parse-button"),
  pasteButton: document.querySelector("#paste-button"),
  message: document.querySelector("#parse-message"),
  resultSection: document.querySelector("#result-section"),
  resultCard: document.querySelector("#result-card"),
  saveDir: document.querySelector("#save-dir"),
  chooseFolder: document.querySelector("#choose-folder"),
  quitButton: document.querySelector("#quit-button"),
  queueCount: document.querySelector("#queue-count"),
  queueEmpty: document.querySelector("#queue-empty"),
  jobList: document.querySelector("#job-list"),
  toast: document.querySelector("#toast"),
};

const platformNames = {
  douyin: "抖音",
  bilibili: "哔哩哔哩",
};

const escapeHtml = (value) =>
  String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");

function icons() {
  if (window.lucide) {
    window.lucide.createIcons({ attrs: { "aria-hidden": "true" } });
  }
}

function showMessage(message) {
  elements.message.textContent = message;
  elements.message.hidden = !message;
}

let toastTimer;
function showToast(message) {
  elements.toast.textContent = message;
  elements.toast.classList.add("visible");
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    elements.toast.classList.remove("visible");
  }, 2600);
}

function formatDuration(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return "";
  const rounded = Math.round(seconds);
  const minutes = Math.floor(rounded / 60);
  const remainder = rounded % 60;
  if (minutes >= 60) {
    return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}:${String(remainder).padStart(2, "0")}`;
  }
  return `${minutes}:${String(remainder).padStart(2, "0")}`;
}

function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return "";
  const units = ["B", "KB", "MB", "GB"];
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  const number = bytes / 1024 ** index;
  return `${number >= 10 || index === 0 ? number.toFixed(0) : number.toFixed(1)} ${units[index]}`;
}

function formatSpeed(bytes) {
  const value = formatBytes(bytes);
  return value ? `${value}/s` : "";
}

function formatEta(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return "";
  if (seconds < 60) return `剩余 ${Math.ceil(seconds)} 秒`;
  return `剩余 ${Math.ceil(seconds / 60)} 分钟`;
}

async function requestJson(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  let payload;
  try {
    payload = await response.json();
  } catch {
    throw new Error("程序返回了无法识别的数据。");
  }
  if (!response.ok || !payload.ok) {
    throw new Error(payload.error || "请求失败，请稍后重试。");
  }
  return payload.data;
}

function setParsing(active) {
  elements.parseButton.disabled = active;
  const label = elements.parseButton.querySelector("span");
  const icon = elements.parseButton.querySelector("svg");
  label.textContent = active ? "正在解析" : "解析内容";
  if (icon) {
    icon.classList.toggle("spin", active);
  }
}

function optionRow(mode, main, sub, control) {
  return `
    <div class="download-row" data-mode="${mode}">
      <div class="option-icon ${mode === "images" ? "images" : ""}">
        <i data-lucide="${mode === "images" ? "images" : "clapperboard"}"></i>
      </div>
      <div class="option-copy">
        <strong>${main}</strong>
        <span>${sub}</span>
      </div>
      ${control}
    </div>
  `;
}

function renderResult(result) {
  state.result = result;
  const video = result.video;
  const images = result.images || [];
  const platform = platformNames[result.platform] || result.platform;
  const duration = formatDuration(result.duration);
  const thumbnail = result.thumbnail_proxy
    ? `<img src="${escapeHtml(result.thumbnail_proxy)}" alt="" onerror="this.remove()">`
    : "";

  const pills = [];
  if (video) {
    const qualities = video.qualities || [];
    pills.push(`<span class="content-pill">视频 · ${escapeHtml(qualities[0]?.label || "原始画质")}</span>`);
  }
  if (images.length) {
    pills.push(`<span class="content-pill images">图集 · ${images.length} 张</span>`);
  }

  let options = "";
  if (video) {
    const qualities = video.qualities || [];
    const selector = `
      <select class="quality-select" id="quality-select" aria-label="视频画质">
        ${qualities
          .map(
            (quality) =>
              `<option value="${escapeHtml(quality.value)}">${escapeHtml(quality.label)}</option>`,
          )
          .join("")}
      </select>
    `;
    options += `
      <div class="download-row">
        <div class="option-icon"><i data-lucide="clapperboard"></i></div>
        <div class="option-copy">
          <strong>视频</strong>
          <span>导出为 MP4</span>
        </div>
        ${selector}
        <button class="download-button" type="button" data-download-mode="video">
          <i data-lucide="download"></i>
          下载视频
        </button>
      </div>
    `;
  }
  if (images.length) {
    options += `
      <div class="download-row">
        <div class="option-icon images"><i data-lucide="images"></i></div>
        <div class="option-copy">
          <strong>图集</strong>
          <span>共 ${images.length} 张原图</span>
        </div>
        <button class="download-button images" type="button" data-download-mode="images">
          <i data-lucide="images"></i>
          保存全部图片
        </button>
      </div>
    `;
  }

  elements.resultCard.innerHTML = `
    <article class="result-card">
      <div class="result-main">
        <div class="cover-wrap">
          ${thumbnail}
          <div class="cover-fallback"><i data-lucide="image"></i></div>
          <span class="source-badge">
            <i data-lucide="${result.platform === "douyin" ? "music-2" : "tv-minimal-play"}"></i>
            ${escapeHtml(platform)}
          </span>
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
  elements.resultCard.querySelectorAll("[data-download-mode]").forEach((button) => {
    button.addEventListener("click", () => startDownload(button.dataset.downloadMode, button));
  });
  icons();
}

async function parseLink(event) {
  event.preventDefault();
  const text = elements.input.value.trim();
  showMessage("");
  if (!text) {
    showMessage("请先粘贴抖音或哔哩哔哩的分享链接。");
    elements.input.focus();
    return;
  }
  setParsing(true);
  elements.resultSection.hidden = true;
  try {
    const result = await requestJson("/api/parse", {
      method: "POST",
      body: JSON.stringify({ text }),
    });
    renderResult(result);
  } catch (error) {
    showMessage(error.message);
  } finally {
    setParsing(false);
    icons();
  }
}

async function pasteFromClipboard() {
  try {
    const text = await navigator.clipboard.readText();
    if (!text) {
      showToast("剪贴板里没有文字");
      return;
    }
    elements.input.value = text;
    elements.input.focus();
  } catch {
    showToast("浏览器没有剪贴板权限，请直接粘贴到输入框");
  }
}

async function chooseFolder() {
  elements.chooseFolder.disabled = true;
  try {
    const data = await requestJson("/api/choose-folder", {
      method: "POST",
      body: JSON.stringify({ initial: elements.saveDir.value }),
    });
    if (!data.cancelled && data.path) {
      elements.saveDir.value = data.path;
    }
  } catch (error) {
    showToast(error.message);
  } finally {
    elements.chooseFolder.disabled = false;
  }
}

async function quitApplication() {
  elements.quitButton.disabled = true;
  try {
    await requestJson("/api/quit", { method: "POST", body: "{}" });
    showToast("程序已退出，现在可以关闭此页面");
    elements.quitButton.innerHTML = '<i data-lucide="power"></i> 已退出';
    icons();
  } catch {
    elements.quitButton.disabled = false;
    showToast("程序已在退出，或后台进程已经关闭");
  }
}

async function startDownload(mode, button) {
  if (!state.result || state.busyDownload) return;
  const saveDir = elements.saveDir.value.trim();
  if (!saveDir) {
    showToast("请先设置保存位置");
    elements.saveDir.focus();
    return;
  }
  state.busyDownload = true;
  const previous = button.innerHTML;
  button.disabled = true;
  button.innerHTML = '<i data-lucide="loader-circle" class="spin"></i> 正在加入';
  icons();
  try {
    const quality = elements.resultCard.querySelector("#quality-select")?.value || "best";
    const job = await requestJson("/api/download", {
      method: "POST",
      body: JSON.stringify({
        result_id: state.result.result_id,
        mode,
        quality,
        save_dir: saveDir,
      }),
    });
    state.jobs.set(job.id, job);
    renderJobs();
    showToast("已加入下载队列");
    startPolling();
  } catch (error) {
    showToast(error.message);
  } finally {
    state.busyDownload = false;
    button.disabled = false;
    button.innerHTML = previous;
    icons();
  }
}

function jobIcon(job) {
  if (job.status === "completed") return "check";
  if (job.status === "failed") return "circle-alert";
  if (job.status === "queued") return "clock-3";
  if (job.mode === "images") return "images";
  return "arrow-down";
}

function renderJob(job) {
  const percent = Math.max(0, Math.min(Number(job.percent) || 0, 100));
  let detail = "";
  if (job.status === "running") {
    const parts = [];
    if (job.speed) parts.push(formatSpeed(job.speed));
    if (job.eta !== null && job.eta !== undefined) parts.push(formatEta(job.eta));
    if (job.total) parts.push(`共 ${formatBytes(job.total)}`);
    detail = parts.join(" · ");
  } else if (job.status === "completed") {
    detail = job.output_path || "";
  } else if (job.status === "failed") {
    detail = `<span class="job-error">${escapeHtml(job.error || "下载失败")}</span>`;
  }
  return `
    <article class="job-item ${escapeHtml(job.status)} ${escapeHtml(job.mode)}">
      <div class="job-top">
        <div class="job-icon ${escapeHtml(job.status)} ${escapeHtml(job.mode)}">
          <i data-lucide="${jobIcon(job)}"></i>
        </div>
        <div class="job-copy">
          <p class="job-title">${escapeHtml(job.title)}</p>
          <div class="job-stage">${escapeHtml(job.stage)}</div>
        </div>
        <span class="job-percent">${Math.round(percent)}%</span>
      </div>
      <div class="progress-track">
        <div class="progress-bar" style="width: ${percent}%"></div>
      </div>
      ${detail ? `<div class="job-detail">${detail.startsWith("<span") ? detail : escapeHtml(detail)}</div>` : ""}
    </article>
  `;
}

function renderJobs() {
  const jobs = [...state.jobs.values()].sort((a, b) => b.created_at - a.created_at);
  elements.queueCount.textContent = String(jobs.length);
  elements.queueEmpty.hidden = jobs.length > 0;
  elements.jobList.innerHTML = jobs.map(renderJob).join("");
  icons();
}

async function refreshJobs() {
  try {
    const jobs = await requestJson("/api/jobs");
    state.jobs = new Map(jobs.map((job) => [job.id, job]));
    renderJobs();
    const active = jobs.some((job) => ["queued", "running"].includes(job.status));
    if (!active) stopPolling();
  } catch {
    stopPolling();
  }
}

function startPolling() {
  if (state.pollTimer) return;
  state.pollTimer = window.setInterval(refreshJobs, 650);
}

function stopPolling() {
  if (state.pollTimer) {
    window.clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

elements.form.addEventListener("submit", parseLink);
elements.pasteButton.addEventListener("click", pasteFromClipboard);
elements.chooseFolder.addEventListener("click", chooseFolder);
elements.quitButton.addEventListener("click", quitApplication);
elements.input.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
    elements.form.requestSubmit();
  }
});

icons();
refreshJobs().then(() => {
  if ([...state.jobs.values()].some((job) => ["queued", "running"].includes(job.status))) {
    startPolling();
  }
});
