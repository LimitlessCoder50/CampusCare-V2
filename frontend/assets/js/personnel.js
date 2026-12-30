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
    formatSpecializations,
    sanitizePhLocalPhone,
    formatPhFullPhone,
    isValidPhLocalPhone,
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

  const bootLoader = document.getElementById("personnelBootLoader");
  const authView = document.getElementById("personnelAuthView");
  const authHeading = document.getElementById("personnelAuthHeading");
  const dashboardShell = document.getElementById("personnelDashboardShell");
  const dashboardView = document.getElementById("personnelDashboardView");
  const logoutBtn = document.getElementById("personnelLogoutBtn");
  const jobsSectionHeading = document.getElementById("jobsSectionHeading");

  const loginForm = document.getElementById("personnelLoginForm");
  const loginPhoneInput = document.getElementById("loginPhone");
  const loginPhoneError = document.getElementById("loginPhoneError");
  const loginPasswordInput = document.getElementById("loginPassword");
  const loginPasswordError = document.getElementById("loginPasswordError");
  const activateWizard = document.getElementById("activateWizard");

  // Activation steps
  const step1Form = document.getElementById("activateStep1Form");
  const step2Form = document.getElementById("activateStep2Form");
  const step3Form = document.getElementById("activateStep3Form");
  const actPhoneInput = document.getElementById("actPhone");
  const actPhoneError = document.getElementById("actPhoneError");
  const otpGroup = createOtpInputGroup("#personnelOtpBoxes", "#personnelOtpError");
  const verifyOtpBtn = document.getElementById("verifyOtpBtn");
  const actOtpExpiryLabel = document.getElementById("actOtpExpiryLabel");
  const resendOtpBtn = document.getElementById("resendOtpBtn");
  const changePhoneBtn = document.getElementById("changePhoneBtn");
  const actNewPassword = document.getElementById("actNewPassword");
  const actNewPasswordError = document.getElementById("actNewPasswordError");
  const actConfirmPassword = document.getElementById("actConfirmPassword");
  const actConfirmPasswordError = document.getElementById("actConfirmPasswordError");

  bindFieldErrorClear([
    [loginPhoneInput, loginPhoneError],
    [loginPasswordInput, loginPasswordError],
    [actPhoneInput, actPhoneError],
    [actNewPassword, actNewPasswordError],
    [actConfirmPassword, actConfirmPasswordError],
  ]);

  function clearAllAuthFieldErrors() {
    clearFieldError(loginPhoneInput, loginPhoneError);
    clearFieldError(loginPasswordInput, loginPasswordError);
    clearFieldError(actPhoneInput, actPhoneError);
    otpGroup.clearError();
    clearFieldError(actNewPassword, actNewPasswordError);
    clearFieldError(actConfirmPassword, actConfirmPasswordError);
  }

  // Dashboard
  const jobsListContainer = document.getElementById("jobsListContainer");
  const jobTabs = document.querySelectorAll("#jobStatusTabs button[data-status]");
  const completeModalEl = document.getElementById("completeJobModal");
  const completeModal = new window.bootstrap.Modal(completeModalEl);
  const completePhotoInput = document.getElementById("completePhotoInput");
  const completePhotoDropzone = document.getElementById("completePhotoDropzone");
  const completePhotoEmpty = document.getElementById("completePhotoEmpty");
  const completePhotoPreviewWrap = document.getElementById("completePhotoPreviewWrap");
  const completePhotoPreviewImg = document.getElementById("completePhotoPreviewImg");
  const completePhotoMeta = document.getElementById("completePhotoMeta");
  const completePhotoError = document.getElementById("completePhotoError");
  const replaceCompletePhotoBtn = document.getElementById("replaceCompletePhotoBtn");
  const photoModal = new window.bootstrap.Modal(document.getElementById("photoLightboxModal"));

  let currentStaff = null;
  let activeJobTab = "in_progress";
  let wizardMode = "activate"; // "activate" | "forgot"
  let activationPhone = "";
  let activationToken = "";
  let expiryTimer = null;
  let expiryRemaining = 0;
  let completeProofFile = null;
  let completeProofPreviewUrl = null;

  const personnelInactivityGuard = createInactivityGuard({
    timeoutMinutes: 90,
    onRefresh: () =>
      apiFetch("/api/personnel/me").catch((err) => {
        if (err && err.status === 401) {
          enterAuth();
          showToast("Session expired due to inactivity. Please sign in again.", "warning");
        }
      }),
    onTimeout: async () => {
      await apiFetch("/api/personnel/logout", { method: "POST" }).catch(() => {});
      enterAuth();
      showToast("Session expired due to 90 minutes of inactivity. Please sign in again.", "warning");
    },
  });

  function setAuthMode(mode) {
    clearAllAuthFieldErrors();
    stopOtpExpiryTimer();
    const isLogin = mode === "login";
    const isForgot = mode === "forgot";
    wizardMode = isForgot ? "forgot" : "activate";

    loginForm.classList.toggle("d-none", !isLogin);
    activateWizard.classList.toggle("d-none", isLogin);

    if (isLogin) {
      authHeading.textContent = "Welcome Back";
    } else {
      authHeading.textContent = isForgot ? "Forgot Password" : "Activate Account";
      document.getElementById("wizardStep3Prefix").textContent = isForgot
        ? "Reset password:"
        : "Account:";
      document.getElementById("setPasswordBtn").textContent = isForgot
        ? "Save New Password & Sign In"
        : "Set Password & Sign In";
    }
  }

  function showActivateStep(stepNum) {
    step1Form.classList.toggle("d-none", stepNum !== 1);
    step2Form.classList.toggle("d-none", stepNum !== 2);
    step3Form.classList.toggle("d-none", stepNum !== 3);
    if (stepNum === 1) {
      authHeading.textContent = wizardMode === "forgot" ? "Forgot Password" : "Activate Account";
    } else if (stepNum === 2) {
      authHeading.textContent = "Verify Code";
    } else if (stepNum === 3) {
      authHeading.textContent = wizardMode === "forgot" ? "Set New Password" : "Create Password";
    }
  }

  const resendCooldownCtrl = createCooldownTimer(resendOtpBtn, "Resend OTP");
  const startResendCooldown = (seconds) => resendCooldownCtrl.start(seconds);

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
        actOtpExpiryLabel.textContent = "Expired";
        actOtpExpiryLabel.classList.add("text-danger");
        actOtpExpiryLabel.classList.remove("text-muted-cc");
        otpGroup.setLocked(true, true);
        otpGroup.markInvalid(false);
        otpGroup.showError("OTP expired. Please resend a new code.");
        verifyOtpBtn.disabled = true;
        startResendCooldown(0);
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

  document.getElementById("openActivateBtn").addEventListener("click", () => {
    setAuthMode("activate");
    actPhoneInput.classList.remove("is-invalid");
    const prefill = sanitizePhLocalPhone(loginPhoneInput.value);
    if (prefill) actPhoneInput.value = prefill;
    showActivateStep(1);
    actPhoneInput.focus();
  });
  document.getElementById("personnelForgotPasswordBtn").addEventListener("click", () => {
    setAuthMode("forgot");
    actPhoneInput.classList.remove("is-invalid");
    const prefill = sanitizePhLocalPhone(loginPhoneInput.value);
    if (prefill) actPhoneInput.value = prefill;
    showActivateStep(1);
    actPhoneInput.focus();
  });
  document.getElementById("wizardBackToLoginBtn").addEventListener("click", () => {
    setAuthMode("login");
    document.getElementById("loginPhone").focus();
  });

  // Live Password Strength Validation (reuses shared api.js helper)
  const evaluatePasswordState = () => evaluatePasswordChecklist(actNewPassword, actConfirmPassword, "rule");

  actNewPassword.addEventListener("input", evaluatePasswordState);
  actConfirmPassword.addEventListener("input", evaluatePasswordState);

  // Sign In
  loginForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearFieldError(loginPhoneInput, loginPhoneError);
    clearFieldError(loginPasswordInput, loginPasswordError);

    const phoneLocal = sanitizePhLocalPhone(loginPhoneInput.value);
    loginPhoneInput.value = phoneLocal;
    const passVal = loginPasswordInput.value;
    let clientBad = false;
    if (!phoneLocal) {
      setFieldError(loginPhoneInput, loginPhoneError, "Invalid phone number");
      clientBad = true;
    }
    if (!passVal) {
      setFieldError(loginPasswordInput, loginPasswordError, "Invalid password");
      clientBad = true;
    }
    if (clientBad) {
      (!phoneLocal ? loginPhoneInput : loginPasswordInput).focus();
      return;
    }

    const btn = document.getElementById("loginSubmitBtn");
    btn.disabled = true;
    try {
      const data = await apiFetch("/api/personnel/login", {
        method: "POST",
        body: JSON.stringify({
          phone_number: formatPhFullPhone(phoneLocal),
          password: passVal,
        }),
      });
      enterDashboard(data.personnel, data.session_timeout_minutes);
      showToast(`Signed in as ${formatName(data.personnel)}.`, "success");
    } catch (err) {
      const detail = err.data && err.data.detail;
      const fields = detail && Array.isArray(detail.fields) ? detail.fields : ["phone", "password"];
      if (fields.includes("phone")) {
        setFieldError(
          loginPhoneInput,
          loginPhoneError,
          err.status === 403 ? err.message : "Invalid phone number"
        );
      }
      if (fields.includes("password")) {
        setFieldError(loginPasswordInput, loginPasswordError, "Invalid password");
      }
      (fields.includes("phone") ? loginPhoneInput : loginPasswordInput).focus();
    } finally {
      btn.disabled = false;
    }
  });

  // Step 1: Request OTP (Shared by Account Activation & Forgot Password)
  async function requestOtp(phone) {
    clearFieldError(actPhoneInput, actPhoneError);
    otpGroup.clearError();
    const localDigits = sanitizePhLocalPhone(phone);
    if (!isValidPhLocalPhone(localDigits)) {
      if (!step1Form.classList.contains("d-none")) {
        actPhoneInput.value = localDigits;
        setFieldError(actPhoneInput, actPhoneError, "Enter 10 digits starting with 9");
        actPhoneInput.focus();
      }
      return;
    }
    if (!step1Form.classList.contains("d-none")) actPhoneInput.value = localDigits;
    const fullPhone = formatPhFullPhone(localDigits);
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
        body: JSON.stringify({ phone_number: fullPhone }),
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
        setFieldError(actPhoneInput, actPhoneError, err.message || "Invalid phone number");
        actPhoneInput.focus();
      } else {
        otpGroup.showError(err.message || "Could not resend OTP.");
      }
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
    otpGroup.clearError();
    stopOtpExpiryTimer();
    showActivateStep(1);
    actPhoneInput.focus();
  });

  // Step 2: Verify OTP (6 Separate Boxes, Max 3 Retries, 5-Min Expiry)
  step2Form.addEventListener("submit", async (e) => {
    e.preventDefault();
    otpGroup.clearError();
    const code = otpGroup.getCode();
    if (code.length !== 6) {
      otpGroup.highlightMissing();
      otpGroup.showError("Enter all 6 digits");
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
      clearFieldError(actNewPassword, actNewPasswordError);
      clearFieldError(actConfirmPassword, actConfirmPasswordError);
      evaluatePasswordState();
      showActivateStep(3);
      actNewPassword.focus();
    } catch (err) {
      const msg = err.message || "Invalid OTP code";
      const locked = /maximum otp retries|maximum otp verification|expired|resend/i.test(msg);
      if (locked) {
        otpGroup.setLocked(true, true);
        otpGroup.markInvalid(false);
        otpGroup.showError(msg);
        verifyOtpBtn.disabled = true;
        startResendCooldown(0);
        if (/expired/i.test(msg)) stopOtpExpiryTimer();
      } else {
        otpGroup.markInvalid(true);
        otpGroup.showError("Invalid OTP code");
        verifyOtpBtn.disabled = false;
      }
      return;
    }
    verifyOtpBtn.disabled = false;
  });

  // Step 3: Set Password & Auto-Login (Shared by Activation & Forgot Password)
  step3Form.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearFieldError(actNewPassword, actNewPasswordError);
    clearFieldError(actConfirmPassword, actConfirmPasswordError);

    const { allOk, firstInvalid } = validatePasswordFields(
      actNewPassword,
      actNewPasswordError,
      actConfirmPassword,
      actConfirmPasswordError,
      "rule"
    );
    if (!allOk) {
      if (firstInvalid) firstInvalid.focus();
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
      enterDashboard(data.personnel, data.session_timeout_minutes);
      showToast(
        data.message || (wizardMode === "forgot" ? "Password updated! Signed in." : "Account activated! Welcome to CampusCare V2."),
        "success"
      );
    } catch (err) {
      const msg = err.message || "Unable to save password.";
      if (/match/i.test(msg)) {
        setFieldError(actConfirmPassword, actConfirmPasswordError, "Passwords do not match");
        actConfirmPassword.focus();
      } else {
        setFieldError(actNewPassword, actNewPasswordError, msg);
        actNewPassword.focus();
      }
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
  function enterDashboard(personnel, timeoutMinutes = 90) {
    currentStaff = personnel;
    bootLoader.classList.add("d-none");
    authView.classList.add("d-none");
    dashboardShell.classList.remove("d-none");
    dashboardView.classList.remove("d-none");
    logoutBtn.classList.remove("d-none");
    personnelInactivityGuard.start(timeoutMinutes);

    document.getElementById("staffFullName").textContent = formatName(personnel);
    document.getElementById("staffPhone").textContent = personnel.phone_number;
    const filteredSpecs = formatSpecializations(personnel.specializations);
    const specs = filteredSpecs.length ? filteredSpecs : ["General Maintenance"];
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
    personnelInactivityGuard.stop();
    currentStaff = null;
    activationPhone = "";
    activationToken = "";
    step1Form.reset();
    step2Form.reset();
    step3Form.reset();
    otpGroup.reset();
    loginPasswordInput.value = "";
    showActivateStep(1);
    setAuthMode("login");
    bootLoader.classList.add("d-none");
    dashboardShell.classList.add("d-none");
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
            ? { icon: "bi-check-circle", title: "No active jobs" }
            : activeJobTab === "on_hold"
            ? { icon: "bi-pause-circle", title: "No jobs on hold" }
            : { icon: "bi-clipboard-check", title: "No completed jobs" };
        jobsListContainer.innerHTML = `
          <div class="cc-panel p-4 p-md-5 text-center">
            <i class="bi ${emptyInfo.icon} fs-1" style="color: var(--evsu-maroon); opacity: 0.75;"></i>
            <div class="mt-2 fw-bold fs-5">${escapeHtml(emptyInfo.title)}</div>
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
            ${
              job.completion_photo_url
                ? `<div class="mt-2">
                     <button type="button" class="btn btn-sm btn-outline-success btn-view-photo"
                       data-src="${escapeHtml(job.completion_photo_url)}"
                       data-title="${escapeHtml(job.tracking_code)} — Completion Proof">
                       <i class="bi bi-image me-1"></i>View Completion Proof Photo
                     </button>
                   </div>`
                : ""
            }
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

  function resetCompleteProofPhoto() {
    completeProofFile = null;
    if (completeProofPreviewUrl) {
      URL.revokeObjectURL(completeProofPreviewUrl);
      completeProofPreviewUrl = null;
    }
    completePhotoInput.value = "";
    completePhotoPreviewImg.src = "";
    completePhotoMeta.textContent = "";
    completePhotoEmpty.classList.remove("d-none");
    completePhotoPreviewWrap.classList.add("d-none");
    completePhotoDropzone.classList.remove("cc-field-invalid");
    completePhotoError.classList.add("d-none");
    completePhotoError.textContent = "";
  }

  function handleCompleteProofFile(file) {
    if (!file) return;
    if (!file.type || !file.type.startsWith("image/")) {
      completePhotoError.textContent = "Please choose a valid image file (JPEG, PNG, WEBP, GIF, or HEIC).";
      completePhotoError.classList.remove("d-none");
      completePhotoDropzone.classList.add("cc-field-invalid");
      return;
    }
    if (file.size > 10 * 1024 * 1024) {
      completePhotoError.textContent = "Photo is larger than 10 MB. Please choose a smaller image.";
      completePhotoError.classList.remove("d-none");
      completePhotoDropzone.classList.add("cc-field-invalid");
      return;
    }
    completeProofFile = file;
    if (completeProofPreviewUrl) URL.revokeObjectURL(completeProofPreviewUrl);
    completeProofPreviewUrl = URL.createObjectURL(file);
    completePhotoPreviewImg.src = completeProofPreviewUrl;
    const sizeText = file.size >= 1048576 ? `${(file.size / 1048576).toFixed(2)} MB` : `${Math.round(file.size / 1024)} KB`;
    completePhotoMeta.textContent = `${file.name} (${sizeText})`;
    completePhotoEmpty.classList.add("d-none");
    completePhotoPreviewWrap.classList.remove("d-none");
    completePhotoDropzone.classList.remove("cc-field-invalid");
    completePhotoError.classList.add("d-none");
    completePhotoError.textContent = "";
  }

  completePhotoDropzone.addEventListener("click", (e) => {
    if (e.target.closest("#replaceCompletePhotoBtn")) return;
    completePhotoInput.click();
  });
  completePhotoDropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      completePhotoInput.click();
    }
  });
  replaceCompletePhotoBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    completePhotoInput.click();
  });
  completePhotoInput.addEventListener("change", () => {
    if (completePhotoInput.files && completePhotoInput.files[0]) {
      handleCompleteProofFile(completePhotoInput.files[0]);
    }
  });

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
        resetCompleteProofPhoto();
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

  // Mark Completed Submit (proof photo required; completion remarks optional)
  document.getElementById("completeJobForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("completeJobError");
    const remarksInput = document.getElementById("completionRemarksInput");
    errEl.classList.add("d-none");
    remarksInput.classList.remove("is-invalid");

    if (!completeProofFile) {
      completePhotoDropzone.classList.add("cc-field-invalid");
      completePhotoError.textContent = "Attach a completion proof photo before marking as done.";
      completePhotoError.classList.remove("d-none");
      completePhotoDropzone.focus();
      return;
    }

    const jobId = document.getElementById("completeJobId").value;
    const remarks = remarksInput.value.trim();
    const btn = document.getElementById("confirmCompleteBtn");
    const origHtml = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-2" role="status"></span>Saving...';
    try {
      const compressed = await compressImageFile(completeProofFile);
      const formData = new FormData();
      formData.append("photo", compressed, compressed.name || "completion-proof.jpg");
      if (remarks) formData.append("completion_remarks", remarks);

      const data = await apiFetch(`/api/personnel/jobs/${encodeURIComponent(jobId)}/complete`, {
        method: "POST",
        body: formData,
      });
      completeModal.hide();
      resetCompleteProofPhoto();
      showToast(data.message || "Job marked as done!", "success");
      loadJobs();
    } catch (err) {
      errEl.textContent = err.message || "Could not mark job as done.";
      errEl.classList.remove("d-none");
    } finally {
      btn.disabled = false;
      btn.innerHTML = origHtml;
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
      enterDashboard(data.personnel, data.session_timeout_minutes);
    } catch {
      enterAuth();
    }
  })();
})();
