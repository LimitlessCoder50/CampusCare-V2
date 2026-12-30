(function () {
  const {
    apiFetch,
    escapeHtml,
    statusBadge,
    formatDate,
    formatDateTime,
    formatTime,
    parseRequestTypes,
    formatRequestType,
    formatName,
    formatSpecializations,
    formatDuration,
    sanitizeText,
    sanitizePhLocalPhone,
    formatPhFullPhone,
    isValidPhLocalPhone,
    capitalizeName,
    capitalizeFirst,
    validateRequiredFields,
    setFieldError,
    clearFieldError,
    bindFieldErrorClear,
    validatePasswordFields,
    createOtpInputGroup,
    evaluatePasswordChecklist,
    createCooldownTimer,
    createInactivityGuard,
    compressImageFile,
    showToast,
  } = window.CampusCare;

  const STANDARD_SPECS = ["Electrical", "Plumbing", "Repair and Maintenance", "Others"];

  const $ = (id) => document.getElementById(id);
  const triageOffcanvas = new window.bootstrap.Offcanvas($("triageOffcanvas"));
  const personnelModal = new window.bootstrap.Modal($("personnelModal"));
  const addAdminModal = new window.bootstrap.Modal($("addAdminModal"));
  const adminOtpModal = new window.bootstrap.Modal($("adminOtpModal"));
  const printSummaryModal = new window.bootstrap.Modal($("printSummaryModal"));
  const triageWarningModal = new window.bootstrap.Modal($("triageWarningModal"));
  let onWarningDismiss = null;

  function showTriageWarning({ title, message, actionText = "OK", danger = false, onClose = null }) {
    $("triageWarningTitle").textContent = title;
    $("triageWarningMessage").textContent = message;
    $("triageWarningActionBtn").textContent = actionText;
    $("triageWarningIconWrap").classList.toggle("is-danger", danger);
    $("triageWarningIcon").className = danger ? "bi bi-exclamation-octagon-fill" : "bi bi-exclamation-triangle-fill";
    onWarningDismiss = onClose;
    triageWarningModal.show();
  }

  $("triageWarningModal").addEventListener("hidden.bs.modal", () => {
    if (document.querySelector(".modal.show")) {
      document.body.classList.add("modal-open");
    }
    if (typeof onWarningDismiss === "function") {
      const fn = onWarningDismiss;
      onWarningDismiss = null;
      fn();
    }
  });

  let currentAdmin = null;
  let activeSection = "overview";
  let currentTicket = null;
  let cachedRequests = [];
  let cachedRoster = null;
  let cachedSignatories = null;
  let searchDebounce = null;
  let adminOtpPurpose = "password_reset";
  let emailChangeToken = null;
  let forgotResetEmail = "";
  let forgotResetToken = "";
  let liveEventSource = null;
  let liveRefreshTimer = null;
  let adminCompleteProofFile = null;
  let adminCompleteProofPreviewUrl = null;

  const adminInactivityGuard = createInactivityGuard({
    timeoutMinutes: 90,
    onRefresh: () =>
      apiFetch("/api/admin/me").catch((err) => {
        if (err && err.status === 401) {
          enterLogin();
          showToast("Session expired due to inactivity. Please sign in again.", "warning");
        }
      }),
    onTimeout: async () => {
      await apiFetch("/api/admin/logout", { method: "POST" }).catch(() => {});
      enterLogin();
      showToast("Session expired due to 90 minutes of inactivity. Please sign in again.", "warning");
    },
  });

  // -------------------------------------------------------------------------
  // Shared UI Helpers (KISS & DRY)
  // -------------------------------------------------------------------------
  function setTableMsg(tbodyId, cols, message, isError = false) {
    $(tbodyId).innerHTML = `<tr><td colspan="${cols}" class="text-center ${isError ? "text-danger" : "text-muted-cc"} py-4">${escapeHtml(message)}</td></tr>`;
  }

  function setPendingBadge(count) {
    const n = Number(count) || 0;
    const el = $("sidebarPendingCount");
    el.textContent = n;
    el.classList.toggle("d-none", n <= 0);
  }

  function setAlert(id, msg, type = "danger") {
    const el = $(id);
    if (!msg) {
      el.className = "alert d-none mb-3";
      el.textContent = "";
      return;
    }
    el.className = `alert alert-${type} mb-3`;
    el.textContent = msg;
  }

  function handleAuthError(err) {
    if (err && err.status === 401) {
      enterLogin();
      return true;
    }
    return false;
  }

  const VALID_SECTIONS = new Set(["overview", "requests", "personnel", "logs", "admins", "profile"]);

  function showSection(name) {
    let target = VALID_SECTIONS.has(name) ? name : "overview";
    if (target === "admins" && (!currentAdmin || currentAdmin.role !== "super_admin")) {
      target = "overview";
    }
    activeSection = target;
    try {
      sessionStorage.setItem("cc_admin_section", target);
      if (window.location.hash !== `#${target}`) {
        window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}#${target}`);
      }
    } catch {}

    document.querySelectorAll(".admin-nav-btn[data-section]").forEach((b) =>
      b.classList.toggle("active", b.dataset.section === target)
    );
    $("adminUserBox").classList.toggle("active", target === "profile");
    document.querySelectorAll(".admin-section").forEach((s) =>
      s.classList.toggle("d-none", s.id !== `section-${target}`)
    );
    const loaders = {
      overview: loadOverview,
      requests: loadRequests,
      personnel: loadPersonnel,
      logs: loadLogs,
      admins: loadAdminAccounts,
      profile: loadProfileView,
    };
    if (loaders[target]) loaders[target]();
  }

  document.querySelectorAll(".admin-nav-btn[data-section]").forEach((btn) =>
    btn.addEventListener("click", () => showSection(btn.dataset.section))
  );
  $("openProfileSettingsBtn").addEventListener("click", () => showSection("profile"));
  $("goToQueueBtn").addEventListener("click", () => showSection("requests"));

  // -------------------------------------------------------------------------
  // Authentication
  // -------------------------------------------------------------------------
  function disconnectLiveEvents() {
    if (liveRefreshTimer) {
      clearTimeout(liveRefreshTimer);
      liveRefreshTimer = null;
    }
    if (liveEventSource) {
      liveEventSource.close();
      liveEventSource = null;
    }
  }

  function handleLiveAdminEvent(evt) {
    if (!currentAdmin || !evt || !evt.type) return;

    if (evt.type === "work_request_created") {
      const label = evt.tracking_code ? `${evt.tracking_code}${evt.office ? ` (${evt.office})` : ""}` : "New ticket";
      showToast(`New work request received: ${label}`, "info");
    } else if (evt.type === "work_request_completed") {
      const who = evt.by ? ` by ${evt.by}` : "";
      showToast(`${evt.tracking_code || "Work request"} marked completed${who}.`, "success");
    } else if (evt.type === "work_request_materials_updated") {
      const who = evt.by ? ` by ${evt.by}` : "";
      showToast(`${evt.tracking_code || "Work request"} materials set to ${evt.materials || "updated"}${who}.`, "info");
    }

    // Coalesce burst events cleanly so we never trigger redundant fetches (passive — never resets 90-min inactivity timer)
    clearTimeout(liveRefreshTimer);
    liveRefreshTimer = setTimeout(() => {
      if (!currentAdmin) return;
      if (evt.type === "personnel_activated") {
        if (activeSection === "personnel") loadPersonnel(true);
        else if (activeSection === "overview") loadOverview(true);
        return;
      }
      if (activeSection === "overview") {
        loadOverview(true);
      } else if (activeSection === "requests") {
        loadRequests(true);
      } else {
        // Keep the sidebar Pending badge live even while on Personnel, Logs, or Profile
        apiFetch("/api/admin/requests?status=pending", { headers: { "X-CC-Passive": "1" } })
          .then((d) => setPendingBadge((d.requests || []).length))
          .catch(() => {});
      }
    }, 200);
  }

  function connectLiveEvents() {
    if (typeof window.EventSource === "undefined") return;
    disconnectLiveEvents();
    const es = new window.EventSource("/api/admin/events");
    es.onmessage = (e) => {
      try {
        handleLiveAdminEvent(JSON.parse(e.data));
      } catch {}
    };
    liveEventSource = es;
  }

  window.addEventListener("beforeunload", disconnectLiveEvents);

  function enterSetup(admin, timeoutMinutes = 90) {
    currentAdmin = admin;
    disconnectLiveEvents();
    $("adminBootLoader").classList.add("d-none");
    $("adminLoginView").classList.add("d-none");
    $("adminConsoleView").classList.add("d-none");
    $("adminSetupView").classList.remove("d-none");
    $("setupEmailBadge").textContent = admin.email || "";
    $("adminSetupForm").reset();
    setAlert("adminSetupAlert", "");
    clearFieldError($("setupNewPassword"), $("setupNewPasswordError"));
    clearFieldError($("setupConfirmPassword"), $("setupConfirmPasswordError"));
    ["setupFirstName", "setupMiddleName", "setupLastName"].forEach((id) => $(id).classList.remove("is-invalid"));
    evaluatePasswordChecklist($("setupNewPassword"), $("setupConfirmPassword"), "setupPw");
    adminInactivityGuard.start(timeoutMinutes);
    $("setupFirstName").focus();
  }

  function enterConsole(admin, timeoutMinutes = 90) {
    if (admin && admin.must_complete_setup) {
      enterSetup(admin, timeoutMinutes);
      return;
    }
    currentAdmin = admin;
    const isSuperAdmin = admin && admin.role === "super_admin";
    $("adminBootLoader").classList.add("d-none");
    $("adminLoginView").classList.add("d-none");
    $("adminSetupView").classList.add("d-none");
    $("adminConsoleView").classList.remove("d-none");
    $("adminSidebarName").textContent = formatName(admin);
    $("adminSidebarRole").textContent = isSuperAdmin ? "Super Admin" : "MESO Admin";
    $("navAdminsBtn").classList.toggle("d-none", !isSuperAdmin);
    adminInactivityGuard.start(timeoutMinutes);
    connectLiveEvents();

    const ticketId = new URLSearchParams(window.location.search).get("ticket");
    if (ticketId) {
      showSection("requests");
      openTriageDrawer(ticketId);
      return;
    }

    const hashSection = (window.location.hash || "").replace(/^#/, "");
    let savedSection = "overview";
    try {
      savedSection = sessionStorage.getItem("cc_admin_section") || "overview";
    } catch {}
    const initialSection = VALID_SECTIONS.has(hashSection)
      ? hashSection
      : VALID_SECTIONS.has(savedSection)
      ? savedSection
      : "overview";
    showSection(initialSection);
  }

  function enterLogin() {
    adminInactivityGuard.stop();
    disconnectLiveEvents();
    currentAdmin = null;
    cachedRoster = null;
    $("adminBootLoader").classList.add("d-none");
    $("adminConsoleView").classList.add("d-none");
    $("adminSetupView").classList.add("d-none");
    $("navAdminsBtn").classList.add("d-none");
    $("adminLoginView").classList.remove("d-none");
  }

  function clearLoginErrors() {
    clearFieldError($("adminEmail"), $("adminEmailError"));
    clearFieldError($("adminPassword"), $("adminPasswordError"));
  }

  function clearProfilePasswordErrors() {
    clearFieldError($("profileCurrentPassword"), $("profileCurrentPasswordError"));
    clearFieldError($("profileNewPassword"), $("profileNewPasswordError"));
    clearFieldError($("profileConfirmPassword"), $("profileConfirmPasswordError"));
  }

  function clearForgotPasswordErrors() {
    clearFieldError($("forgotNewPassword"), $("forgotNewPasswordError"));
    clearFieldError($("forgotConfirmPassword"), $("forgotConfirmPasswordError"));
  }

  bindFieldErrorClear([
    [$("adminEmail"), $("adminEmailError")],
    [$("adminPassword"), $("adminPasswordError")],
    [$("forgotEmailInput"), $("forgotEmailError")],
    [$("forgotNewPassword"), $("forgotNewPasswordError")],
    [$("forgotConfirmPassword"), $("forgotConfirmPasswordError")],
    [$("setupNewPassword"), $("setupNewPasswordError")],
    [$("setupConfirmPassword"), $("setupConfirmPasswordError")],
    [$("newAdminEmail"), $("newAdminEmailError")],
    [$("profileCurrentPassword"), $("profileCurrentPasswordError")],
    [$("profileNewPassword"), $("profileNewPasswordError")],
    [$("profileConfirmPassword"), $("profileConfirmPasswordError")],
  ]);

  $("adminLoginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    clearLoginErrors();

    const emailVal = $("adminEmail").value.trim();
    const passVal = $("adminPassword").value;
    let clientBad = false;
    if (!emailVal) {
      setFieldError($("adminEmail"), $("adminEmailError"), "Invalid email address");
      clientBad = true;
    }
    if (!passVal) {
      setFieldError($("adminPassword"), $("adminPasswordError"), "Invalid password");
      clientBad = true;
    }
    if (clientBad) {
      (!emailVal ? $("adminEmail") : $("adminPassword")).focus();
      return;
    }

    const btn = $("adminLoginBtn");
    btn.disabled = true;
    try {
      // Single roundtrip: /login returns both admin profile & system info
      const data = await apiFetch("/api/admin/login", {
        method: "POST",
        body: JSON.stringify({
          email: emailVal,
          password: passVal,
        }),
      });
      enterConsole(data.admin, data.session_timeout_minutes);
      showToast("Signed in to MESO Admin Dashboard.", "success");
    } catch (err) {
      const detail = err.data && err.data.detail;
      const fields = detail && Array.isArray(detail.fields) ? detail.fields : ["email", "password"];
      if (fields.includes("email")) {
        setFieldError($("adminEmail"), $("adminEmailError"), "Invalid email address");
      }
      if (fields.includes("password")) {
        setFieldError($("adminPassword"), $("adminPasswordError"), "Invalid password");
      }
      (fields.includes("email") ? $("adminEmail") : $("adminPassword")).focus();
    } finally {
      btn.disabled = false;
    }
  });

  $("adminLogoutBtn").addEventListener("click", async () => {
    await apiFetch("/api/admin/logout", { method: "POST" }).catch(() => {});
    try {
      sessionStorage.removeItem("cc_admin_section");
      window.history.replaceState(null, "", window.location.pathname);
    } catch {}
    enterLogin();
    showToast("Signed out.", "info");
  });

  // -------------------------------------------------------------------------
  // Section 1: Overview & Summary Reports
  // -------------------------------------------------------------------------
  function renderBarList(containerId, items, labelKey, emptyText) {
    const el = $(containerId);
    if (!items || !items.length) {
      el.innerHTML = `<div class="text-muted-cc">${escapeHtml(emptyText)}</div>`;
      return;
    }
    const maxVal = Math.max(1, ...items.map((i) => i.count));
    el.innerHTML = items
      .map((item) => {
        const pct = Math.round((item.count / maxVal) * 100);
        return `
          <div>
            <div class="d-flex justify-content-between align-items-baseline mb-1 small">
              <span class="fw-medium text-truncate pe-2">${escapeHtml(item[labelKey])}</span>
              <span class="fw-bold tabular-nums">${item.count}</span>
            </div>
            <div class="bar-track"><div class="bar-fill" style="width: ${pct}%;"></div></div>
          </div>`;
      })
      .join("");
  }

  async function loadOverview(passive = false) {
    try {
      const opts = passive === true ? { headers: { "X-CC-Passive": "1" } } : {};
      const data = await apiFetch("/api/admin/reports/summary", opts);
      const k = data.kpis;
      $("kpiPending").textContent = k.pending;
      $("kpiInProgress").textContent = k.in_progress;
      $("kpiOnHold").textContent = k.on_hold;
      $("kpiCompleted").textContent = k.completed;
      $("kpiRejected").textContent = k.rejected;
      setPendingBadge(k.pending);

      $("snapTotal").textContent = k.total;
      $("snapCompletionRate").textContent = `${k.completion_rate}%`;
      $("snapTurnaround").textContent = k.avg_turnaround_hours !== null ? `${k.avg_turnaround_hours} hrs` : "N/A";
      $("snapStaff").textContent = `${data.personnel_summary.active} / ${data.personnel_summary.total}`;

      renderBarList("breakdownType", data.by_type, "request_type", "No requests recorded yet.");
      renderBarList("breakdownDepartment", data.by_department.slice(0, 8), "department", "No departments recorded yet.");

      const recent = data.recent_requests.slice(0, 8);
      if (!recent.length) {
        setTableMsg("overviewRecentBody", 6, "No work requests in selected range.");
        return;
      }
      $("overviewRecentBody").innerHTML = recent
        .map(
          (r) => `
          <tr>
            <td class="fw-bold tabular-nums" style="color: var(--evsu-maroon);">${escapeHtml(r.tracking_code)}</td>
            <td><div class="fw-semibold">${escapeHtml(r.requesting_office)}</div><div class="text-muted-cc">${escapeHtml(r.requested_by)}</div></td>
            <td>${escapeHtml(formatRequestType(r))}</td>
            <td class="tabular-nums">${escapeHtml(formatDuration(r))}</td>
            <td>${statusBadge(r.status)}</td>
            <td class="text-end text-nowrap">
              <button type="button" class="btn btn-sm btn-outline-primary me-1 btn-open-triage" data-id="${escapeHtml(r.id)}">View</button>
              <a href="/admin/print-form.html?id=${encodeURIComponent(r.id)}" target="_blank" rel="noopener" class="btn btn-sm btn-outline-secondary" title="Print Official Form"><i class="bi bi-printer"></i></a>
            </td>
          </tr>`
        )
        .join("");
    } catch (err) {
      if (!handleAuthError(err)) showToast(err.message || "Failed to load overview.", "danger");
    }
  }



  function buildSummaryFilterQuery() {
    setAlert("summaryModalAlert", "");
    const dateFromEl = $("summaryDateFrom");
    const dateToEl = $("summaryDateTo");
    const dateFrom = dateFromEl.value;
    const dateTo = dateToEl.value;
    dateFromEl.classList.remove("is-invalid");
    dateToEl.classList.remove("is-invalid");

    if (dateFrom && dateTo && dateTo < dateFrom) {
      dateToEl.classList.add("is-invalid");
      dateToEl.focus();
      setAlert("summaryModalAlert", "Date To cannot be earlier than Date From.");
      return null;
    }

    const params = new URLSearchParams();
    if (dateFrom) params.set("date_from", dateFrom);
    if (dateTo) params.set("date_to", dateTo);
    if ($("summaryStatus").value) params.set("status", $("summaryStatus").value);
    if ($("summaryType").value) params.set("request_type", $("summaryType").value);
    const qs = params.toString();
    return qs ? `?${qs}` : "";
  }

  $("openPrintSummaryModalBtn").addEventListener("click", () => {
    setAlert("summaryModalAlert", "");
    $("summaryDateFrom").classList.remove("is-invalid");
    $("summaryDateTo").classList.remove("is-invalid");
    printSummaryModal.show();
  });

  $("summaryResetFiltersBtn").addEventListener("click", () => {
    $("printSummaryForm").reset();
    $("summaryDateFrom").classList.remove("is-invalid");
    $("summaryDateTo").classList.remove("is-invalid");
    setAlert("summaryModalAlert", "");
  });

  $("summaryExportCsvBtn").addEventListener("click", () => {
    const qs = buildSummaryFilterQuery();
    if (qs === null) return;
    printSummaryModal.hide();
    window.location.href = `/api/admin/reports/export.csv${qs}`;
  });

  $("printSummaryForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const qs = buildSummaryFilterQuery();
    if (qs === null) return;
    printSummaryModal.hide();
    window.open(`/admin/print-summary.html${qs}`, "_blank", "noopener");
  });

  // -------------------------------------------------------------------------
  // Section 2: Work Requests Queue & Triage Drawer
  // -------------------------------------------------------------------------
  const REQUEST_STATUS_ORDER = {
    pending: 1,
    in_progress: 2,
    on_hold: 3,
    completed: 4,
    rejected: 5,
  };

  function sortRequestsByStatus(list) {
    return list.sort((a, b) => {
      const pa = REQUEST_STATUS_ORDER[a.status] || 6;
      const pb = REQUEST_STATUS_ORDER[b.status] || 6;
      if (pa !== pb) return pa - pb;
      return String(b.created_at || "").localeCompare(String(a.created_at || ""));
    });
  }

  function renderRequestsTable() {
    if (!cachedRequests.length) {
      setTableMsg("requestsTableBody", 7, "No work requests match your filters.");
      return;
    }
    sortRequestsByStatus(cachedRequests);
    $("requestsTableBody").innerHTML = cachedRequests
      .map((r) => {
        const cnt = (r.assigned_personnel || []).length;
        return `
          <tr>
            <td>
              <div class="fw-bold tabular-nums" style="color: var(--evsu-maroon);">${escapeHtml(r.tracking_code)}</div>
              <div class="text-muted-cc tabular-nums" style="font-size:0.78rem;">${escapeHtml(formatDate(r.created_at))}</div>
            </td>
            <td><div class="fw-semibold">${escapeHtml(r.requesting_office)}</div><div class="text-muted-cc">${escapeHtml(r.requested_by)}</div></td>
            <td><div class="fw-semibold">${escapeHtml(formatRequestType(r))}</div><div class="text-muted-cc text-truncate" style="max-width: 220px;">${escapeHtml(r.location)}</div></td>
            <td class="tabular-nums">
              <div class="fw-semibold">${escapeHtml(formatDuration(r))}</div>
            </td>
            <td class="tabular-nums"><div class="fw-semibold">${cnt} selected</div>${r.status === "pending" && cnt ? '<div class="text-muted-cc" style="font-size:0.78rem;">Auto-matched</div>' : ""}</td>
            <td>${statusBadge(r.status)}</td>
            <td class="text-end text-nowrap">
              <button type="button" class="btn btn-sm btn-primary me-1 btn-open-triage" data-id="${escapeHtml(r.id)}">View</button>
              <a href="/admin/print-form.html?id=${encodeURIComponent(r.id)}" target="_blank" rel="noopener" class="btn btn-sm btn-outline-secondary" title="Print Official EVSU-OC Form"><i class="bi bi-printer"></i></a>
            </td>
          </tr>`;
      })
      .join("");
  }

  function patchCachedRequest(updatedReq) {
    if (!updatedReq) return;
    const idx = cachedRequests.findIndex((r) => r.id === updatedReq.id);
    if (idx !== -1) {
      cachedRequests[idx] = { ...cachedRequests[idx], ...updatedReq };
      if (activeSection === "requests") renderRequestsTable();
    }
    if (!$("reqSearchInput").value.trim() && !$("reqStatusFilter").value && !$("reqTypeFilter").value && cachedRequests.length) {
      setPendingBadge(cachedRequests.filter((r) => r.status === "pending").length);
    }
  }

  async function loadRequests(passive = false) {
    const p = new URLSearchParams();
    const q = $("reqSearchInput").value.trim();
    const st = $("reqStatusFilter").value;
    const rt = $("reqTypeFilter").value;
    if (q) p.set("search", q);
    if (st) p.set("status", st);
    if (rt) p.set("request_type", rt);

    if (!cachedRequests.length) setTableMsg("requestsTableBody", 7, "Loading work requests...");
    try {
      const opts = passive === true ? { headers: { "X-CC-Passive": "1" } } : {};
      const data = await apiFetch(`/api/admin/requests${p.toString() ? `?${p.toString()}` : ""}`, opts);
      cachedRequests = data.requests || [];
      if (!q && !st && !rt) {
        setPendingBadge(cachedRequests.filter((r) => r.status === "pending").length);
      }
      renderRequestsTable();
    } catch (err) {
      if (!handleAuthError(err)) setTableMsg("requestsTableBody", 7, err.message, true);
    }
  }

  // Event delegation for Triage buttons across both Overview and Queue tables
  document.addEventListener("click", (e) => {
    const btn = e.target.closest(".btn-open-triage");
    if (btn) openTriageDrawer(btn.dataset.id);
  });

  $("reqStatusFilter").addEventListener("change", loadRequests);
  $("reqTypeFilter").addEventListener("change", loadRequests);
  $("reqSearchInput").addEventListener("input", () => {
    clearTimeout(searchDebounce);
    searchDebounce = setTimeout(loadRequests, 250);
  });
  $("clearReqFiltersBtn").addEventListener("click", () => {
    $("reqSearchInput").value = "";
    $("reqStatusFilter").value = "";
    $("reqTypeFilter").value = "";
    loadRequests();
  });
  $("refreshRequestsBtn").addEventListener("click", loadRequests);

  const getCheckedStaffIds = () =>
    Array.from(document.querySelectorAll(".triage-staff-cb:checked")).map((cb) => cb.value);

  const updateSelectedCount = () => {
    $("triageSelectedCount").textContent = `${getCheckedStaffIds().length} selected`;
  };

  function resetAdminCompleteProofPhoto() {
    adminCompleteProofFile = null;
    if (adminCompleteProofPreviewUrl) {
      URL.revokeObjectURL(adminCompleteProofPreviewUrl);
      adminCompleteProofPreviewUrl = null;
    }
    $("adminCompletePhotoInput").value = "";
    $("adminCompletePhotoPreviewImg").src = "";
    $("adminCompletePhotoMeta").textContent = "";
    $("adminCompletePhotoEmpty").classList.remove("d-none");
    $("adminCompletePhotoPreviewWrap").classList.add("d-none");
    $("adminCompletePhotoDropzone").classList.remove("cc-field-invalid");
    $("adminCompletePhotoError").classList.add("d-none");
    $("adminCompletePhotoError").textContent = "";
  }

  function renderTriageDrawer(req, roster) {
    currentTicket = req;
    $("triageRejectBox").classList.add("d-none");
    resetAdminCompleteProofPhoto();

    $("triageOffcanvasLabel").textContent = `Work Request ${req.tracking_code}`;
    $("triageHeaderSub").textContent = `${req.requesting_office} · ${req.location}`;
    $("triagePrintLink").href = `/admin/print-form.html?id=${encodeURIComponent(req.id)}`;
    $("triageStatusBadge").innerHTML = statusBadge(req.status);
    $("triageCreatedAt").textContent = `Filed ${formatDateTime(req.created_at)}`;

    $("triageOffice").textContent = req.requesting_office;
    $("triageRequester").textContent = req.requested_by;
    $("triageType").textContent = formatRequestType(req);
    $("triageLocation").textContent = req.location;
    $("triageDates").textContent = `${formatDate(req.date_start)} to ${formatDate(req.date_finish)}`;
    $("triageTimes").textContent =
      req.time_start && req.time_finish
        ? `${formatTime(req.time_start)} to ${formatTime(req.time_finish)}${req.time_duration ? ` (${req.time_duration})` : ""}`
        : req.time_duration || "Not specified";
    $("triageDescription").textContent = req.description_of_work;
    $("triagePhotoImg").src = req.photo_url;
    $("triagePhotoLink").href = req.photo_url;

    const resBox = $("triageResolutionBox");
    if (req.status === "completed") {
      const proofHtml = req.completion_photo_url
        ? `<div class="mt-2 pt-2 border-top border-success-subtle">
             <div class="small fw-semibold mb-1">Completion Proof Photo</div>
             <a href="${escapeHtml(req.completion_photo_url)}" target="_blank" rel="noopener" class="d-inline-block">
               <img src="${escapeHtml(req.completion_photo_url)}" alt="Completion proof photo" class="photo-preview-img" style="max-height: 220px;" />
             </a>
           </div>`
        : "";
      resBox.className = "alert alert-success mb-4";
      resBox.innerHTML = `<strong>Completed on ${escapeHtml(formatDateTime(req.completed_at))}</strong> by ${escapeHtml(req.completed_by_name || "MESO")}<div class="mt-1">${escapeHtml(req.completion_remarks || "")}</div>${proofHtml}`;
    } else if (req.status === "rejected") {
      resBox.className = "alert alert-danger mb-4";
      resBox.innerHTML = `<strong>Rejected:</strong> ${escapeHtml(req.rejection_reason || "")}`;
    } else {
      resBox.className = "d-none";
      resBox.innerHTML = "";
    }

    const st = req.status;
    const isPending = st === "pending";
    const isInProgress = st === "in_progress";
    const isOnHold = st === "on_hold";
    const isClosed = st === "completed" || st === "rejected";
    const staffLocked = isInProgress || isClosed || (isOnHold && Boolean(req.dispatched_at));

    const assignedMap = Object.fromEntries((req.assigned_personnel || []).map((p) => [p.id, p]));
    const targetTypes = new Set(
      [...parseRequestTypes(req), ...String(req.request_type_other || "").split(",")]
        .filter(Boolean)
        .map((s) => String(s).trim().toLowerCase())
    );
    const hasMatchingSpec = (p) =>
      (p.specializations || []).some((s) => targetTypes.has(String(s).trim().toLowerCase()));

    const sortedRoster = [...(roster || [])].sort((a, b) => {
      const aSelected = assignedMap[a.id] ? 1 : 0;
      const bSelected = assignedMap[b.id] ? 1 : 0;
      if (aSelected !== bSelected) return bSelected - aSelected;

      const aInactive = a.status === "inactive" ? 1 : 0;
      const bInactive = b.status === "inactive" ? 1 : 0;
      if (aInactive !== bInactive) return aInactive - bInactive;

      const aMatch = hasMatchingSpec(a) ? 1 : 0;
      const bMatch = hasMatchingSpec(b) ? 1 : 0;
      if (aMatch !== bMatch) return bMatch - aMatch;

      const aBusy = Number(a.active_jobs || 0) > 0 ? 1 : 0;
      const bBusy = Number(b.active_jobs || 0) > 0 ? 1 : 0;
      if (aBusy !== bBusy) return aBusy - bBusy;

      return (a.sort_order || 0) - (b.sort_order || 0);
    });

    $("triagePersonnelChecklist").innerHTML = sortedRoster
      .map((p) => {
        const assigned = assignedMap[p.id];
        const isInactive = p.status === "inactive";
        const isDisabled = isInactive || staffLocked;
        const activeJobs = Number(p.active_jobs || 0);
        const availabilityBadge = isInactive
          ? ""
          : activeJobs === 0
          ? `<span class="status-pill status-active" style="font-size:0.7rem;padding:0.1rem 0.5rem;">Available</span>`
          : `<span class="status-pill status-in_progress" style="font-size:0.7rem;padding:0.1rem 0.5rem;">${activeJobs} active ${activeJobs === 1 ? "job" : "jobs"}</span>`;
        const specText = formatSpecializations(p.specializations).join(", ");
        const meta = specText ? [specText] : [];
        if (assigned && assigned.is_auto_matched) meta.push("Auto-matched");
        else if (hasMatchingSpec(p)) meta.push("Matching specialization");
        if (p.status === "pending_activation") meta.push("Pending OTP activation");
        if (isInactive) meta.push("Inactive");

        return `
          <label class="personnel-check-row ${isInactive ? "opacity-50" : ""}" style="${staffLocked ? "cursor: default;" : ""}">
            <input type="checkbox" class="form-check-input mt-1 triage-staff-cb" value="${escapeHtml(p.id)}" ${assigned ? "checked" : ""} ${isDisabled ? "disabled" : ""} />
            <div class="flex-grow-1 min-w-0">
              <div class="d-flex justify-content-between align-items-center gap-2">
                <div class="d-flex align-items-center flex-wrap gap-2 min-w-0">
                  <span class="fw-semibold">${escapeHtml(formatName(p))}</span>
                  ${availabilityBadge}
                </div>
                <span class="text-muted-cc tabular-nums flex-shrink-0" style="font-size:0.8rem;">${escapeHtml(p.phone_number)}</span>
              </div>
              <div class="text-muted-cc" style="font-size:0.8rem;">${escapeHtml(meta.join(" · "))}</div>
            </div>
          </label>`;
      })
      .join("");
    $("triagePersonnelChecklist").scrollTop = 0;

    updateSelectedCount();
    $("triagePersonnelNeeded").value = req.personnel_needed || "";
    $("triagePersonnelNeeded").disabled = staffLocked;
    $("triagePersonnelNeeded").classList.remove("is-invalid");
    $("triageMaterials").value = req.materials_availability || "Not Applicable";
    $("triageAdminNotes").value = req.admin_notes || "";

    // Contextual action visibility:
    // - Pending: Approve + Reject only (no Place On Hold / Mark as Done)
    // - In Progress (Approved): Place On Hold + Mark as Done + Reject
    // - On Hold: Resume Work + (Mark as Done if previously dispatched) + Reject
    // - Completed / Rejected: hide action bar
    const canComplete = isInProgress || (isOnHold && Boolean(req.dispatched_at));
    $("triageActionBar").classList.toggle("d-none", isClosed);
    $("btnDispatchTriage").classList.toggle("d-none", !isPending);
    $("btnResumeTriage").classList.toggle("d-none", !isOnHold);
    $("btnHoldTriage").classList.toggle("d-none", !isInProgress);
    $("btnToggleCompleteBox").classList.toggle("d-none", !canComplete);
    $("adminCompletePhotoGroup").classList.toggle("d-none", !canComplete);
    $("btnToggleRejectBox").classList.toggle("d-none", isClosed);
    $("triageMaterials").disabled = isClosed;
    $("triageAdminNotes").disabled = isClosed;
  }

  function syncPersonnelNeededValidity() {
    const raw = $("triagePersonnelNeeded").value.trim();
    const needed = raw ? parseInt(raw, 10) : 0;
    const selected = getCheckedStaffIds().length;
    if (!needed || selected === needed) {
      $("triagePersonnelNeeded").classList.remove("is-invalid");
    }
  }

  $("triagePersonnelChecklist").addEventListener("change", (e) => {
    if (e.target.classList.contains("triage-staff-cb")) {
      updateSelectedCount();
      syncPersonnelNeededValidity();
    }
  });
  $("triagePersonnelNeeded").addEventListener("input", syncPersonnelNeededValidity);

  async function openTriageDrawer(requestId) {
    setAlert("triageAlert", "");
    try {
      // Always fetch fresh roster with live active_jobs availability counts
      const data = await apiFetch(`/api/admin/requests/${encodeURIComponent(requestId)}?include_roster=true`);
      cachedRoster = data.personnel_roster || [];
      renderTriageDrawer(data.request, cachedRoster);
      triageOffcanvas.show();
    } catch (err) {
      showToast(err.message || "Unable to open work request details.", "danger");
    }
  }

  function gatherTriagePayload() {
    const pNeeded = $("triagePersonnelNeeded").value.trim();
    return {
      assigned_personnel_ids: getCheckedStaffIds(),
      personnel_needed: pNeeded ? parseInt(pNeeded, 10) : null,
      materials_availability: $("triageMaterials").value || "Not Applicable",
      admin_notes: $("triageAdminNotes").value.trim(),
    };
  }

  async function runTriageAction(pathSuffix, method, payload, toastType = "success", btnId = null, optimistic = null) {
    if (!currentTicket) return null;
    setAlert("triageAlert", "");
    const btn = btnId ? $(btnId) : null;
    const prevTicket = { ...currentTicket, assigned_personnel: (currentTicket.assigned_personnel || []).slice() };

    // Apply optimistic UI update immediately (0ms feel) when provided
    if (optimistic) {
      const merged = { ...currentTicket, ...optimistic };
      renderTriageDrawer(merged, cachedRoster);
      patchCachedRequest(merged);
      if (optimistic._toast) showToast(optimistic._toast, toastType);
    } else if (btn) {
      btn.disabled = true;
    }

    try {
      const data = await apiFetch(`/api/admin/requests/${encodeURIComponent(prevTicket.id)}${pathSuffix}`, {
        method,
        body: payload instanceof FormData ? payload : JSON.stringify(payload),
      });
      if (!optimistic) showToast(data.message, toastType);
      renderTriageDrawer(data.request, cachedRoster);
      patchCachedRequest(data.request);
      if (activeSection === "overview") loadOverview();
      return data;
    } catch (err) {
      if (optimistic) {
        renderTriageDrawer(prevTicket, cachedRoster);
        patchCachedRequest(prevTicket);
        showToast(err.message || "Action failed.", "danger");
      }
      setAlert("triageAlert", err.message);
      return null;
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function approveOrResume(btnId) {
    const payload = gatherTriagePayload();
    const selectedCount = payload.assigned_personnel_ids.length;
    const needed = payload.personnel_needed;

    if (selectedCount === 0) {
      showTriageWarning({
        title: "No Personnel Selected",
        message: "Assign at least one maintenance personnel before approving this work request.",
        actionText: "Select Personnel",
        danger: false,
        onClose: () => $("triagePersonnelChecklist").scrollIntoView({ behavior: "smooth", block: "center" }),
      });
      return;
    }

    if (needed && selectedCount !== needed) {
      $("triagePersonnelNeeded").classList.add("is-invalid");
      const tooMany = selectedCount > needed;
      showTriageWarning({
        title: tooMany ? "Too Many Personnel Selected" : "Insufficient Personnel Assigned",
        message: tooMany
          ? `${selectedCount} personnel selected, but only ${needed} are needed. Uncheck extra personnel or increase the number needed.`
          : `Only ${selectedCount} personnel selected, but ${needed} are needed. Select more personnel or lower the number needed.`,
        actionText: "Review Personnel",
        danger: true,
        onClose: () => {
          $("triagePersonnelNeeded").scrollIntoView({ behavior: "smooth", block: "center" });
          $("triagePersonnelNeeded").focus();
        },
      });
      return;
    }

    $("triagePersonnelNeeded").classList.remove("is-invalid");
    if (payload.materials_availability === "Not Available") {
      payload.materials_availability = "Available";
    }
    const rosterMap = Object.fromEntries((cachedRoster || []).map((p) => [p.id, p]));
    const optimisticStaff = payload.assigned_personnel_ids.map((id) => rosterMap[id]).filter(Boolean);
    runTriageAction("/dispatch", "POST", payload, "success", btnId, {
      status: "in_progress",
      dispatched_at: currentTicket.dispatched_at || new Date().toISOString(),
      personnel_needed: payload.personnel_needed || selectedCount,
      materials_availability: payload.materials_availability,
      admin_notes: payload.admin_notes,
      assigned_personnel: optimisticStaff,
      _toast: `Work request ${currentTicket.tracking_code} approved.`,
    });
  }

  $("btnDispatchTriage").addEventListener("click", () => approveOrResume("btnDispatchTriage"));
  $("btnResumeTriage").addEventListener("click", () => approveOrResume("btnResumeTriage"));

  // Automatically place work request On Hold when Materials Availability is set to Not Available
  $("triageMaterials").addEventListener("change", () => {
    if (!currentTicket) return;
    if (currentTicket.status === "completed" || currentTicket.status === "rejected") return;
    if ($("triageMaterials").value === "Not Available" && currentTicket.status !== "on_hold") {
      const pNeeded = $("triagePersonnelNeeded").value.trim();
      runTriageAction(
        "/hold",
        "POST",
        {
          materials_availability: "Not Available",
          assigned_personnel_ids: getCheckedStaffIds(),
          personnel_needed: pNeeded ? parseInt(pNeeded, 10) : null,
          admin_notes: $("triageAdminNotes").value.trim() || "Placed on hold because materials are not available.",
        },
        "warning"
      );
    }
  });

  $("btnHoldTriage").addEventListener("click", () => {
    const pNeeded = $("triagePersonnelNeeded").value.trim();
    runTriageAction(
      "/hold",
      "POST",
      {
        materials_availability: $("triageMaterials").value || "Not Available",
        assigned_personnel_ids: getCheckedStaffIds(),
        personnel_needed: pNeeded ? parseInt(pNeeded, 10) : null,
        admin_notes: $("triageAdminNotes").value.trim() || "Placed on hold pending materials availability.",
      },
      "warning",
      "btnHoldTriage"
    );
  });

  $("btnToggleRejectBox").addEventListener("click", () => {
    $("triageRejectBox").classList.toggle("d-none");
    $("triageRejectReason").focus();
  });
  $("btnCancelReject").addEventListener("click", () => $("triageRejectBox").classList.add("d-none"));
  $("btnConfirmReject").addEventListener("click", async () => {
    const reason = $("triageRejectReason").value.trim();
    if (reason.length < 5) return setAlert("triageAlert", "Enter a clear rejection reason (at least 5 characters).");
    if (await runTriageAction("/reject", "POST", { rejection_reason: reason }, "danger", "btnConfirmReject")) {
      $("triageRejectReason").value = "";
    }
  });

  function handleAdminCompleteProofFile(file) {
    if (!file) return;
    if (!file.type || !file.type.startsWith("image/")) {
      $("adminCompletePhotoError").textContent = "Please choose a valid image file (JPEG, PNG, WEBP, GIF, or HEIC).";
      $("adminCompletePhotoError").classList.remove("d-none");
      $("adminCompletePhotoDropzone").classList.add("cc-field-invalid");
      return;
    }
    if (file.size > 10 * 1024 * 1024) {
      $("adminCompletePhotoError").textContent = "Photo is larger than 10 MB. Please choose a smaller image.";
      $("adminCompletePhotoError").classList.remove("d-none");
      $("adminCompletePhotoDropzone").classList.add("cc-field-invalid");
      return;
    }
    adminCompleteProofFile = file;
    if (adminCompleteProofPreviewUrl) URL.revokeObjectURL(adminCompleteProofPreviewUrl);
    adminCompleteProofPreviewUrl = URL.createObjectURL(file);
    $("adminCompletePhotoPreviewImg").src = adminCompleteProofPreviewUrl;
    const sizeText = file.size >= 1048576 ? `${(file.size / 1048576).toFixed(2)} MB` : `${Math.round(file.size / 1024)} KB`;
    $("adminCompletePhotoMeta").textContent = `${file.name} (${sizeText})`;
    $("adminCompletePhotoEmpty").classList.add("d-none");
    $("adminCompletePhotoPreviewWrap").classList.remove("d-none");
    $("adminCompletePhotoDropzone").classList.remove("cc-field-invalid");
    $("adminCompletePhotoError").classList.add("d-none");
    $("adminCompletePhotoError").textContent = "";
  }

  $("adminCompletePhotoDropzone").addEventListener("click", (e) => {
    if (e.target.closest("#replaceAdminCompletePhotoBtn")) return;
    $("adminCompletePhotoInput").click();
  });
  $("adminCompletePhotoDropzone").addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      $("adminCompletePhotoInput").click();
    }
  });
  $("replaceAdminCompletePhotoBtn").addEventListener("click", (e) => {
    e.stopPropagation();
    $("adminCompletePhotoInput").click();
  });
  $("adminCompletePhotoInput").addEventListener("change", () => {
    if ($("adminCompletePhotoInput").files && $("adminCompletePhotoInput").files[0]) {
      handleAdminCompleteProofFile($("adminCompletePhotoInput").files[0]);
    }
  });

  $("btnToggleCompleteBox").addEventListener("click", async () => {
    $("triageRejectBox").classList.add("d-none");
    if (!adminCompleteProofFile) {
      $("adminCompletePhotoDropzone").classList.add("cc-field-invalid");
      $("adminCompletePhotoError").textContent = "Attach a completion proof photo before marking as done.";
      $("adminCompletePhotoError").classList.remove("d-none");
      $("adminCompletePhotoDropzone").scrollIntoView({ behavior: "smooth", block: "center" });
      $("adminCompletePhotoDropzone").focus();
      return;
    }
    const btn = $("btnToggleCompleteBox");
    const origHtml = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1" role="status"></span>Completing...';
    try {
      const compressed = await compressImageFile(adminCompleteProofFile);
      const formData = new FormData();
      formData.append("photo", compressed, compressed.name || "completion-proof.jpg");
      const notes = $("triageAdminNotes").value.trim();
      if (notes) formData.append("completion_remarks", notes);

      if (await runTriageAction("/complete", "POST", formData, "success", "btnToggleCompleteBox")) {
        resetAdminCompleteProofPhoto();
      }
    } finally {
      btn.disabled = false;
      btn.innerHTML = origHtml;
    }
  });

  // -------------------------------------------------------------------------
  // Section 3: Maintenance Personnel Directory CRUD (Instant Optimistic UI)
  // -------------------------------------------------------------------------
  function renderPersonnelTable() {
    if (!cachedRoster || !cachedRoster.length) {
      setTableMsg("personnelTableBody", 7, "No maintenance personnel registered yet.");
      return;
    }
    cachedRoster.sort(
      (a, b) =>
        (a.sort_order || 0) - (b.sort_order || 0) ||
        String(a.last_name || "").localeCompare(String(b.last_name || "")) ||
        String(a.first_name || "").localeCompare(String(b.first_name || ""))
    );
    $("personnelTableBody").innerHTML = cachedRoster
      .map(
        (p) => `
        <tr>
          <td class="tabular-nums fw-semibold text-muted-cc">#${escapeHtml(p.sort_order)}</td>
          <td class="fw-semibold">${escapeHtml(formatName(p))}</td>
          <td class="tabular-nums">${escapeHtml(p.phone_number)}</td>
          <td>${escapeHtml(formatSpecializations(p.specializations).join(", ") || "—")}</td>
          <td>${statusBadge(p.status)}</td>
          <td class="tabular-nums">${p.active_jobs || 0} active / ${p.completed_jobs || 0} done</td>
          <td class="text-end text-nowrap">
            <button type="button" class="btn btn-sm btn-outline-primary me-1 btn-edit-staff" data-id="${escapeHtml(p.id)}">Edit</button>
            <button type="button" class="btn btn-sm btn-outline-danger btn-del-staff" data-id="${escapeHtml(p.id)}" title="Delete"><i class="bi bi-trash"></i></button>
          </td>
        </tr>`
      )
      .join("");
  }

  async function loadPersonnel(passive = false) {
    if (cachedRoster && cachedRoster.length) {
      renderPersonnelTable();
    } else {
      setTableMsg("personnelTableBody", 7, "Loading personnel directory...");
    }
    try {
      const opts = passive === true ? { headers: { "X-CC-Passive": "1" } } : {};
      const data = await apiFetch("/api/admin/personnel", opts);
      cachedRoster = data.personnel || [];
      renderPersonnelTable();
    } catch (err) {
      if (!handleAuthError(err)) setTableMsg("personnelTableBody", 7, err.message, true);
    }
  }

  $("personnelTableBody").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-id]");
    if (!btn || !cachedRoster) return;
    const staff = cachedRoster.find((p) => p.id === btn.dataset.id);
    if (!staff) return;

    if (btn.classList.contains("btn-edit-staff")) {
      openPersonnelModal(staff);
    } else if (btn.classList.contains("btn-del-staff")) {
      const staffName = formatName(staff);
      if (!window.confirm(`Delete ${staffName} from the directory?`)) return;
      // Optimistically remove and notify immediately in red (zero delay)
      const snapshot = cachedRoster.slice();
      cachedRoster = cachedRoster.filter((p) => p.id !== staff.id);
      renderPersonnelTable();
      showToast(`Deleted personnel record: ${staffName}.`, "danger");
      try {
        await apiFetch(`/api/admin/personnel/${encodeURIComponent(staff.id)}`, { method: "DELETE" });
      } catch (err) {
        cachedRoster = snapshot;
        renderPersonnelTable();
        showToast(err.message || "Unable to delete personnel record.", "danger");
      }
    }
  });

  function openPersonnelModal(staff = null) {
    setAlert("personnelFormError", "");
    [$("pFirstName"), $("pMiddleName"), $("pLastName"), $("pPhone"), $("pCustomSpec")].forEach((el) =>
      el.classList.remove("is-invalid")
    );
    $("pSpecGroup").classList.remove("cc-field-invalid");

    $("pEditId").value = staff ? staff.id : "";
    $("personnelModalLabel").textContent = staff ? "Edit Maintenance Personnel" : "Add Maintenance Personnel";
    $("pFirstName").value = staff ? staff.first_name || "" : "";
    $("pMiddleName").value = staff ? staff.middle_name || "" : "";
    $("pLastName").value = staff ? staff.last_name || "" : "";
    $("pPhone").value = staff ? sanitizePhLocalPhone(staff.phone_number) : "";

    const specs = staff ? staff.specializations || [] : [];
    const standardLower = new Set(STANDARD_SPECS.map((s) => s.toLowerCase()));
    document.querySelectorAll(".p-spec-check").forEach((cb) => {
      cb.checked = cb.value !== "Others" && specs.some((s) => s.toLowerCase() === cb.value.toLowerCase());
    });
    const customSpecs = specs.filter((s) => !standardLower.has(s.toLowerCase()));
    if (customSpecs.length) $("specOthers").checked = true;
    $("pCustomSpec").value = customSpecs.join(", ");
    syncCustomSpecRequired();

    const isActivated = Boolean(staff && staff.status !== "pending_activation");
    $("pStatusFieldWrap").classList.toggle("d-none", !isActivated);
    if (isActivated) {
      $("pStatusToggle").checked = staff.status === "active";
      syncPersonnelStatusToggleUI();
    }
    personnelModal.show();
  }

  function syncPersonnelStatusToggleUI() {
    const active = $("pStatusToggle").checked;
    const badge = $("pStatusBadge");
    badge.className = `status-pill ${active ? "status-active" : "status-inactive"}`;
    badge.textContent = active ? "Active" : "Inactive";
  }

  $("pStatusToggle").addEventListener("change", syncPersonnelStatusToggleUI);

  function syncCustomSpecRequired() {
    const othersChecked = $("specOthers").checked;
    $("pCustomSpecWrap").classList.toggle("d-none", !othersChecked);
    $("pCustomSpec").required = othersChecked;
    if (!othersChecked) $("pCustomSpec").classList.remove("is-invalid");
  }

  $("specOthers").addEventListener("change", () => {
    syncCustomSpecRequired();
    if ($("specOthers").checked && !$("pCustomSpec").value.trim()) {
      $("pCustomSpec").focus();
    }
  });
  $("pSpecGroup").addEventListener("change", () => $("pSpecGroup").classList.remove("cc-field-invalid"));
  $("pCustomSpec").addEventListener("input", () => {
    $("pSpecGroup").classList.remove("cc-field-invalid");
    if ($("pCustomSpec").value.trim()) $("pCustomSpec").classList.remove("is-invalid");
  });

  $("openAddPersonnelBtn").addEventListener("click", () => openPersonnelModal(null));

  $("personnelForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    setAlert("personnelFormError", "");

    const requiredOk = validateRequiredFields([$("pFirstName"), $("pLastName"), $("pPhone")]);

    // Merge checked standard checkboxes (excluding the "Others" trigger) + typed custom specializations
    const othersChecked = $("specOthers").checked;
    const checkedSpecs = Array.from(document.querySelectorAll(".p-spec-check:checked"))
      .map((cb) => cb.value)
      .filter((v) => v.toLowerCase() !== "others");
    const customSpecs = othersChecked
      ? $("pCustomSpec")
          .value.split(",")
          .map((s) => capitalizeFirst(s))
          .filter(Boolean)
      : [];

    const seen = new Set();
    const specs = [];
    for (const item of [...checkedSpecs, ...customSpecs]) {
      const key = item.toLowerCase();
      if (!seen.has(key)) {
        seen.add(key);
        specs.push(item);
      }
    }

    const customSpecMissing = othersChecked && customSpecs.length === 0;
    $("pCustomSpec").classList.toggle("is-invalid", customSpecMissing);

    const specsMissing = specs.length === 0;
    $("pSpecGroup").classList.toggle("cc-field-invalid", specsMissing);

    if (!requiredOk || specsMissing || customSpecMissing) {
      if (requiredOk && customSpecMissing) $("pCustomSpec").focus();
      else if (requiredOk && specsMissing) $("specElectrical").focus();
      return;
    }

    const editId = $("pEditId").value;
    const firstName = capitalizeName($("pFirstName").value);
    const middleName = capitalizeName($("pMiddleName").value) || null;
    const lastName = capitalizeName($("pLastName").value);
    const phoneLocal = sanitizePhLocalPhone($("pPhone").value);
    $("pPhone").value = phoneLocal;
    if (!isValidPhLocalPhone(phoneLocal)) {
      $("pPhone").classList.add("is-invalid");
      showTriageWarning({
        title: "Invalid Phone Number",
        message: "Enter 10 digits starting with 9 after +63 (e.g. +63 9171234567).",
        actionText: "OK",
        danger: true,
        onClose: () => $("pPhone").focus(),
      });
      return;
    }
    const phone = formatPhFullPhone(phoneLocal);

    // Reflect sanitized/capitalized values immediately in inputs
    $("pFirstName").value = firstName;
    $("pMiddleName").value = middleName || "";
    $("pLastName").value = lastName;

    const payload = {
      first_name: firstName,
      middle_name: middleName,
      last_name: lastName,
      phone_number: phone,
      specializations: specs,
    };
    if (editId && !$("pStatusFieldWrap").classList.contains("d-none")) {
      payload.status = $("pStatusToggle").checked ? "active" : "inactive";
    }

    const btn = $("savePersonnelBtn");
    btn.disabled = true;
    try {
      const res = await apiFetch(editId ? `/api/admin/personnel/${encodeURIComponent(editId)}` : "/api/admin/personnel", {
        method: editId ? "PUT" : "POST",
        body: JSON.stringify(payload),
      });
      const saved = res.personnel;
      cachedRoster = cachedRoster || [];
      if (editId) {
        const idx = cachedRoster.findIndex((p) => p.id === editId);
        if (idx !== -1) {
          cachedRoster[idx] = { ...cachedRoster[idx], ...saved };
        } else {
          cachedRoster.push({ active_jobs: 0, completed_jobs: 0, ...saved });
        }
      } else {
        cachedRoster.push({ active_jobs: 0, completed_jobs: 0, ...saved });
      }
      renderPersonnelTable();
      personnelModal.hide();
      showToast(res.message, "success");
    } catch (err) {
      if (/phone/i.test(err.message || "")) $("pPhone").classList.add("is-invalid");
      setAlert("personnelFormError", err.message || "Unable to save personnel record.");
    } finally {
      btn.disabled = false;
    }
  });

  // -------------------------------------------------------------------------
  // Section 4: SMS & Email Gateway Logs (Single Combined Request)
  // -------------------------------------------------------------------------
  function toggleLogTab(showSms) {
    $("tabSmsLogsBtn").classList.toggle("active", showSms);
    $("tabEmailLogsBtn").classList.toggle("active", !showSms);
    $("smsLogsPanel").classList.toggle("d-none", !showSms);
    $("emailLogsPanel").classList.toggle("d-none", showSms);
  }
  $("tabSmsLogsBtn").addEventListener("click", () => toggleLogTab(true));
  $("tabEmailLogsBtn").addEventListener("click", () => toggleLogTab(false));

  async function loadLogs() {
    setTableMsg("smsLogsTableBody", 6, "Loading SMS logs...");
    setTableMsg("emailLogsTableBody", 6, "Loading email logs...");
    try {
      const { sms_logs, email_logs } = await apiFetch("/api/admin/logs");
      if (!sms_logs.length) {
        setTableMsg("smsLogsTableBody", 6, "No SMS messages logged yet.");
      } else {
        $("smsLogsTableBody").innerHTML = sms_logs
          .map((l) => {
            const safeMsg = String(l.message_body || "").replace(/(OTP:\s*)\d{6}/g, "$1******");
            const recipientName = String(l.recipient_name || "Staff").replace(/^Test\s*\((.+)\)$/i, "$1");
            return `
            <tr>
              <td class="tabular-nums text-nowrap">${escapeHtml(formatDateTime(l.created_at))}</td>
              <td class="text-uppercase fw-semibold" style="font-size:0.78rem;">${escapeHtml(l.purpose)}</td>
              <td><div class="fw-semibold">${escapeHtml(recipientName)}</div><div class="text-muted-cc tabular-nums">${escapeHtml(l.recipient_phone)}</div></td>
              <td class="tabular-nums">${escapeHtml(l.tracking_code || "-")}</td>
              <td>${statusBadge(l.status)}</td>
              <td><div>${escapeHtml(safeMsg)}</div></td>
            </tr>`;
          })
          .join("");
      }

      if (!email_logs.length) {
        setTableMsg("emailLogsTableBody", 6, "No email alerts logged yet.");
      } else {
        $("emailLogsTableBody").innerHTML = email_logs
          .map(
            (l) => `
            <tr>
              <td class="tabular-nums text-nowrap">${escapeHtml(formatDateTime(l.created_at))}</td>
              <td class="text-uppercase fw-semibold" style="font-size:0.78rem;">${escapeHtml(l.provider)}</td>
              <td>${escapeHtml(l.recipient_email)}</td>
              <td class="tabular-nums">${escapeHtml(l.tracking_code || "-")}</td>
              <td>${statusBadge(l.status)}</td>
              <td><div class="fw-semibold">${escapeHtml(l.subject)}</div></td>
            </tr>`
          )
          .join("");
      }
    } catch (err) {
      if (!handleAuthError(err)) showToast(err.message || "Failed to load logs.", "danger");
    }
  }

  // -------------------------------------------------------------------------
  // Section 5: Admin Profile Settings & DRY 6-Box Gmail OTP Verification
  // -------------------------------------------------------------------------
  const adminOtpGroup = createOtpInputGroup("#adminOtpBoxes", "#adminOtpError");
  const otpInputs = adminOtpGroup.inputs;
  const resetOtpBoxes = adminOtpGroup.reset;
  const setOtpBoxesLocked = adminOtpGroup.setLocked;
  const getOtpCodeFromBoxes = adminOtpGroup.getCode;

  function hasProfileChanges() {
    if (!currentAdmin) return false;
    const first = capitalizeName($("profileFirstName").value);
    const middle = capitalizeName($("profileMiddleName").value) || "";
    const last = capitalizeName($("profileLastName").value);
    const email = sanitizeText($("profileEmail").value).toLowerCase();
    return (
      first !== (currentAdmin.first_name || "") ||
      middle !== (currentAdmin.middle_name || "") ||
      last !== (currentAdmin.last_name || "") ||
      email !== (currentAdmin.email || "").toLowerCase()
    );
  }

  function syncSaveProfileButton() {
    $("saveProfileBtn").disabled = !hasProfileChanges();
  }

  function syncChangeEmailButton() {
    if (!currentAdmin) return;
    const typed = sanitizeText($("profileEmail").value).toLowerCase();
    const current = (currentAdmin.email || "").toLowerCase();
    const looksValid = typed.includes("@") && typed.split("@")[1] && typed.split("@")[1].includes(".");
    const hasChanged = Boolean(typed && typed !== current && looksValid);
    $("startEmailChangeBtn").disabled = !hasChanged;
  }

  ["profileFirstName", "profileMiddleName", "profileLastName"].forEach((id) => {
    $(id).addEventListener("input", syncSaveProfileButton);
  });

  $("profileEmail").addEventListener("input", () => {
    emailChangeToken = null;
    syncChangeEmailButton();
    syncSaveProfileButton();
  });

  const SIG_INPUT_IDS = [
    "sigRecPrefix", "sigRecFirst", "sigRecMiddle", "sigRecLast", "sigRecPosition",
    "sigAppPrefix", "sigAppFirst", "sigAppMiddle", "sigAppLast", "sigAppPosition",
  ];

  function populateSignatoriesForm(sigs) {
    if (!sigs) return;
    const rec = sigs.recommending || {};
    const app = sigs.approved_by || {};
    $("sigRecPrefix").value = rec.prefix_title || "";
    $("sigRecFirst").value = rec.first_name || "";
    $("sigRecMiddle").value = rec.middle_name || "";
    $("sigRecLast").value = rec.last_name || "";
    $("sigRecPosition").value = rec.position_title || rec.full_title || "";
    $("sigAppPrefix").value = app.prefix_title || "";
    $("sigAppFirst").value = app.first_name || "";
    $("sigAppMiddle").value = app.middle_name || "";
    $("sigAppLast").value = app.last_name || "";
    $("sigAppPosition").value = app.position_title || app.full_title || "";
    SIG_INPUT_IDS.forEach((id) => $(id).classList.remove("is-invalid"));
    syncSaveSignatoriesButton();
  }

  function readSignatoriesPayload() {
    return {
      recommending: {
        prefix_title: sanitizeText($("sigRecPrefix").value) || null,
        first_name: capitalizeName($("sigRecFirst").value),
        middle_name: capitalizeName($("sigRecMiddle").value) || null,
        last_name: capitalizeName($("sigRecLast").value),
        position_title: sanitizeText($("sigRecPosition").value),
      },
      approved_by: {
        prefix_title: sanitizeText($("sigAppPrefix").value) || null,
        first_name: capitalizeName($("sigAppFirst").value),
        middle_name: capitalizeName($("sigAppMiddle").value) || null,
        last_name: capitalizeName($("sigAppLast").value),
        position_title: sanitizeText($("sigAppPosition").value),
      },
    };
  }

  function hasSignatoriesChanges() {
    if (!cachedSignatories) return false;
    const cur = readSignatoriesPayload();
    for (const key of ["recommending", "approved_by"]) {
      const saved = cachedSignatories[key] || {};
      const next = cur[key];
      if (
        (next.prefix_title || "") !== (saved.prefix_title || "") ||
        next.first_name !== (saved.first_name || "") ||
        (next.middle_name || "") !== (saved.middle_name || "") ||
        next.last_name !== (saved.last_name || "") ||
        next.position_title !== (saved.position_title || saved.full_title || "")
      ) {
        return true;
      }
    }
    return false;
  }

  function syncSaveSignatoriesButton() {
    $("saveSignatoriesBtn").disabled = !hasSignatoriesChanges();
  }

  SIG_INPUT_IDS.forEach((id) => {
    $(id).addEventListener("input", syncSaveSignatoriesButton);
  });

  async function loadSignatoriesView() {
    setAlert("signatoriesAlert", "");
    try {
      const data = await apiFetch("/api/admin/signatories");
      cachedSignatories = data.signatories || null;
      populateSignatoriesForm(cachedSignatories);
    } catch (err) {
      if (!handleAuthError(err)) setAlert("signatoriesAlert", err.message || "Unable to load official signatories.");
    }
  }

  $("adminSignatoriesForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    setAlert("signatoriesAlert", "");
    if (!hasSignatoriesChanges()) return;
    if (
      !validateRequiredFields([
        $("sigRecFirst"),
        $("sigRecLast"),
        $("sigRecPosition"),
        $("sigAppFirst"),
        $("sigAppLast"),
        $("sigAppPosition"),
      ])
    ) {
      return;
    }

    const payload = readSignatoriesPayload();
    const btn = $("saveSignatoriesBtn");
    btn.disabled = true;
    try {
      const data = await apiFetch("/api/admin/signatories", {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      cachedSignatories = data.signatories || null;
      populateSignatoriesForm(cachedSignatories);
      setAlert("signatoriesAlert", data.message, "success");
      showToast(data.message, "success");
    } catch (err) {
      if (!handleAuthError(err)) setAlert("signatoriesAlert", err.message || "Unable to update signatories.");
    } finally {
      syncSaveSignatoriesButton();
    }
  });

  function loadProfileView() {
    if (!currentAdmin) return;
    emailChangeToken = null;
    setAlert("profileInfoAlert", "");
    setAlert("profilePasswordAlert", "");
    setAlert("testSmsAlert", "");
    clearProfilePasswordErrors();
    $("profileFirstName").value = currentAdmin.first_name || "";
    $("profileMiddleName").value = currentAdmin.middle_name || "";
    $("profileLastName").value = currentAdmin.last_name || "";
    $("profileEmail").value = currentAdmin.email || "";
    syncChangeEmailButton();
    syncSaveProfileButton();
    loadSignatoriesView();
  }

  // DRY password strength checklist (reuses shared api.js helper)
  const updateAdminPasswordChecklist = () =>
    evaluatePasswordChecklist($("profileNewPassword"), $("profileConfirmPassword"), "adminPw").allOk;
  const updateForgotPasswordChecklist = () =>
    evaluatePasswordChecklist($("forgotNewPassword"), $("forgotConfirmPassword"), "forgotPw").allOk;

  $("profileNewPassword").addEventListener("input", updateAdminPasswordChecklist);
  $("profileConfirmPassword").addEventListener("input", updateAdminPasswordChecklist);
  $("forgotNewPassword").addEventListener("input", updateForgotPasswordChecklist);
  $("forgotConfirmPassword").addEventListener("input", updateForgotPasswordChecklist);

  $("adminProfileForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    setAlert("profileInfoAlert", "");
    if (!hasProfileChanges()) return;
    if (!validateRequiredFields([$("profileFirstName"), $("profileLastName"), $("profileEmail")])) return;

    const firstName = capitalizeName($("profileFirstName").value);
    const middleName = capitalizeName($("profileMiddleName").value) || null;
    const lastName = capitalizeName($("profileLastName").value);
    const email = sanitizeText($("profileEmail").value).toLowerCase();
    $("profileFirstName").value = firstName;
    $("profileMiddleName").value = middleName || "";
    $("profileLastName").value = lastName;

    const btn = $("saveProfileBtn");
    btn.disabled = true;
    try {
      const payload = { first_name: firstName, middle_name: middleName, last_name: lastName, email };
      if (emailChangeToken) payload.email_change_token = emailChangeToken;
      const data = await apiFetch("/api/admin/profile", { method: "PUT", body: JSON.stringify(payload) });
      currentAdmin = data.admin;
      emailChangeToken = null;
      $("adminSidebarName").textContent = formatName(currentAdmin);
      $("profileEmail").value = currentAdmin.email;
      syncChangeEmailButton();
      setAlert("profileInfoAlert", data.message, "success");
      showToast(data.message, "success");
    } catch (err) {
      if (!handleAuthError(err)) setAlert("profileInfoAlert", err.message || "Unable to update profile.");
    } finally {
      syncSaveProfileButton();
    }
  });

  const adminOtpCooldownCtrl = createCooldownTimer($("resendAdminOtpBtn"), "Resend OTP");
  const startAdminOtpCooldown = (seconds) => adminOtpCooldownCtrl.start(seconds);

  function showOtpModalStep(step) {
    $("forgotEmailForm").classList.toggle("d-none", step !== "email");
    $("adminOtpConfirmForm").classList.toggle("d-none", step !== "otp");
    $("forgotNewPasswordForm").classList.toggle("d-none", step !== "new_password");
  }

  async function triggerAdminOtpEmail(purpose, openModalAfter = false) {
    adminOtpPurpose = purpose;
    const isEmailChange = purpose === "email_change";
    const isForgot = purpose === "forgot_password";
    const endpoint = isForgot
      ? "/api/admin/forgot-password/request-otp"
      : isEmailChange
      ? "/api/admin/profile/email-change/request-otp"
      : "/api/admin/profile/password-reset/request-otp";
    const triggerBtn = isForgot
      ? $("sendForgotEmailOtpBtn")
      : isEmailChange
      ? $("startEmailChangeBtn")
      : $("requestAdminOtpBtn");
    const resendBtn = $("resendAdminOtpBtn");

    triggerBtn.disabled = true;
    resendBtn.disabled = true;
    try {
      const opts = { method: "POST" };
      if (isForgot) {
        const targetEmail = openModalAfter
          ? sanitizeText($("forgotEmailInput").value).toLowerCase()
          : forgotResetEmail;
        opts.body = JSON.stringify({ email: targetEmail });
      } else if (!isEmailChange) {
        opts.body = JSON.stringify({ current_password: $("profileCurrentPassword").value });
      }
      const data = await apiFetch(endpoint, opts);
      if (isForgot) forgotResetEmail = data.email;

      showOtpModalStep("otp");
      $("adminOtpModalLabel").textContent = isForgot
        ? "Forgot Password Verification"
        : isEmailChange
        ? "Verify Email Change OTP"
        : "Verify Password Reset OTP";
      $("confirmAdminOtpBtn").textContent = isForgot
        ? "Verify OTP"
        : isEmailChange
        ? "Verify & Update Email"
        : "Confirm Password Reset";
      $("adminOtpModalEmail").textContent = data.email;
      $("confirmAdminOtpBtn").disabled = false;
      resetOtpBoxes(false);
      startAdminOtpCooldown(data.cooldown_seconds || 60);
      if (openModalAfter && !isForgot) adminOtpModal.show();
      setTimeout(() => otpInputs[0] && otpInputs[0].focus(), 200);
    } catch (err) {
      if (err.status === 429 && err.retryAfter) {
        startAdminOtpCooldown(parseInt(err.retryAfter, 10) || 60);
      } else {
        resendBtn.disabled = false;
      }
      if (isForgot && openModalAfter) {
        setFieldError($("forgotEmailInput"), $("forgotEmailError"), err.message || "Invalid email address");
        $("forgotEmailInput").focus();
      } else if (!isEmailChange && !isForgot && openModalAfter && /current password/i.test(err.message || "")) {
        setFieldError($("profileCurrentPassword"), $("profileCurrentPasswordError"), "Invalid current password");
        $("profileCurrentPassword").focus();
      } else if (!openModalAfter) {
        if (isForgot || !handleAuthError(err)) {
          adminOtpGroup.showError(err.message || "Failed to resend OTP.");
        }
      } else {
        const targetAlert = isEmailChange ? "profileInfoAlert" : "profilePasswordAlert";
        if (!handleAuthError(err)) setAlert(targetAlert, err.message || "Failed to send OTP.");
      }
    } finally {
      if (isEmailChange) syncChangeEmailButton();
      else triggerBtn.disabled = false;
    }
  }

  $("forgotPasswordBtn").addEventListener("click", () => {
    clearLoginErrors();
    clearFieldError($("forgotEmailInput"), $("forgotEmailError"));
    clearForgotPasswordErrors();
    forgotResetEmail = "";
    forgotResetToken = "";
    const emailInput = $("forgotEmailInput");
    emailInput.value = sanitizeText($("adminEmail").value).toLowerCase();
    showOtpModalStep("email");
    adminOtpModal.show();
    setTimeout(() => emailInput.focus(), 200);
  });

  $("forgotEmailForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const emailInput = $("forgotEmailInput");
    clearFieldError(emailInput, $("forgotEmailError"));
    const email = sanitizeText(emailInput.value).toLowerCase();
    emailInput.value = email;
    if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      setFieldError(emailInput, $("forgotEmailError"), "Invalid email address");
      emailInput.focus();
      return;
    }
    await triggerAdminOtpEmail("forgot_password", true);
  });

  $("startEmailChangeBtn").addEventListener("click", () => {
    setAlert("profileInfoAlert", "");
    const typed = sanitizeText($("profileEmail").value).toLowerCase();
    if (!typed || typed === (currentAdmin && currentAdmin.email || "").toLowerCase()) return;
    triggerAdminOtpEmail("email_change", true);
  });

  $("adminPasswordResetForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    setAlert("profilePasswordAlert", "");
    clearProfilePasswordErrors();

    const curInput = $("profileCurrentPassword");
    let firstInvalid = null;
    if (!curInput.value) {
      setFieldError(curInput, $("profileCurrentPasswordError"), "Enter your current password");
      firstInvalid = curInput;
    }
    const { allOk, firstInvalid: pwFirstInvalid } = validatePasswordFields(
      $("profileNewPassword"),
      $("profileNewPasswordError"),
      $("profileConfirmPassword"),
      $("profileConfirmPasswordError"),
      "adminPw"
    );
    if (!firstInvalid) firstInvalid = pwFirstInvalid;
    if (firstInvalid || !allOk) {
      if (firstInvalid) firstInvalid.focus();
      return;
    }
    await triggerAdminOtpEmail("password_reset", true);
  });

  $("resendAdminOtpBtn").addEventListener("click", () => triggerAdminOtpEmail(adminOtpPurpose, false));

  $("adminOtpConfirmForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    adminOtpGroup.clearError();
    const code = getOtpCodeFromBoxes();
    if (code.length !== 6) {
      adminOtpGroup.highlightMissing();
      adminOtpGroup.showError("Enter all 6 digits");
      return;
    }

    const btn = $("confirmAdminOtpBtn");
    btn.disabled = true;
    try {
      if (adminOtpPurpose === "forgot_password") {
        const data = await apiFetch("/api/admin/forgot-password/verify-otp", {
          method: "POST",
          body: JSON.stringify({ email: forgotResetEmail, otp_code: code }),
        });
        forgotResetToken = data.reset_token;
        $("forgotResetEmail").textContent = data.email;
        $("forgotNewPasswordForm").reset();
        clearForgotPasswordErrors();
        updateForgotPasswordChecklist();
        showOtpModalStep("new_password");
        setTimeout(() => $("forgotNewPassword").focus(), 150);
      } else if (adminOtpPurpose === "email_change") {
        const verifyRes = await apiFetch("/api/admin/profile/email-change/verify-otp", {
          method: "POST",
          body: JSON.stringify({ otp_code: code }),
        });
        const newEmail = sanitizeText($("profileEmail").value).toLowerCase();
        const firstName = capitalizeName($("profileFirstName").value) || currentAdmin.first_name;
        const middleName = capitalizeName($("profileMiddleName").value) || null;
        const lastName = capitalizeName($("profileLastName").value) || currentAdmin.last_name;
        const updated = await apiFetch("/api/admin/profile", {
          method: "PUT",
          body: JSON.stringify({
            first_name: firstName,
            middle_name: middleName,
            last_name: lastName,
            email: newEmail,
            email_change_token: verifyRes.email_change_token,
          }),
        });
        currentAdmin = updated.admin;
        emailChangeToken = null;
        $("adminSidebarName").textContent = formatName(currentAdmin);
        $("profileEmail").value = currentAdmin.email;
        syncChangeEmailButton();
        syncSaveProfileButton();
        adminOtpModal.hide();
        setAlert("profileInfoAlert", "Email address updated successfully.", "success");
        showToast("Email address updated successfully.", "success");
      } else {
        const data = await apiFetch("/api/admin/profile/password-reset/confirm", {
          method: "POST",
          body: JSON.stringify({
            current_password: $("profileCurrentPassword").value,
            otp_code: code,
            new_password: $("profileNewPassword").value,
            confirm_password: $("profileConfirmPassword").value,
          }),
        });
        adminOtpModal.hide();
        $("adminPasswordResetForm").reset();
        clearProfilePasswordErrors();
        updateAdminPasswordChecklist();
        setAlert("profilePasswordAlert", data.message, "success");
        showToast(data.message, "success");
      }
    } catch (err) {
      if (adminOtpPurpose !== "forgot_password" && handleAuthError(err)) return;
      const msg = err.message || "Invalid OTP code";
      const locked = /maximum otp retries|expired|resend/i.test(msg);
      if (locked) {
        setOtpBoxesLocked(true, true);
        adminOtpGroup.markInvalid(false);
        adminOtpGroup.showError(msg);
        btn.disabled = true;
        startAdminOtpCooldown(0);
      } else {
        adminOtpGroup.markInvalid(true);
        adminOtpGroup.showError("Invalid OTP code");
        btn.disabled = false;
      }
      return;
    }
    btn.disabled = false;
  });

  $("forgotNewPasswordForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    clearForgotPasswordErrors();
    const { allOk, firstInvalid } = validatePasswordFields(
      $("forgotNewPassword"),
      $("forgotNewPasswordError"),
      $("forgotConfirmPassword"),
      $("forgotConfirmPasswordError"),
      "forgotPw"
    );
    if (!allOk) {
      if (firstInvalid) firstInvalid.focus();
      return;
    }
    const btn = $("saveForgotPwBtn");
    btn.disabled = true;
    try {
      const data = await apiFetch("/api/admin/forgot-password/reset", {
        method: "POST",
        body: JSON.stringify({
          reset_token: forgotResetToken,
          new_password: $("forgotNewPassword").value,
          confirm_password: $("forgotConfirmPassword").value,
        }),
      });
      forgotResetToken = "";
      $("forgotNewPasswordForm").reset();
      clearForgotPasswordErrors();
      adminOtpModal.hide();
      enterConsole(data.admin, data.session_timeout_minutes);
      showToast(data.message, "success");
    } catch (err) {
      const msg = err.message || "Unable to reset password.";
      if (/match/i.test(msg)) {
        setFieldError($("forgotConfirmPassword"), $("forgotConfirmPasswordError"), "Passwords do not match");
        $("forgotConfirmPassword").focus();
      } else {
        setFieldError($("forgotNewPassword"), $("forgotNewPasswordError"), msg);
        $("forgotNewPassword").focus();
      }
    } finally {
      btn.disabled = false;
    }
  });

  $("adminTestSmsForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    setAlert("testSmsAlert", "");
    if (!validateRequiredFields([$("testSmsPhone")])) return;
    const smsPhoneLocal = sanitizePhLocalPhone($("testSmsPhone").value);
    $("testSmsPhone").value = smsPhoneLocal;
    if (!isValidPhLocalPhone(smsPhoneLocal)) {
      $("testSmsPhone").classList.add("is-invalid");
      $("testSmsPhone").focus();
      setAlert("testSmsAlert", "Enter 10 digits starting with 9 after +63.", "danger");
      return;
    }

    const btn = $("sendTestSmsBtn");
    const origHtml = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1" role="status"></span>Sending';
    try {
      const msg = sanitizeText($("testSmsMessage").value);
      const data = await apiFetch("/api/admin/sms/test", {
        method: "POST",
        body: JSON.stringify({
          phone_number: formatPhFullPhone(smsPhoneLocal),
          message: msg || null,
        }),
      });
      setAlert("testSmsAlert", data.message, "success");
      showToast(data.message, "success");
      $("testSmsMessage").value = "";
    } catch (err) {
      if (handleAuthError(err)) return;
      if (/phone/i.test(err.message || "")) $("testSmsPhone").classList.add("is-invalid");
      setAlert("testSmsAlert", err.message || "Unable to send test SMS.", "danger");
    } finally {
      btn.disabled = false;
      btn.innerHTML = origHtml;
    }
  });

  // -------------------------------------------------------------------------
  // First-Time Admin Setup & Super Admin Account Management
  // -------------------------------------------------------------------------
  [$("setupNewPassword"), $("setupConfirmPassword")].forEach((el) =>
    el.addEventListener("input", () => evaluatePasswordChecklist($("setupNewPassword"), $("setupConfirmPassword"), "setupPw"))
  );

  $("setupLogoutBtn").addEventListener("click", async () => {
    await apiFetch("/api/admin/logout", { method: "POST" }).catch(() => {});
    enterLogin();
  });

  $("adminSetupForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    setAlert("adminSetupAlert", "");
    clearFieldError($("setupNewPassword"), $("setupNewPasswordError"));
    clearFieldError($("setupConfirmPassword"), $("setupConfirmPasswordError"));

    const namesOk = validateRequiredFields([$("setupFirstName"), $("setupLastName")]);
    const { allOk, firstInvalid } = validatePasswordFields(
      $("setupNewPassword"),
      $("setupNewPasswordError"),
      $("setupConfirmPassword"),
      $("setupConfirmPasswordError"),
      "setupPw"
    );
    if (!namesOk) return;
    if (!allOk) {
      if (firstInvalid) firstInvalid.focus();
      return;
    }

    const first = capitalizeName($("setupFirstName").value);
    const middle = capitalizeName($("setupMiddleName").value);
    const last = capitalizeName($("setupLastName").value);
    const btn = $("completeSetupBtn");
    const origText = btn.textContent;
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-2" role="status"></span>Saving...';
    try {
      const data = await apiFetch("/api/admin/complete-setup", {
        method: "POST",
        body: JSON.stringify({
          first_name: first,
          middle_name: middle || null,
          last_name: last,
          new_password: $("setupNewPassword").value,
          confirm_password: $("setupConfirmPassword").value,
        }),
      });
      showToast(data.message || "Account setup complete.", "success");
      enterConsole(data.admin, data.session_timeout_minutes);
    } catch (err) {
      if (handleAuthError(err)) return;
      const msg = err.message || "Unable to complete account setup.";
      if (/password/i.test(msg)) {
        setFieldError($("setupNewPassword"), $("setupNewPasswordError"), msg);
        $("setupNewPassword").focus();
      } else {
        setAlert("adminSetupAlert", msg, "danger");
      }
    } finally {
      btn.disabled = false;
      btn.textContent = origText;
    }
  });

  async function loadAdminAccounts() {
    if (!currentAdmin || currentAdmin.role !== "super_admin") return;
    setTableMsg("adminsTableBody", 5, "Loading admin accounts...");
    try {
      const data = await apiFetch("/api/admin/admins");
      const admins = data.admins || [];
      if (!admins.length) {
        setTableMsg("adminsTableBody", 5, "No admin accounts found.");
        return;
      }
      $("adminsTableBody").innerHTML = admins
        .map((a) => {
          const isSelf = currentAdmin && a.id === currentAdmin.id;
          const isSuper = a.role === "super_admin";
          const nameHtml = a.must_complete_setup
            ? `<span class="status-pill status-pending">Pending setup</span>`
            : `<span class="fw-semibold">${escapeHtml(a.display_name || formatName(a))}</span>`;
          const roleHtml = isSuper
            ? `<span class="badge text-bg-dark">Super Admin</span>`
            : `<span class="badge text-bg-secondary">MESO Admin</span>`;
          const statusHtml = a.is_active
            ? `<span class="status-pill status-active">Active</span>`
            : `<span class="status-pill status-inactive">Disabled</span>`;

          const resendBtn =
            a.must_complete_setup && a.is_active
              ? `<button type="button" class="btn btn-sm btn-outline-secondary resend-admin-invite-btn" data-id="${a.id}">
                   <i class="bi bi-envelope me-1"></i>Resend Invite
                 </button>`
              : "";
          const toggleHtml = isSelf
            ? `<span class="text-muted-cc small">Current account</span>`
            : `<div class="form-check form-switch d-inline-block m-0 align-middle" title="${a.is_active ? "Disable account" : "Enable account"}">
                 <input class="form-check-input cc-status-switch toggle-admin-status-input" type="checkbox" role="switch"
                   data-id="${a.id}" ${a.is_active ? "checked" : ""} aria-label="Toggle status for ${escapeHtml(a.email)}" />
               </div>`;

          return `
            <tr>
              <td>${nameHtml}</td>
              <td>${escapeHtml(a.email)}</td>
              <td>${roleHtml}</td>
              <td>${statusHtml}</td>
              <td class="text-end">
                <div class="d-inline-flex align-items-center justify-content-end gap-2">
                  ${resendBtn}
                  ${toggleHtml}
                </div>
              </td>
            </tr>
          `;
        })
        .join("");

      $("adminsTableBody").querySelectorAll(".toggle-admin-status-input").forEach((sw) => {
        sw.addEventListener("change", async () => {
          const targetId = sw.dataset.id;
          const nextState = sw.checked;
          sw.disabled = true;
          try {
            const res = await apiFetch(`/api/admin/admins/${targetId}/status`, {
              method: "PATCH",
              body: JSON.stringify({ is_active: nextState }),
            });
            showToast(res.message || "Admin account updated.", "success");
            loadAdminAccounts();
          } catch (err) {
            sw.checked = !nextState;
            if (!handleAuthError(err)) showToast(err.message || "Unable to update admin status.", "danger");
          } finally {
            sw.disabled = false;
          }
        });
      });

      $("adminsTableBody").querySelectorAll(".resend-admin-invite-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const targetId = btn.dataset.id;
          const origHtml = btn.innerHTML;
          btn.disabled = true;
          btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1" role="status"></span>Sending';
          try {
            const res = await apiFetch(`/api/admin/admins/${targetId}/resend-invite`, { method: "POST" });
            showToast(res.message || "Invitation resent.", "success");
          } catch (err) {
            if (!handleAuthError(err)) showToast(err.message || "Unable to resend invite.", "danger");
          } finally {
            btn.disabled = false;
            btn.innerHTML = origHtml;
          }
        });
      });
    } catch (err) {
      if (!handleAuthError(err)) setTableMsg("adminsTableBody", 5, err.message || "Unable to load admin accounts.", true);
    }
  }

  $("openAddAdminModalBtn").addEventListener("click", () => {
    $("addAdminForm").reset();
    setAlert("addAdminAlert", "");
    clearFieldError($("newAdminEmail"), $("newAdminEmailError"));
    addAdminModal.show();
    setTimeout(() => $("newAdminEmail").focus(), 200);
  });

  $("addAdminForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    setAlert("addAdminAlert", "");
    clearFieldError($("newAdminEmail"), $("newAdminEmailError"));

    const email = ($("newAdminEmail").value || "").trim().toLowerCase();
    if (!email || !email.includes("@") || !email.split("@")[1]?.includes(".")) {
      setFieldError($("newAdminEmail"), $("newAdminEmailError"), "Enter a valid Gmail address.");
      $("newAdminEmail").focus();
      return;
    }

    const btn = $("saveNewAdminBtn");
    const origText = btn.textContent;
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1" role="status"></span>Sending...';
    try {
      const res = await apiFetch("/api/admin/admins", {
        method: "POST",
        body: JSON.stringify({ email }),
      });
      addAdminModal.hide();
      showToast(res.message || `Invitation sent to ${email}.`, "success");
      loadAdminAccounts();
    } catch (err) {
      if (handleAuthError(err)) return;
      const msg = err.message || "Unable to add admin account.";
      if (/email|exists/i.test(msg)) {
        setFieldError($("newAdminEmail"), $("newAdminEmailError"), msg);
        $("newAdminEmail").focus();
      } else {
        setAlert("addAdminAlert", msg, "danger");
      }
    } finally {
      btn.disabled = false;
      btn.textContent = origText;
    }
  });

  // Check existing session on load
  (async function init() {
    try {
      const data = await apiFetch("/api/admin/me");
      enterConsole(data.admin, data.session_timeout_minutes);
    } catch {
      enterLogin();
    }
  })();
})();
