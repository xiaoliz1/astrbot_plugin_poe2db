const bridge = window.AstrBotPluginView || window.AstrBotPluginPage;
const button = document.getElementById("refresh");
const reloadButton = document.getElementById("reload-status");
const statusNode = document.getElementById("status");
const stateBadge = document.getElementById("state-badge");
const timingMeta = document.getElementById("timing-meta");

const previewSection = document.getElementById("preview-section");
const previewTitle = document.getElementById("preview-title");
const previewMeta = document.getElementById("preview-meta");
const previewImage = document.getElementById("preview-image");
const previewPlaceholder = document.getElementById("preview-placeholder");
const previewClose = document.getElementById("preview-close");
const settingsFeedback = document.getElementById("settings-feedback");
const checkOfficialButton = document.getElementById("check-official");

const SETTING_LABELS = {
  official_enabled: "官方公告提醒",
  price_enabled: "物价定时通知",
  launch_enabled: "开服提醒",
};

const STATE_LABELS = {
  idle: "空闲",
  running: "采集中",
  success: "已完成",
  failed: "部分失败",
  cancelled: "已停止",
};

const CATEGORY_LABELS = {
  announcements: "官方公告",
  patch_notes: "Patch Notes",
};

let pollingActive = false;
let pageUnloading = false;
let activePreviewMarket = null;
let previewRequestSeq = 0;

window.addEventListener("pagehide", () => {
  pageUnloading = true;
});

function setPill(node, text, active) {
  if (!node) return;
  node.textContent = text;
  node.dataset.active = active ? "true" : "false";
}

function updateMarketCard(market, info) {
  const ready = Boolean(info?.ready);
  const badge = document.getElementById(`${market}-badge`);
  const timeNode = document.getElementById(`${market}-time`);
  const leagueNode = document.getElementById(`${market}-league`);
  const previewBtn = document.getElementById(`preview-${market}`);

  setPill(badge, ready ? "已就绪" : "未就绪", ready);
  if (timeNode) {
    timeNode.textContent = ready
      ? `图片已生成：${info.updated_at || "时间未知"}`
      : "尚无已生成图片";
  }
  if (leagueNode) {
    if (info?.league) {
      leagueNode.textContent = `当前赛季：${info.league}`;
      leagueNode.hidden = false;
    } else {
      leagueNode.hidden = true;
    }
  }
  if (previewBtn) {
    previewBtn.disabled = !ready;
  }
}

function renderNotifications(notifications) {
  const detailNode = document.getElementById("notify-detail");
  if (!detailNode) return;

  if (!notifications) {
    detailNode.textContent = "暂无通知配置状态。";
    return;
  }

  const toggleMap = {
    "toggle-official": Boolean(notifications.official_enabled),
    "toggle-price": Boolean(notifications.price_enabled),
    "toggle-launch": Boolean(notifications.launch_enabled),
  };
  for (const [id, checked] of Object.entries(toggleMap)) {
    const input = document.getElementById(id);
    if (input && !input.dataset.saving) {
      input.checked = checked;
    }
  }

  const modeLabel = notifications.mode === "blacklist" ? "黑名单" : "白名单";
  const slots = Array.isArray(notifications.refresh_times) && notifications.refresh_times.length
    ? notifications.refresh_times.join(" / ")
    : "00:00 / 06:00 / 12:00 / 18:00";
  const offset = Number(notifications.timezone_offset ?? 8);
  const offsetText = `UTC${offset >= 0 ? "+" : ""}${offset}`;
  detailNode.textContent =
    `模式：${modeLabel} · 生效群数：${notifications.target_count ?? 0} · ` +
    `已识别群数：${notifications.known_group_count ?? 0} · 通知时段：${slots}（${offsetText}）`;
}

function showSettingsFeedback(message, isError = false) {
  if (!settingsFeedback) return;
  settingsFeedback.textContent = message;
  settingsFeedback.dataset.state = isError ? "failed" : "success";
  settingsFeedback.hidden = false;
}

