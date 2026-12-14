const singleForm = document.getElementById("singleForm");
const singleCompanyInput = document.getElementById("singleCompanyInput");
const singleBtn = document.getElementById("singleBtn");
const singleError = document.getElementById("singleError");
const singleResult = document.getElementById("singleResult");
const singleResName = document.getElementById("singleResName");
const singleResOrigin = document.getElementById("singleResOrigin");
const singleResEvent = document.getElementById("singleResEvent");
const singleResCategory = document.getElementById("singleResCategory");
const singleResType = document.getElementById("singleResType");
const singleResCeo = document.getElementById("singleResCeo");
const singleSourcesBox = document.getElementById("singleSourcesBox");
const singleSourcesSummary = document.getElementById("singleSourcesSummary");
const singleSourcesList = document.getElementById("singleSourcesList");

const fileInput = document.getElementById("fileInput");
const dropZone = document.getElementById("dropZone");
const fileTitle = document.getElementById("fileTitle");
const fileMeta = document.getElementById("fileMeta");

const toggleKeysBtn = document.getElementById("toggleKeysBtn");
const autoKeysBanner = document.getElementById("autoKeysBanner");
const limitAlertBanner = document.getElementById("limitAlertBanner");
const limitAlertTitle = document.getElementById("limitAlertTitle");
const limitAlertMessage = document.getElementById("limitAlertMessage");
const keysPanel = document.getElementById("keysPanel");
const geminiGroup = document.getElementById("geminiGroup");
const tavilyGroup = document.getElementById("tavilyGroup");
const geminiKeyInput = document.getElementById("geminiKeyInput");
const tavilyKeyInput = document.getElementById("tavilyKeyInput");

const uploadError = document.getElementById("uploadError");
const primaryBtn = document.getElementById("primaryBtn");

const progressCard = document.getElementById("progressCard");
const progressSubtitle = document.getElementById("progressSubtitle");
const pauseResumeBtn = document.getElementById("pauseResumeBtn");
const endTaskBtn = document.getElementById("endTaskBtn");
const dedupeStats = document.getElementById("dedupeStats");
const progressCount = document.getElementById("progressCount");
const progressPercent = document.getElementById("progressPercent");
const progressFill = document.getElementById("progressFill");
const currentCompanyText = document.getElementById("currentCompanyText");
const resultBanner = document.getElementById("resultBanner");
const resultTitle = document.getElementById("resultTitle");
const resultSummary = document.getElementById("resultSummary");
const downloadBtn = document.getElementById("downloadBtn");
const reviewBox = document.getElementById("reviewBox");
const reviewList = document.getElementById("reviewList");

let selectedFile = null;
let currentJobId = localStorage.getItem("active_job_id");
let pollTimer = null;
let customKeysOpen = false;
let currentJobStatus = null;
let needsRestore = false;
let lastSyncedProcessed = -1;
let lastSyncedStatus = null;

function saveSnapshotToLocal(snapshot) {
  try {
    localStorage.setItem("job_snapshot", JSON.stringify(snapshot));
  } catch {
    // Ignore storage quota errors
  }
}

function loadSnapshotFromLocal() {
  try {
    const raw = localStorage.getItem("job_snapshot");
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

async function syncSnapshot(jobId) {
  try {
    const res = await fetch(`/api/jobs/${jobId}/snapshot`);
    if (res.ok) {
      const snap = await res.json();
      saveSnapshotToLocal(snap);
    }
  } catch {
    // Ignore transient errors during background sync
  }
}

function statusFromSnapshot(snap) {
  const results = snap.results || {};
  const errors = snap.errors || {};
  const successful = Object.keys(results).length;
  const failed = Object.keys(errors).length;
  const processed = successful + failed;
  const total = snap.unique_count || (snap.companies ? snap.companies.length : 0);
  const percent = total > 0 ? Math.round((processed / total) * 1000) / 10 : 100;
  const status = snap.status === "running" || snap.status === "queued" ? "paused" : (snap.status || "paused");

  return {
    job_id: snap.job_id,
    filename: snap.filename || "companies.xlsx",
    original_count: snap.original_count || total,
    unique_count: total,
    duplicates_removed: snap.duplicates_removed || 0,
    processed_count: processed,
    successful_count: successful,
    failed_count: failed,
    percent,
    status,
    limit_provider: snap.limit_provider || null,
    limit_message: snap.limit_message || null,
    current_company: null,
    errors: Object.values(errors).slice(0, 25),
    has_download: successful > 0,
  };
}

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function showError(msg) {
  if (!msg) {
    uploadError.classList.add("hidden");
    uploadError.textContent = "";
    return;
  }
  uploadError.textContent = msg;
  uploadError.classList.remove("hidden");
}

function setSelectedFile(file) {
  if (!file) return;
  selectedFile = file;
  fileTitle.textContent = file.name;
  fileMeta.textContent = `${formatBytes(file.size)} • Ready to upload`;
  showError("");
}

fileInput.addEventListener("change", (e) => {
  if (e.target.files && e.target.files[0]) {
    setSelectedFile(e.target.files[0]);
  }
});

dropZone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropZone.classList.add("dragover");
});

