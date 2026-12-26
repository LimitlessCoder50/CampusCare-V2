(function () {
  const {
    apiFetch,
    escapeHtml,
    statusBadge,
    formatDate,
    formatDateTime,
    formatTime,
    formatRequestType,
    formatName,
    setFieldError,
    clearFieldError,
    bindFieldErrorClear,
  } = window.CampusCare;

  const form = document.getElementById("trackSearchForm");
  const codeInput = document.getElementById("trackingCodeInput");
  const searchBtn = document.getElementById("trackSearchBtn");
  const errorBox = document.getElementById("trackError");
  const resultSection = document.getElementById("trackResultSection");

  function showError(msg) {
    setFieldError(codeInput, errorBox, msg);
    resultSection.classList.add("d-none");
  }

  bindFieldErrorClear([[codeInput, errorBox]]);

  function renderSteps(req) {
    const st = req.status;
    let s1 = "is-done";
    let s2 = "";
    let s3 = "";

    if (st === "pending") {
      s1 = "is-current";
    } else if (st === "in_progress") {
      s2 = "is-current";
    } else if (st === "on_hold") {
      s2 = "is-current";
    } else if (st === "completed") {
      s2 = "is-done";
      s3 = "is-done";
    } else if (st === "rejected") {
      s1 = "is-done";
      s2 = "is-blocked";
    }

    const step2Label =
      st === "rejected" ? "Request Rejected" : st === "on_hold" ? "On Hold (Pending Action)" : "Approved & Dispatched";
    const step2Sub =
      st === "rejected"
        ? "See rejection reason below"
        : st === "on_hold"
        ? "Temporarily paused by MESO"
        : req.dispatched_at
        ? formatDateTime(req.dispatched_at)
        : "Awaiting MESO approval";

    document.getElementById("resProgressSteps").innerHTML = `
      <div class="tracker-step ${s1}">
        <div class="fw-semibold">Submitted</div>
        <div class="text-muted-cc tabular-nums">${escapeHtml(formatDateTime(req.created_at))}</div>
      </div>
      <div class="tracker-step ${s2}">
        <div class="fw-semibold">${escapeHtml(step2Label)}</div>
        <div class="text-muted-cc tabular-nums">${escapeHtml(step2Sub)}</div>
      </div>
      <div class="tracker-step ${s3}">
        <div class="fw-semibold">Completed</div>
        <div class="text-muted-cc tabular-nums">${escapeHtml(req.completed_at ? formatDateTime(req.completed_at) : "Not yet completed")}</div>
      </div>
    `;
  }

  function renderResult(req) {
    clearFieldError(codeInput, errorBox);
    resultSection.classList.remove("d-none");

    document.getElementById("resTrackingCode").textContent = req.tracking_code;
    document.getElementById("resStatusBadge").innerHTML = statusBadge(req.status);

    const callout = document.getElementById("resCallout");
    if (req.status === "rejected" && req.rejection_reason) {
      callout.className = "alert alert-danger mt-3 mb-0";
      callout.innerHTML = `<strong>Rejection reason:</strong> ${escapeHtml(req.rejection_reason)}`;
    } else if (req.status === "on_hold") {
      callout.className = "alert alert-warning mt-3 mb-0";
      const note = req.hold_note || "Work request is currently on hold (e.g. awaiting materials availability).";
      callout.innerHTML = `<strong>On hold notice:</strong> ${escapeHtml(note)}`;
    } else if (req.status === "completed") {
      callout.className = "alert alert-success mt-3 mb-0";
      const remarks = req.completion_remarks || "Work completed.";
      const by = req.completed_by_name ? ` (Recorded by ${req.completed_by_name})` : "";
      callout.innerHTML = `<strong>Completion remarks:</strong> ${escapeHtml(remarks)}<div class="small mt-1 tabular-nums">Completed on ${escapeHtml(formatDateTime(req.completed_at))}${escapeHtml(by)}</div>`;
    } else {
      callout.className = "d-none";
      callout.innerHTML = "";
    }

    renderSteps(req);

    document.getElementById("resOffice").textContent = req.requesting_office;
    document.getElementById("resRequestedBy").textContent = req.requested_by;
    document.getElementById("resType").textContent = formatRequestType(req);
    document.getElementById("resLocation").textContent = req.location;
    document.getElementById("resDescription").textContent = req.description_of_work;

    document.getElementById("resDates").textContent = `${formatDate(req.date_start)} to ${formatDate(req.date_finish)}`;
    let timeText = "Not specified";
    if (req.time_start && req.time_finish) {
      timeText = `${formatTime(req.time_start)} to ${formatTime(req.time_finish)}`;
      if (req.time_duration) timeText += ` (${req.time_duration})`;
    } else if (req.time_duration) {
      timeText = req.time_duration;
    }
    document.getElementById("resTimes").textContent = timeText;
    document.getElementById("resMaterials").textContent = req.materials_availability || "Pending MESO review";
    document.getElementById("resCreatedAt").textContent = formatDateTime(req.created_at);
    document.getElementById("resDispatchedAt").textContent = req.dispatched_at ? formatDateTime(req.dispatched_at) : "Not yet dispatched";
    document.getElementById("resCompletedAt").textContent = req.completed_at ? formatDateTime(req.completed_at) : "Pending completion";

    // Assigned personnel names only (zero phone numbers ever sent or rendered)
    const teamEl = document.getElementById("resAssignedTeam");
    if (Array.isArray(req.assigned_personnel) && req.assigned_personnel.length > 0) {
      teamEl.innerHTML = `<ul class="mb-0 ps-3">${req.assigned_personnel
        .map((p) => `<li>${escapeHtml(formatName(p))}</li>`)
        .join("")}</ul>`;
    } else {
      teamEl.innerHTML = `<span class="text-muted-cc">${
        req.status === "pending" ? "Pending MESO dispatch confirmation" : "None assigned"
      }</span>`;
    }

    const photoEl = document.getElementById("resPhoto");
    photoEl.src = req.photo_url || "";
  }

  async function lookupCode(code) {
    const cleaned = (code || "").trim().toUpperCase();
    if (!cleaned) {
      showError("Please enter a valid tracking code.");
      return;
    }
    clearFieldError(codeInput, errorBox);
    searchBtn.disabled = true;
    try {
      const data = await apiFetch(`/api/public/track/${encodeURIComponent(cleaned)}`);
      renderResult(data.request);
      const url = new URL(window.location.href);
      url.searchParams.set("code", cleaned);
      window.history.replaceState({}, "", url.toString());
    } catch (err) {
      const msg = err && err.status === 404 ? "Invalid tracking code." : err.message || "Invalid tracking code.";
      showError(msg);
    } finally {
      searchBtn.disabled = false;
    }
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    lookupCode(codeInput.value);
  });

  // Auto-load when opened with ?code=WR-2026-001
  const params = new URLSearchParams(window.location.search);
  const initialCode = params.get("code");
  if (initialCode) {
    codeInput.value = initialCode.trim().toUpperCase();
    lookupCode(initialCode);
  }
})();