function renderOfficialUpdates(items) {
  const listNode = document.getElementById("official-list");
  if (!listNode) return;

  listNode.replaceChildren();
  if (!Array.isArray(items) || items.length === 0) {
    const empty = document.createElement("li");
    empty.className = "muted-text";
    empty.textContent = "尚无已记录的官方公告（启用官方公告通知后会自动拉取）。";
    listNode.appendChild(empty);
    return;
  }

  for (const item of items) {
    const li = document.createElement("li");
    li.className = "official-item";

    const tag = document.createElement("span");
    tag.className = "category-tag";
    tag.textContent = CATEGORY_LABELS[item.category] || "官方公告";
    li.appendChild(tag);

    const url = typeof item.url === "string" ? item.url : "";
    if (url.startsWith("https://")) {
      const link = document.createElement("a");
      link.href = url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = item.title || url;
      li.appendChild(link);
    } else {
      const span = document.createElement("span");
      span.textContent = item.title || "未知公告";
      li.appendChild(span);
    }
    listNode.appendChild(li);
  }
}

function showStatus(data) {
  const state = data?.state || "idle";
  statusNode.textContent = data?.message || "暂无采集状态。";
  statusNode.dataset.state = state;
  if (stateBadge) {
    stateBadge.dataset.state = state;
    stateBadge.textContent = STATE_LABELS[state] || state;
  }
  button.disabled = state === "running";

  const timingParts = [];
  if (data?.auto_refresh_at) timingParts.push(`最近采集：${data.auto_refresh_at}`);
  if (data?.started_at && state === "running") timingParts.push(`开始于：${data.started_at}`);
  if (data?.completed_at && state !== "running") timingParts.push(`上次手动完成：${data.completed_at}`);
  if (timingParts.length) {
    timingMeta.textContent = timingParts.join(" · ");
    timingMeta.hidden = false;
  } else {
    timingMeta.hidden = true;
  }

  const tables = data?.tables || {};
  updateMarketCard("international", tables.international);
  updateMarketCard("national", tables.national);
  renderNotifications(data?.notifications);
  renderOfficialUpdates(data?.official_updates);
}

async function loadStatus() {
  if (!bridge) throw new Error("未检测到 AstrBot 插件页面桥接对象。");
  const status = await bridge.apiGet("price/status");
  showStatus(status);
  return status;
}

const delay = (milliseconds) =>
  new Promise((resolve) => window.setTimeout(resolve, milliseconds));

async function waitForCompletion() {
  if (pollingActive) return;
  pollingActive = true;
  let consecutiveErrors = 0;
  try {
    for (let attempt = 0; attempt < 240; attempt += 1) {
      if (pageUnloading) return;
      await delay(1500);
      if (pageUnloading) return;
      try {
        const status = await loadStatus();
        consecutiveErrors = 0;
        if (status.state !== "running") {
          if (activePreviewMarket && status.tables?.[activePreviewMarket]?.ready) {
            void openPreview(activePreviewMarket);
          }
          return;
        }
      } catch (error) {
        consecutiveErrors += 1;
        if (consecutiveErrors >= 3) {
          statusNode.textContent = `轮询采集状态失败：${error?.message || "请点击“刷新状态”重试。"}`;
          statusNode.dataset.state = "failed";
          if (stateBadge) {
            stateBadge.dataset.state = "failed";
            stateBadge.textContent = "连接异常";
          }
          button.disabled = false;
          return;
        }
      }
    }
    statusNode.textContent = "采集仍在后台运行，可稍后点击“刷新状态”查看结果。";
    button.disabled = false;
  } finally {
    pollingActive = false;
  }
}

async function openPreview(market) {
  if (!bridge) return;
  activePreviewMarket = market;
  const seq = ++previewRequestSeq;
  const label = market === "national" ? "国服" : "国际服";
  previewTitle.textContent = `${label}物价图片预览`;
  previewMeta.textContent = "正在加载图片……";
  previewImage.hidden = true;
  previewPlaceholder.textContent = "正在读取最新生成的物价表图片……";
  previewPlaceholder.hidden = false;
  previewSection.hidden = false;

  try {
    const data = await bridge.apiGet(`price/preview?market=${encodeURIComponent(market)}`);
    if (seq !== previewRequestSeq) return;
    if (!data?.ok || typeof data.data_url !== "string" || !data.data_url.startsWith("data:image/")) {
      throw new Error(data?.error || "图片暂不可用");
    }
    previewMeta.textContent = data.updated_at ? `生成时间：${data.updated_at}` : "";
    previewImage.src = data.data_url;
    previewImage.hidden = false;
    previewPlaceholder.hidden = true;
  } catch (error) {
    if (seq !== previewRequestSeq) return;
    previewMeta.textContent = "";
    previewImage.hidden = true;
    previewPlaceholder.textContent = `加载预览失败：${error?.message || "请稍后重试。"}`;
    previewPlaceholder.hidden = false;
  }
}