dropZone.addEventListener("dragleave", () => {
  dropZone.classList.remove("dragover");
});

dropZone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropZone.classList.remove("dragover");
  if (e.dataTransfer.files && e.dataTransfer.files[0]) {
    setSelectedFile(e.dataTransfer.files[0]);
  }
});

toggleKeysBtn.addEventListener("click", () => {
  customKeysOpen = !customKeysOpen;
  keysPanel.classList.toggle("hidden", !customKeysOpen);
  autoKeysBanner.classList.toggle("hidden", customKeysOpen);
  toggleKeysBtn.textContent = customKeysOpen ? "Use server keys" : "Use custom keys";
});

primaryBtn.addEventListener("click", async () => {
  showError("");

  if (currentJobStatus === "paused_for_keys" || currentJobStatus === "paused") {
    await resumeCurrentJob();
    return;
  }

  if (!selectedFile) {
    showError("Please select an Excel (.xlsx or .xls) file first.");
    return;
  }

  primaryBtn.disabled = true;
  primaryBtn.textContent = "Uploading & starting…";

  try {
    const formData = new FormData();
    formData.append("file", selectedFile);
    if (customKeysOpen && geminiKeyInput.value.trim()) {
      formData.append("gemini_key", geminiKeyInput.value.trim());
    }
    if (customKeysOpen && tavilyKeyInput.value.trim()) {
      formData.append("tavily_key", tavilyKeyInput.value.trim());
    }

    const res = await fetch("/api/jobs", {
      method: "POST",
      body: formData,
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Failed to start classification.");
    }

    currentJobId = data.job_id;
    needsRestore = false;
    lastSyncedProcessed = -1;
    lastSyncedStatus = null;
    localStorage.setItem("active_job_id", currentJobId);
    renderStatus(data);
    await syncSnapshot(currentJobId);
    startPolling();
  } catch (err) {
    showError(err.message);
    primaryBtn.disabled = false;
    primaryBtn.textContent = "Start classification →";
  }
});

pauseResumeBtn.addEventListener("click", async () => {
  if (!currentJobId) return;
  if (currentJobStatus === "running") {
    pauseResumeBtn.disabled = true;
    await fetch(`/api/jobs/${currentJobId}/pause`, { method: "POST" });
    await fetchStatusOnce();
    pauseResumeBtn.disabled = false;
  } else {
    await resumeCurrentJob();
  }
});

endTaskBtn.addEventListener("click", async () => {
  if (!currentJobId) return;
  if (!confirm("End the current task so you can start a new one?")) return;

  endTaskBtn.disabled = true;
  stopPolling();

  try {
    if (!needsRestore) {
      await fetch(`/api/jobs/${currentJobId}/end`, { method: "POST" });
    }
  } catch {
    // Even if server already restarted/wiped, still reset client state cleanly
  }

  localStorage.removeItem("active_job_id");
  localStorage.removeItem("job_snapshot");
  currentJobId = null;
  currentJobStatus = null;
  needsRestore = false;
  lastSyncedProcessed = -1;
  lastSyncedStatus = null;

  pauseResumeBtn.classList.add("hidden");
  endTaskBtn.classList.add("hidden");
  endTaskBtn.disabled = false;
  limitAlertBanner.classList.add("hidden");
  geminiGroup.classList.remove("highlight");
  tavilyGroup.classList.remove("highlight");
  currentCompanyText.textContent = "";
  progressSubtitle.textContent = "Task ended. Upload a file to start a new classification.";
  primaryBtn.disabled = false;
  primaryBtn.textContent = "Start classification →";
});

async function resumeCurrentJob() {
  if (!currentJobId) return;
  showError("");
  primaryBtn.disabled = true;
  primaryBtn.textContent = "Resuming…";

  try {
    const payload = {
      gemini_key: geminiKeyInput.value.trim() || null,
      tavily_key: tavilyKeyInput.value.trim() || null,
    };

    let res;
    if (!needsRestore) {
      res = await fetch(`/api/jobs/${currentJobId}/resume`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    }

    if (needsRestore || (res && res.status === 404)) {
      const snap = loadSnapshotFromLocal();
      if (!snap) {
        throw new Error("Saved job snapshot not found. Please upload the Excel file again.");
      }
      res = await fetch("/api/jobs/restore", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...snap, ...payload, start: true }),
      });
    }

    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Failed to resume job.");
    }
    needsRestore = false;
    renderStatus(data);
    startPolling();
  } catch (err) {
    showError(err.message);
    primaryBtn.disabled = false;
    primaryBtn.textContent = "Resume classification →";
  }
}

