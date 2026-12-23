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
    createOtpInputGroup,
    showToast,
  } = window.CampusCare;

  const bootLoader = document.getElementById("personnelBootLoader");
  const authView = document.getElementById("personnelAuthView");
  const dashboardView = document.getElementById("personnelDashboardView");
  const logoutBtn = document.getElementById("personnelLogoutBtn");
  const jobsSectionHeading = document.getElementById("jobsSectionHeading");
  const authAlert = document.getElementById("authAlert");

  // Tabs
  const tabLoginBtn = document.getElementById("tabLoginBtn");
  const tabActivateBtn = document.getElementById("tabActivateBtn");
  const loginForm = document.getElementById("personnelLoginForm");
  const activateWizard = document.getElementById("activateWizard");
  const switchToActivateLink = document.getElementById("switchToActivateLink");

  // Activation steps
  const step1Form = document.getElementById("activateStep1Form");
  const step2Form = document.getElementById("activateStep2Form");
  const step3Form = document.getElementById("activateStep3Form");
  const actPhoneInput = document.getElementById("actPhone");
  const otpGroup = createOtpInputGroup("#personnelOtpBoxes");
  const verifyOtpBtn = document.getElementById("verifyOtpBtn");
  const actOtpExpiryLabel = document.getElementById("actOtpExpiryLabel");
  const resendOtpBtn = document.getElementById("resendOtpBtn");
  const changePhoneBtn = document.getElementById("changePhoneBtn");
  const actNewPassword = document.getElementById("actNewPassword");
  const actConfirmPassword = document.getElementById("actConfirmPassword");

  // Dashboard
  const jobsListContainer = document.getElementById("jobsListContainer");
  const jobTabs = document.querySelectorAll("#jobStatusTabs button[data-status]");
  const completeModalEl = document.getElementById("completeJobModal");
  const completeModal = new window.bootstrap.Modal(completeModalEl);
  const photoModal = new window.bootstrap.Modal(document.getElementById("photoLightboxModal"));

  let currentStaff = null;
  let activeJobTab = "in_progress";
  let wizardMode = "activate"; // "activate" | "forgot"
  let activationPhone = "";
  let activationToken = "";
  let cooldownTimer = null;
  let cooldownRemaining = 0;
  let expiryTimer = null;
  let expiryRemaining = 0;

  function showAuthAlert(msg, type = "danger") {
    authAlert.className = `alert alert-${type} mb-3`;
    authAlert.textContent = msg;
  }

  function clearAuthAlert() {
    authAlert.className = "alert d-none mb-3";
    authAlert.textContent = "";
  }

  function setAuthMode(mode) {
    clearAuthAlert();
    stopOtpExpiryTimer();
    const isLogin = mode === "login";
    const isForgot = mode === "forgot";
    wizardMode = isForgot ? "forgot" : "activate";

    tabLoginBtn.classList.toggle("active", isLogin || isForgot);
    tabActivateBtn.classList.toggle("active", mode === "activate");
    loginForm.classList.toggle("d-none", !isLogin);
    activateWizard.classList.toggle("d-none", isLogin);

    if (!isLogin) {
      document.getElementById("wizardStep1Title").textContent = isForgot
        ? "Forgot Password"
        : "Step 1: Verify your mobile number";
      document.getElementById("wizardStep1Desc").textContent = isForgot
        ? "Enter your registered phone number. We will check your account and send a 6-digit OTP via SMS (valid for 5 minutes)."
        : "Enter the phone number registered by MESO Admin. We will send a 6-digit OTP via SMS (valid for 5 minutes).";
      document.getElementById("wizardStep3Title").textContent = isForgot
        ? "Step 3: Create a new password"
        : "Step 3: Create your password";
      document.getElementById("wizardStep3Prefix").textContent = isForgot
        ? "Resetting password for"
        : "Activating account for";
      document.getElementById("setPasswordBtn").textContent = isForgot
        ? "Save New Password & Sign In"
        : "Set Password & Enter Dashboard";
      document.getElementById("wizardBackToLoginWrap").classList.toggle("d-none", !isForgot);
    }
  }

  function showActivateStep(stepNum) {
    step1Form.classList.toggle("d-none", stepNum !== 1);
    step2Form.classList.toggle("d-none", stepNum !== 2);
    step3Form.classList.toggle("d-none", stepNum !== 3);
  }

  function startResendCooldown(seconds) {
    if (cooldownTimer) clearInterval(cooldownTimer);
    cooldownRemaining = seconds;
    if (seconds <= 0) {
      resendOtpBtn.disabled = false;
      resendOtpBtn.textContent = "Resend OTP";
      return;
    }
    resendOtpBtn.disabled = true;
    resendOtpBtn.textContent = `Resend OTP (${cooldownRemaining}s)`;
    cooldownTimer = setInterval(() => {
      cooldownRemaining -= 1;
      if (cooldownRemaining <= 0) {
        clearInterval(cooldownTimer);
        cooldownTimer = null;
        resendOtpBtn.disabled = false;
        resendOtpBtn.textContent = "Resend OTP";
      } else {
        resendOtpBtn.textContent = `Resend OTP (${cooldownRemaining}s)`;
      }
    }, 1000);
  }

  function stopOtpExpiryTimer() {
    if (expiryTimer) {
      clearInterval(expiryTimer);
      expiryTimer = null;
    }
  }

  function startOtpExpiryTimer(seconds) {
    stopOtpExpiryTimer();
    expiryRemaining = Math.max(0, Number(seconds) || 300);
    const render = () => {
      if (expiryRemaining <= 0) {
        actOtpExpiryLabel.textContent = "OTP expired. Please resend a new code.";
        actOtpExpiryLabel.classList.add("text-danger");
        actOtpExpiryLabel.classList.remove("text-muted-cc");
        otpGroup.setLocked(true);
        verifyOtpBtn.disabled = true;
        startResendCooldown(0);
        showAuthAlert("OTP has expired (5-minute limit). Please resend a new verification code.", "danger");
        stopOtpExpiryTimer();
        return;
      }
      const mins = Math.floor(expiryRemaining / 60);
      const secs = String(expiryRemaining % 60).padStart(2, "0");
      actOtpExpiryLabel.textContent = `Expires in ${mins}:${secs}`;
      actOtpExpiryLabel.classList.remove("text-danger");
      actOtpExpiryLabel.classList.add("text-muted-cc");
    };
    render();
    expiryTimer = setInterval(() => {
      expiryRemaining -= 1;
      render();
    }, 1000);
  }

  tabLoginBtn.addEventListener("click", () => setAuthMode("login"));
  tabActivateBtn.addEventListener("click", () => {
    setAuthMode("activate");
    actPhoneInput.classList.remove("is-invalid");
    showActivateStep(1);
  });
  switchToActivateLink.addEventListener("click", () => {
    setAuthMode("activate");
    actPhoneInput.classList.remove("is-invalid");
    showActivateStep(1);
    actPhoneInput.focus();
  });
  document.getElementById("personnelForgotPasswordBtn").addEventListener("click", () => {
    setAuthMode("forgot");
    actPhoneInput.classList.remove("is-invalid");
    const prefill = document.getElementById("loginPhone").value.trim();
    if (prefill) actPhoneInput.value = prefill;
    showActivateStep(1);
    actPhoneInput.focus();
  });
  document.getElementById("wizardBackToLoginBtn").addEventListener("click", () => {
    setAuthMode("login");
    document.getElementById("loginPhone").focus();
  });

  // Live Password Strength Validation
  function evaluatePasswordState() {
    const pw = actNewPassword.value;
    const confirm = actConfirmPassword.value;
    const pwRules = [
      ["ruleLen", pw.length >= 8],
      ["ruleLetter", /[A-Za-z]/.test(pw)],
      ["ruleNumber", /[0-9]/.test(pw)],
      ["ruleSpecial", /[^A-Za-z0-9\s]/.test(pw)],
    ];
    const matchOk = pw.length > 0 && pw === confirm;
    let pwValid = true;
    pwRules.forEach(([id, ok]) => {
      const el = document.getElementById(id);
      el.classList.toggle("is-met", ok);
      el.querySelector("i").className = ok ? "bi bi-check-circle-fill" : "bi bi-circle";
      if (!ok) pwValid = false;
    });
    const matchEl = document.getElementById("ruleMatch");
    matchEl.classList.toggle("is-met", matchOk);
    matchEl.querySelector("i").className = matchOk ? "bi bi-check-circle-fill" : "bi bi-circle";
    return { allOk: pwValid && matchOk, pwValid, matchOk };
  }

  actNewPassword.addEventListener("input", evaluatePasswordState);
  actConfirmPassword.addEventListener("input", evaluatePasswordState);

  // Sign In
  loginForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAuthAlert();
    const btn = document.getElementById("loginSubmitBtn");
    btn.disabled = true;
    try {
      const data = await apiFetch("/api/personnel/login", {
        method: "POST",
        body: JSON.stringify({
          phone_number: document.getElementById("loginPhone").value.trim(),
          password: document.getElementById("loginPassword").value,
        }),
      });
      enterDashboard(data.personnel);
      showToast(`Signed in as ${formatName(data.personnel)}.`, "success");
    } catch (err) {
      showAuthAlert(err.message || "Sign-in failed.");
    } finally {
      btn.disabled = false;
    }
  });

  // Step 1: Request OTP (Shared by Account Activation & Forgot Password)
  async function requestOtp(phone) {
    clearAuthAlert();
    const cleanPhone = String(phone || "").trim();
    if (!cleanPhone) {
      actPhoneInput.classList.add("is-invalid");
      actPhoneInput.focus();
      return;
    }
    actPhoneInput.classList.remove("is-invalid");
    const endpoint =
      wizardMode === "forgot"
        ? "/api/personnel/forgot-password/request-otp"
        : "/api/personnel/activate/request-otp";

    const btn = document.getElementById("requestOtpBtn");
    btn.disabled = true;
    resendOtpBtn.disabled = true;
    try {
      const data = await apiFetch(endpoint, {
        method: "POST",
        body: JSON.stringify({ phone_number: cleanPhone }),
      });
      activationPhone = data.phone_number;
      document.getElementById("actOtpTargetPhone").textContent = activationPhone;
      verifyOtpBtn.disabled = false;
      showActivateStep(2);
      otpGroup.reset(false);
      startResendCooldown(data.cooldown_seconds || 60);
      startOtpExpiryTimer(data.expires_in_seconds || 300);
    } catch (err) {
      if (err.status === 429 && err.retryAfter) {
        startResendCooldown(parseInt(err.retryAfter, 10) || 60);
      } else {
        resendOtpBtn.disabled = false;
      }
      if (!step1Form.classList.contains("d-none")) {
        actPhoneInput.classList.add("is-invalid");
        actPhoneInput.focus();
      }
      showAuthAlert(err.message || "Could not send OTP.");
    } finally {
      btn.disabled = false;
    }
  }

  step1Form.addEventListener("submit", (e) => {
    e.preventDefault();
    requestOtp(actPhoneInput.value.trim());
  });

  resendOtpBtn.addEventListener("click", () => {
    if (activationPhone) requestOtp(activationPhone);
  });

  changePhoneBtn.addEventListener("click", () => {
    clearAuthAlert();
    stopOtpExpiryTimer();
    showActivateStep(1);
    actPhoneInput.focus();
  });

  // Step 2: Verify OTP (6 Separate Boxes, Max 3 Retries, 5-Min Expiry)
  step2Form.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAuthAlert();
    const code = otpGroup.getCode();
    if (code.length !== 6) {
      otpGroup.highlightMissing();
      return;
    }

    const endpoint =
      wizardMode === "forgot"
        ? "/api/personnel/forgot-password/verify-otp"
        : "/api/personnel/activate/verify-otp";

    verifyOtpBtn.disabled = true;
    try {
      const data = await apiFetch(endpoint, {
        method: "POST",
        body: JSON.stringify({
          phone_number: activationPhone,
          otp_code: code,
        }),
      });
      stopOtpExpiryTimer();
      activationToken = data.activation_token;
      document.getElementById("actStaffName").textContent = formatName(data.personnel);
      actNewPassword.value = "";
      actConfirmPassword.value = "";
      actNewPassword.classList.remove("is-invalid");
      actConfirmPassword.classList.remove("is-invalid");
      evaluatePasswordState();
      showActivateStep(3);
      actNewPassword.focus();
    } catch (err) {
      const msg = err.message || "OTP verification failed.";
      showAuthAlert(msg, "danger");
      const locked = /maximum otp retries|maximum otp verification|expired|resend/i.test(msg);
      if (locked) {
        otpGroup.setLocked(true, true);
        otpGroup.markInvalid(false);
        verifyOtpBtn.disabled = true;
        startResendCooldown(0);
        if (/expired/i.test(msg)) stopOtpExpiryTimer();
      } else {
        otpGroup.markInvalid(true);
        verifyOtpBtn.disabled = false;
      }
      return;
    }
    verifyOtpBtn.disabled = false;
  });

  // Step 3: Set Password & Auto-Login (Shared by Activation & Forgot Password)
  step3Form.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAuthAlert();
    const { allOk, pwValid, matchOk } = evaluatePasswordState();
    actNewPassword.classList.toggle("is-invalid", !pwValid);
    actConfirmPassword.classList.toggle("is-invalid", !matchOk);
    if (!allOk) {
      (!pwValid ? actNewPassword : actConfirmPassword).focus();
      return;
    }
    const endpoint =
      wizardMode === "forgot"
        ? "/api/personnel/forgot-password/reset"
        : "/api/personnel/activate/set-password";

    const btn = document.getElementById("setPasswordBtn");
    btn.disabled = true;
    try {
      const data = await apiFetch(endpoint, {
        method: "POST",
        body: JSON.stringify({
          activation_token: activationToken,
          password: actNewPassword.value,
          confirm_password: actConfirmPassword.value,
        }),
      });
      activationToken = "";
      enterDashboard(data.personnel);
      showToast(
        data.message || (wizardMode === "forgot" ? "Password updated! Signed in." : "Account activated! Welcome to CampusCare V2."),
        "success"
      );
    } catch (err) {
      showAuthAlert(err.message || "Unable to save password.");
    } finally {
      btn.disabled = false;
    }
  });

  const TAB_HEADINGS = {
    in_progress: "My Active Jobs",
    on_hold: "Jobs On Hold",
    completed: "Completed Jobs",
  };

  function setActiveJobTab(statusKey, reload = true) {
    activeJobTab = TAB_HEADINGS[statusKey] ? statusKey : "in_progress";
    try {
      sessionStorage.setItem("cc_personnel_tab", activeJobTab);
    } catch {}
    jobTabs.forEach((b) => {
      const isAct = b.dataset.status === activeJobTab;
      b.classList.toggle("active", isAct);
      b.setAttribute("aria-selected", isAct ? "true" : "false");
    });
    jobsSectionHeading.textContent = TAB_HEADINGS[activeJobTab];
    if (reload) loadJobs();
  }

  // Authenticated Dashboard Rendering
  function enterDashboard(personnel) {
    currentStaff = personnel;
    bootLoader.classList.add("d-none");
    authView.classList.add("d-none");
    dashboardView.classList.remove("d-none");
    logoutBtn.classList.remove("d-none");

    document.getElementById("staffFullName").textContent = formatName(personnel);
    document.getElementById("staffPhone").textContent = personnel.phone_number;
    const specs = Array.isArray(personnel.specializations) && personnel.specializations.length
      ? personnel.specializations
      : ["General Maintenance"];
    document.getElementById("staffSpecializations").innerHTML = specs
      .map((s) => `<span class="personnel-skill-pill">${escapeHtml(s)}</span>`)
      .join("");

    let savedTab = "in_progress";
    try {
      savedTab = sessionStorage.getItem("cc_personnel_tab") || "in_progress";
    } catch {}
    setActiveJobTab(savedTab, true);
  }

  function enterAuth() {
    currentStaff = null;
    bootLoader.classList.add("d-none");
    dashboardView.classList.add("d-none");
    logoutBtn.classList.add("d-none");
    authView.classList.remove("d-none");
  }

  async function loadJobs() {
    jobsListContainer.innerHTML = `
      <div class="cc-panel p-4 text-center text-muted-cc">
        <div class="spinner-border spinner-border-sm me-2" style="color: var(--evsu-maroon);" role="status"></div>
        Loading your jobs...
      </div>`;
    try {
      const data = await apiFetch(`/api/personnel/jobs?status=${encodeURIComponent(activeJobTab)}`);
      document.getElementById("countInProgress").textContent = data.counts.in_progress || 0;
      document.getElementById("countOnHold").textContent = data.counts.on_hold || 0;
      document.getElementById("countCompleted").textContent = data.counts.completed || 0;

      if (!data.jobs.length) {
        const emptyInfo =
          activeJobTab === "in_progress"
            ? {
                icon: "bi-check-circle",
                title: "No active jobs right now",
                sub: "You are all caught up. Tap Refresh List anytime to check for new work.",
              }
            : activeJobTab === "on_hold"
            ? {
                icon: "bi-pause-circle",
                title: "No jobs on hold",
                sub: "None of your assigned jobs are paused right now.",
              }
            : {
                icon: "bi-clipboard-check",
                title: "No completed jobs yet",
                sub: "Jobs you mark as done will appear here.",
              };
        jobsListContainer.innerHTML = `
          <div class="cc-panel p-4 p-md-5 text-center">
            <i class="bi ${emptyInfo.icon} fs-1" style="color: var(--evsu-maroon); opacity: 0.75;"></i>
            <div class="mt-2 fw-bold fs-5">${escapeHtml(emptyInfo.title)}</div>
            <p class="text-muted-cc mb-0 mt-1">${escapeHtml(emptyInfo.sub)}</p>
          </div>
        `;
        return;
      }

      jobsListContainer.innerHTML = data.jobs.map(renderJobCard).join("");
      bindJobCardActions(data.jobs);
    } catch (err) {
      if (err.status === 401) {
        enterAuth();
        return;
      }
      jobsListContainer.innerHTML = `<div class="alert alert-danger">${escapeHtml(err.message)}</div>`;
    }
  }

  function renderJobCard(job) {
    const dateRange =
      job.date_start === job.date_finish
        ? formatDate(job.date_start)
        : `${formatDate(job.date_start)} – ${formatDate(job.date_finish)}`;
    const timeRange =
      job.time_start && job.time_finish
        ? ` · ${formatTime(job.time_start)} – ${formatTime(job.time_finish)}`
        : "";
    const schedule = `${dateRange}${timeRange}`;
    const coworkers = (job.assigned_personnel || []).map((p) => formatName(p)).join(", ");

    const actionFooter =
      job.status === "in_progress"
        ? `
          <div class="pt-3 mt-3 border-top">
            <button type="button" class="btn btn-primary w-100 personnel-done-btn btn-complete-job" data-id="${escapeHtml(job.id)}">
              <i class="bi bi-check-circle me-2"></i>Mark Job as Done
            </button>
          </div>
        `
        : job.status === "completed"
        ? `
          <div class="personnel-note-box is-done mt-3">
            <div class="fw-bold mb-1">
              <i class="bi bi-check-circle-fill me-1"></i>Finished on ${escapeHtml(formatDateTime(job.completed_at))}
            </div>
            <div>${escapeHtml(job.completion_remarks || "Marked as done.")}</div>
          </div>
        `
        : `
          <div class="personnel-note-box is-hold mt-3">
            <div class="fw-bold mb-1">
              <i class="bi bi-pause-circle-fill me-1"></i>Job Paused by MESO Office
            </div>
            <div>${escapeHtml(job.admin_notes || "Please wait for an update from the MESO Office before continuing.")}</div>
          </div>
        `;

    const currentMat = job.materials_availability || "Not Applicable";
    const canEditMaterials =
      (job.status === "in_progress" || job.status === "on_hold") &&
      (currentMat === "Available" || currentMat === "Not Available");
    const materialsBlock = canEditMaterials
      ? `
          <div class="personnel-mat-toggle" role="group" aria-label="Materials availability">
            <button
              type="button"
              class="personnel-mat-btn is-available btn-set-materials ${currentMat === "Available" ? "active" : ""}"
              data-id="${escapeHtml(job.id)}"
              data-value="Available"
              aria-pressed="${currentMat === "Available" ? "true" : "false"}"
            >
              <i class="bi ${currentMat === "Available" ? "bi-check-circle-fill" : "bi-circle"}"></i>Available
            </button>
            <button
              type="button"
              class="personnel-mat-btn is-unavailable btn-set-materials ${currentMat === "Not Available" ? "active" : ""}"
              data-id="${escapeHtml(job.id)}"
              data-value="Not Available"
              aria-pressed="${currentMat === "Not Available" ? "true" : "false"}"
            >
              <i class="bi ${currentMat === "Not Available" ? "bi-x-circle-fill" : "bi-circle"}"></i>Not Available
            </button>
          </div>
        `
      : `<div class="fw-semibold">${escapeHtml(currentMat)}</div>`;

    return `
      <article class="personnel-job-card ${job.status === "in_progress" ? "is-active-job" : ""} p-3 p-md-4">
        <div class="d-flex justify-content-between align-items-start gap-2 mb-3">
          <div class="min-w-0">
            <div class="d-flex flex-wrap align-items-center gap-2 mb-1">
              <span class="fw-bold tabular-nums" style="color: var(--evsu-maroon); font-size: 0.9rem;">${escapeHtml(job.tracking_code)}</span>
              <span class="text-muted-cc">&middot;</span>
              <span class="fw-semibold" style="font-size: 0.9rem;">${escapeHtml(formatRequestType(job))}</span>
            </div>
            <h3 class="fs-5 fw-bold mb-0">${escapeHtml(job.location)}</h3>
          </div>
          <div class="flex-shrink-0">${statusBadge(job.status)}</div>
        </div>

        <div class="personnel-job-workbox mb-3">
          <div class="text-muted-cc fw-semibold mb-1" style="font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.03em;">
            Work to Do
          </div>
          <div>${escapeHtml(job.description_of_work)}</div>
        </div>

        <div class="row g-3 align-items-start">
          <div class="col-md-7">
            <div class="d-flex flex-column gap-2">
              <div class="personnel-detail-item">
                <span class="personnel-detail-icon" aria-hidden="true"><i class="bi bi-building"></i></span>
                <div>
                  <div class="text-muted-cc" style="font-size: 0.78rem;">Office / Department</div>
                  <div class="fw-semibold">${escapeHtml(job.requesting_office)}</div>
                </div>
              </div>
              <div class="personnel-detail-item">
                <span class="personnel-detail-icon" aria-hidden="true"><i class="bi bi-person"></i></span>
                <div>
                  <div class="text-muted-cc" style="font-size: 0.78rem;">Requested By</div>
                  <div class="fw-semibold">${escapeHtml(job.requested_by)}</div>
                </div>
              </div>
              <div class="personnel-detail-item">
                <span class="personnel-detail-icon" aria-hidden="true"><i class="bi bi-calendar-event"></i></span>
                <div>
                  <div class="text-muted-cc" style="font-size: 0.78rem;">Schedule</div>
                  <div class="fw-semibold tabular-nums">${escapeHtml(schedule)}</div>
                </div>
              </div>
              <div class="personnel-detail-item">
                <span class="personnel-detail-icon" aria-hidden="true"><i class="bi bi-box-seam"></i></span>
                <div class="flex-grow-1">
                  <div class="text-muted-cc" style="font-size: 0.78rem;">Materials</div>
                  ${materialsBlock}
                </div>
              </div>
              <div class="personnel-detail-item">
                <span class="personnel-detail-icon" aria-hidden="true"><i class="bi bi-people"></i></span>
                <div>
                  <div class="text-muted-cc" style="font-size: 0.78rem;">Assigned Staff</div>
                  <div class="fw-semibold">${escapeHtml(coworkers || formatName(currentStaff))}</div>
                </div>
              </div>
            </div>
          </div>

          <div class="col-md-5">
            <button type="button" class="personnel-photo-btn btn-view-photo" data-src="${escapeHtml(job.photo_url)}" data-title="${escapeHtml(job.tracking_code)} — ${escapeHtml(job.location)}">
              <img src="${escapeHtml(job.photo_url)}" alt="Photo of ${escapeHtml(job.location)}" />
              <span class="personnel-photo-caption">
                <i class="bi bi-zoom-in"></i>Tap photo to view larger
              </span>
            </button>
          </div>
        </div>

        ${actionFooter}
      </article>
    `;
  }

  function bindJobCardActions(jobs) {
    const jobMap = Object.fromEntries(jobs.map((j) => [j.id, j]));
    jobsListContainer.querySelectorAll(".btn-complete-job").forEach((btn) => {
      btn.addEventListener("click", () => {
        const job = jobMap[btn.dataset.id];
        if (!job) return;
        document.getElementById("completeJobId").value = job.id;
        document.getElementById("completeJobSummary").textContent = `${job.tracking_code} — ${job.location} (${job.requesting_office})`;
        document.getElementById("completionRemarksInput").value = "";
        document.getElementById("completeJobError").classList.add("d-none");
        completeModal.show();
      });
    });

    jobsListContainer.querySelectorAll(".btn-set-materials").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const jobId = btn.dataset.id;
        const nextVal = btn.dataset.value;
        const job = jobMap[jobId];
        if (!job || job.materials_availability === nextVal) return;

        const groupBtns = btn.closest(".personnel-mat-toggle").querySelectorAll("button");
        groupBtns.forEach((b) => (b.disabled = true));
        try {
          const data = await apiFetch(`/api/personnel/jobs/${encodeURIComponent(jobId)}/materials`, {
            method: "PATCH",
            body: JSON.stringify({ materials_availability: nextVal }),
          });
          showToast(data.message || `Materials set to ${nextVal}.`, nextVal === "Not Available" ? "warning" : "success");
          loadJobs();
        } catch (err) {
          showToast(err.message || "Could not update materials availability.", "danger");
          groupBtns.forEach((b) => (b.disabled = false));
        }
      });
    });

    jobsListContainer.querySelectorAll(".btn-view-photo").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.getElementById("photoLightboxImg").src = btn.dataset.src;
        document.getElementById("photoLightboxTitle").textContent = btn.dataset.title;
        photoModal.show();
      });
    });
  }

  // Mark Completed Submit (completion remarks are optional)
  document.getElementById("completeJobForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("completeJobError");
    const remarksInput = document.getElementById("completionRemarksInput");
    errEl.classList.add("d-none");
    remarksInput.classList.remove("is-invalid");
    const jobId = document.getElementById("completeJobId").value;
    const remarks = remarksInput.value.trim();
    const btn = document.getElementById("confirmCompleteBtn");
    btn.disabled = true;
    try {
      const data = await apiFetch(`/api/personnel/jobs/${encodeURIComponent(jobId)}/complete`, {
        method: "POST",
        body: JSON.stringify({ completion_remarks: remarks || null }),
      });
      completeModal.hide();
      showToast(data.message || "Job marked as done!", "success");
      loadJobs();
    } catch (err) {
      errEl.textContent = err.message || "Could not mark job as done.";
      errEl.classList.remove("d-none");
    } finally {
      btn.disabled = false;
    }
  });

  // Tab switching & Logout
  jobTabs.forEach((btn) => {
    btn.addEventListener("click", () => setActiveJobTab(btn.dataset.status, true));
  });

  document.getElementById("refreshJobsBtn").addEventListener("click", loadJobs);

  logoutBtn.addEventListener("click", async () => {
    await apiFetch("/api/personnel/logout", { method: "POST" }).catch(() => {});
    try {
      sessionStorage.removeItem("cc_personnel_tab");
    } catch {}
    enterAuth();
    showToast("You have been signed out.", "info");
  });

  // Check existing session on load
  (async function checkSession() {
    try {
      const data = await apiFetch("/api/personnel/me");
      enterDashboard(data.personnel);
    } catch {
      enterAuth();
    }
  })();
})();