button.addEventListener("click", async () => {
  if (!bridge) return;
  button.disabled = true;
  statusNode.textContent = "正在启动手动采集……";
  statusNode.dataset.state = "running";
  if (stateBadge) {
    stateBadge.dataset.state = "running";
    stateBadge.textContent = "采集中";
  }
  try {
    const status = await bridge.apiPost("price/refresh", {});
    showStatus(status);
    if (status.state === "running") {
      await waitForCompletion();
    }
  } catch (error) {
    statusNode.textContent = `启动采集失败：${error?.message || "请检查 AstrBot 插件日志。"}`;
    statusNode.dataset.state = "failed";
    if (stateBadge) {
      stateBadge.dataset.state = "failed";
      stateBadge.textContent = "失败";
    }
    button.disabled = false;
  }
});

reloadButton?.addEventListener("click", async () => {
  reloadButton.disabled = true;
  try {
    const status = await loadStatus();
    if (status.state === "running") {
      void waitForCompletion();
    }
  } catch (error) {
    statusNode.textContent = `无法读取采集状态：${error?.message || "请稍后重试。"}`;
    statusNode.dataset.state = "failed";
    button.disabled = false;
  } finally {
    reloadButton.disabled = false;
  }
});

for (const previewButton of document.querySelectorAll("[data-preview]")) {
  previewButton.addEventListener("click", () => {
    const market = previewButton.getAttribute("data-preview");
    if (market) void openPreview(market);
  });
}

previewClose?.addEventListener("click", () => {
  activePreviewMarket = null;
  previewSection.hidden = true;
  previewImage.removeAttribute("src");
});

for (const toggle of document.querySelectorAll("[data-setting]")) {
  toggle.addEventListener("change", async () => {
    if (!bridge) return;
    const key = toggle.getAttribute("data-setting");
    const nextValue = Boolean(toggle.checked);
    const label = SETTING_LABELS[key] || "通知开关";
    toggle.disabled = true;
    toggle.dataset.saving = "1";
    try {
      const data = await bridge.apiPost("price/settings", { [key]: nextValue });
      delete toggle.dataset.saving;
      showStatus(data);
      showSettingsFeedback(`${label}已${nextValue ? "开启" : "关闭"}并立即生效。`, false);
    } catch (error) {
      delete toggle.dataset.saving;
      toggle.checked = !nextValue;
      showSettingsFeedback(
        `保存${label}失败：${error?.message || "请检查 AstrBot 插件日志。"}`,
        true
      );
    } finally {
      toggle.disabled = false;
    }
  });
}

checkOfficialButton?.addEventListener("click", async () => {
  if (!bridge) return;
  checkOfficialButton.disabled = true;
  const originalText = checkOfficialButton.textContent;
  checkOfficialButton.textContent = "拉取中……";
  try {
    const data = await bridge.apiPost("price/check-official", {});
    showStatus(data);
    const fetched = data?.fetched_count ?? 0;
    const newly = data?.new_count ?? 0;
    showSettingsFeedback(
      `已拉取 ${fetched} 条 GGG 官方公告${newly > 0 ? `（新增 ${newly} 条）` : ""}。`,
      false
    );
  } catch (error) {
    showSettingsFeedback(
      `拉取官方公告失败：${error?.message || "请稍后重试。"}`,
      true
    );
  } finally {
    checkOfficialButton.textContent = originalText;
    checkOfficialButton.disabled = false;
  }
});

try {
  if (!bridge) {
    throw new Error("未检测到 AstrBot 插件页面桥接对象，请在 AstrBot 侧边栏打开。");
  }
  await bridge.ready();
  const status = await loadStatus();
  if (status.state === "running") {
    await waitForCompletion();
  }
} catch (error) {
  statusNode.textContent = `无法读取采集状态：${error?.message || "请稍后刷新页面。"}`;
  statusNode.dataset.state = "failed";
  if (stateBadge) {
    stateBadge.dataset.state = "failed";
    stateBadge.textContent = "异常";
  }
  button.disabled = false;
}