downloadBtn.addEventListener("click", async (e) => {
  if (!needsRestore) return;
  e.preventDefault();
  const snap = loadSnapshotFromLocal();
  if (!snap) return;

  try {
    const res = await fetch("/api/jobs/restore", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...snap, start: false }),
    });
    if (res.ok) {
      needsRestore = false;
      window.location.href = `/api/jobs/${snap.job_id}/download`;
    }
  } catch {
    showError("Could not restore partial results for download.");
  }
});

function startPolling() {
  stopPolling();
  pollTimer = setInterval(fetchStatusOnce, 1500);
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

async function fetchStatusOnce() {
  if (!currentJobId) return;
  try {
    const res = await fetch(`/api/jobs/${currentJobId}/status`);
    if (!res.ok) {
      if (res.status === 404) {
        stopPolling();
        const snap = loadSnapshotFromLocal();
        if (snap && snap.job_id === currentJobId) {
          needsRestore = true;
          renderStatus(statusFromSnapshot(snap));
          if (currentJobStatus !== "completed") {
            progressSubtitle.textContent =
              "Server restarted — local progress restored. Click Resume to continue.";
          }
        } else {
          localStorage.removeItem("active_job_id");
          currentJobId = null;
        }
      }
      return;
    }
    needsRestore = false;
    const data = await res.json();
    renderStatus(data);
    if (
      data.processed_count !== lastSyncedProcessed ||
      data.status !== lastSyncedStatus
    ) {
      lastSyncedProcessed = data.processed_count;
      lastSyncedStatus = data.status;
      syncSnapshot(currentJobId);
    }
    if (data.status !== "running" && data.status !== "queued") {
      stopPolling();
    }
  } catch {
    // Keep polling silently on transient network blip
  }
}

function renderStatus(data) {
  currentJobStatus = data.status;
  progressCard.classList.remove("hidden");

  dedupeStats.innerHTML = `
    <span class="stat-pill">File: ${escapeHtml(data.filename)}</span>
    <span class="stat-pill">Original: ${data.original_count}</span>
    <span class="stat-pill">Unique: ${data.unique_count}</span>
    <span class="stat-pill">Duplicates removed: ${data.duplicates_removed}</span>
  `;

  progressCount.textContent = `${data.processed_count} / ${data.unique_count} companies`;
  progressPercent.textContent = `${Math.round(data.percent)}%`;
  progressFill.style.width = `${data.percent}%`;

  currentCompanyText.textContent =
    data.status === "running" && data.current_company
      ? `Processing: ${data.current_company}`
      : "";

  // Reset limit banners
  geminiGroup.classList.remove("highlight");
  tavilyGroup.classList.remove("highlight");
  limitAlertBanner.classList.add("hidden");

  if (data.status === "running" || data.status === "queued") {
    progressSubtitle.textContent = "Research and classification in progress…";
    pauseResumeBtn.classList.remove("hidden");
    pauseResumeBtn.textContent = "Pause";
    endTaskBtn.classList.remove("hidden");
    primaryBtn.disabled = true;
    primaryBtn.textContent = "Classification running…";
  } else if (data.status === "paused_for_keys") {
    progressSubtitle.textContent = "Paused — API limit reached. Progress saved.";
    pauseResumeBtn.classList.add("hidden");
    endTaskBtn.classList.remove("hidden");

    customKeysOpen = true;
    keysPanel.classList.remove("hidden");
    autoKeysBanner.classList.add("hidden");
    toggleKeysBtn.textContent = "Hide keys";

    const provider = data.limit_provider === "tavily" ? "Tavily" : "Gemini";
    limitAlertTitle.textContent = `${provider} API limit reached`;
    limitAlertMessage.textContent =
      `Your server ${provider} key hit its quota/rate limit after ${data.successful_count} companies. ` +
      `Paste your own ${provider} API key below and click "Resume classification →" to continue from where it stopped.`;
    limitAlertBanner.classList.remove("hidden");

    if (data.limit_provider === "tavily") {
      tavilyGroup.classList.add("highlight");
    } else {
      geminiGroup.classList.add("highlight");
    }

    primaryBtn.disabled = false;
    primaryBtn.textContent = "Resume classification →";
  } else if (data.status === "paused") {
    progressSubtitle.textContent = "Paused — ready to resume from where it stopped.";
    pauseResumeBtn.classList.remove("hidden");
    pauseResumeBtn.textContent = "Resume";
    endTaskBtn.classList.remove("hidden");
    primaryBtn.disabled = false;
    primaryBtn.textContent = "Resume classification →";
  } else if (data.status === "ended") {
    progressSubtitle.textContent = "Task ended. Upload a file to start a new classification.";
    pauseResumeBtn.classList.add("hidden");
    endTaskBtn.classList.add("hidden");
    primaryBtn.disabled = false;
    primaryBtn.textContent = "Start classification →";
  } else if (data.status === "completed") {
    progressSubtitle.textContent = "Research and classification complete.";
    pauseResumeBtn.classList.add("hidden");
    endTaskBtn.classList.add("hidden");
    primaryBtn.disabled = false;
    primaryBtn.textContent = "Start another classification →";
  }

  if (data.has_download) {
    resultBanner.classList.remove("hidden");
    resultTitle.textContent =
      data.status === "completed" ? "Processing finished" : "Partial results ready";
    resultSummary.textContent =
      `${data.successful_count} successful • ${data.failed_count} failed. ` +
      `Formatted Excel includes Classified Companies & Summary sheets.`;
    downloadBtn.href = `/api/jobs/${data.job_id}/download`;
  } else {
    resultBanner.classList.add("hidden");
  }

  if (data.errors && data.errors.length > 0) {
    reviewBox.classList.remove("hidden");
    reviewList.innerHTML = data.errors
      .map((e) => `<li><strong>${escapeHtml(e.company)}</strong>: ${escapeHtml(e.error)}</li>`)
      .join("");
  } else {
    reviewBox.classList.add("hidden");
    reviewList.innerHTML = "";
  }
}

function escapeHtml(str) {
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

singleForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const companyName = singleCompanyInput.value.trim();
  singleError.classList.add("hidden");

  if (!companyName) {
    singleError.textContent = "Please enter a company name.";
    singleError.classList.remove("hidden");
    return;
  }

  singleBtn.disabled = true;
  singleBtn.textContent = "Classifying…";

  try {
    const res = await fetch("/api/classify-single", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        company_name: companyName,
        gemini_key: geminiKeyInput.value.trim() || null,
        tavily_key: tavilyKeyInput.value.trim() || null,
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      if (res.status === 429 && data.limit_provider) {
        customKeysOpen = true;
        keysPanel.classList.remove("hidden");
        autoKeysBanner.classList.add("hidden");
        toggleKeysBtn.textContent = "Hide keys";
        if (data.limit_provider === "tavily") {
          tavilyGroup.classList.add("highlight");
        } else {
          geminiGroup.classList.add("highlight");
        }
      }
      throw new Error(data.detail || "Failed to classify company.");
    }

    singleResName.textContent = data.company_name;
    singleResOrigin.textContent = data.origin;
    singleResOrigin.className = "origin-badge " + (
      data.origin === "Indian"
        ? "origin-indian"
        : data.origin === "Unverified"
          ? "origin-unverified"
          : "origin-foreign"
    );
    singleResEvent.textContent = data.event;
    singleResCategory.textContent = data.category;
    singleResType.textContent = data.company_type;
    singleResCeo.textContent = data.ceo || "N/A";

    if (data.sources && data.sources.length > 0) {
      singleSourcesSummary.textContent = `Sources researched (${data.sources.length})`;
      singleSourcesList.innerHTML = data.sources
        .map(
          (s) =>
            `<li><a href="${escapeHtml(s.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(s.title || s.url)}</a></li>`
        )
        .join("");
      singleSourcesBox.classList.remove("hidden");
    } else {
      singleSourcesBox.classList.add("hidden");
    }

    singleResult.classList.remove("hidden");
  } catch (err) {
    singleError.textContent = err.message;
    singleError.classList.remove("hidden");
  } finally {
    singleBtn.disabled = false;
    singleBtn.textContent = "Classify →";
  }
});

// Reconnect to any in-progress or paused job on page reload
if (currentJobId) {
  fetchStatusOnce().then(() => {
    if (currentJobStatus === "running" || currentJobStatus === "queued") {
      startPolling();
    }
  });
}