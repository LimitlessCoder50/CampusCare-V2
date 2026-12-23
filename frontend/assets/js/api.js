/* Shared utilities for CampusCare V2 */

window.CampusCare = (function () {
  function escapeHtml(value) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  async function apiFetch(url, options = {}) {
    const config = {
      credentials: "same-origin",
      ...options,
      headers: {
        ...(options.headers || {}),
      },
    };
    if (config.body && !(config.body instanceof FormData) && !config.headers["Content-Type"]) {
      config.headers["Content-Type"] = "application/json";
    }

    const res = await fetch(url, config);
    const contentType = res.headers.get("content-type") || "";
    let data = null;
    if (contentType.includes("application/json")) {
      data = await res.json();
    } else {
      data = await res.text();
    }

    if (!res.ok) {
      let message = `Request failed (${res.status})`;
      if (data && typeof data === "object") {
        if (typeof data.detail === "string") {
          message = data.detail;
        } else if (data.detail && typeof data.detail === "object" && typeof data.detail.message === "string") {
          message = data.detail.message;
        } else if (Array.isArray(data.detail) && data.detail.length > 0) {
          message = data.detail
            .map((err) => {
              const msg = err.msg || "Invalid value";
              return msg.replace(/^Value error,\s*/i, "");
            })
            .join(" ");
        } else if (data.message) {
          message = data.message;
        }
      }
      const error = new Error(message);
      error.status = res.status;
      error.data = data;
      error.retryAfter = res.headers.get("Retry-After");
      throw error;
    }
    return data;
  }

  const STATUS_META = {
    pending: { label: "Pending", cls: "status-pending", icon: "bi-hourglass-split" },
    in_progress: { label: "In Progress", cls: "status-in_progress", icon: "bi-tools" },
    on_hold: { label: "On Hold", cls: "status-on_hold", icon: "bi-pause-circle" },
    completed: { label: "Completed", cls: "status-completed", icon: "bi-check-circle" },
    rejected: { label: "Rejected", cls: "status-rejected", icon: "bi-x-circle" },
    active: { label: "Active", cls: "status-active", icon: "bi-check-circle" },
    pending_activation: { label: "Pending Activation", cls: "status-pending_activation", icon: "bi-key" },
    inactive: { label: "Inactive", cls: "status-inactive", icon: "bi-dash-circle" },
    sent: { label: "Sent", cls: "status-sent", icon: "bi-check2" },
    simulated: { label: "Simulated", cls: "status-simulated", icon: "bi-terminal" },
    failed: { label: "Failed", cls: "status-failed", icon: "bi-exclamation-triangle" },
  };

  function statusLabel(status) {
    return (STATUS_META[status] && STATUS_META[status].label) || status || "Unknown";
  }

  function statusBadge(status) {
    const meta = STATUS_META[status] || { label: status || "Unknown", cls: "status-inactive", icon: "bi-circle" };
    return `<span class="status-pill ${meta.cls}"><i class="bi ${meta.icon}" aria-hidden="true"></i>${escapeHtml(meta.label)}</span>`;
  }

  function formatDate(dateStr) {
    if (!dateStr) return "Not specified";
    const parts = String(dateStr).slice(0, 10).split("-");
    if (parts.length !== 3) return dateStr;
    const d = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
    if (Number.isNaN(d.getTime())) return dateStr;
    return d.toLocaleDateString("en-PH", { year: "numeric", month: "short", day: "numeric" });
  }

  function formatDateTime(isoStr) {
    if (!isoStr) return "Not recorded";
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return isoStr;
    return d.toLocaleString("en-PH", {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
  }

  function formatTime(hhmm) {
    if (!hhmm) return "";
    const parts = String(hhmm).split(":");
    if (parts.length < 2) return hhmm;
    let h = parseInt(parts[0], 10);
    const m = parts[1].slice(0, 2);
    if (Number.isNaN(h)) return hhmm;
    const suffix = h >= 12 ? "PM" : "AM";
    h = h % 12 || 12;
    return `${h}:${m} ${suffix}`;
  }

  function parseRequestTypes(req) {
    if (!req) return [];
    const order = ["Electrical", "Plumbing", "Repair and Maintenance", "Others"];
    const canonical = Object.fromEntries(order.map((t) => [t.toLowerCase(), t]));
    const source = Array.isArray(req.request_types)
      ? req.request_types
      : typeof req === "string"
      ? [req]
      : [req.request_type];
    const found = new Set();
    source.forEach((entry) => {
      String(entry || "")
        .split(",")
        .forEach((part) => {
          const canon = canonical[part.trim().toLowerCase()];
          if (canon) found.add(canon);
        });
    });
    return order.filter((t) => found.has(t));
  }

  function formatRequestType(req) {
    if (!req) return "";
    const types = parseRequestTypes(req);
    const other = String(req.request_type_other || "").trim();
    if (!types.length) return String(req.request_type || "").trim();
    return types.map((t) => (t === "Others" && other ? `Others (${other})` : t)).join(", ");
  }

  function formatName(person) {
    if (!person) return "";
    if (person.display_name) return person.display_name;
    return [person.first_name, person.middle_name, person.last_name]
      .filter((p) => p && String(p).trim())
      .map((p) => String(p).trim())
      .join(" ");
  }

  function formatSpecializations(specs) {
    if (!Array.isArray(specs)) return [];
    return specs
      .map((s) => String(s || "").trim())
      .filter((s) => s && s.toLowerCase() !== "others");
  }

  function sanitizeText(val) {
    return String(val || "")
      .replace(/[\x00-\x1f\x7f]+/g, " ")
      .replace(/[<>]/g, "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function capitalizeName(val) {
    const cleaned = sanitizeText(val);
    if (!cleaned) return "";
    return cleaned.replace(/(^|[\s\-'])([a-z])/g, (_, sep, ch) => sep + ch.toUpperCase());
  }

  function capitalizeFirst(val) {
    const cleaned = sanitizeText(val);
    if (!cleaned) return "";
    return cleaned.charAt(0).toUpperCase() + cleaned.slice(1);
  }

  function validateRequiredFields(elements) {
    let firstInvalid = null;
    elements.forEach((el) => {
      if (!el) return;
      const missing = !String(el.value || "").trim();
      el.classList.toggle("is-invalid", missing);
      if (missing && !firstInvalid) firstInvalid = el;
    });
    if (firstInvalid) firstInvalid.focus();
    return !firstInvalid;
  }

  function sanitizePhLocalPhone(raw) {
    let digits = String(raw || "").replace(/\D/g, "");
    if (digits.startsWith("639")) digits = digits.slice(2);
    else if (digits.startsWith("0")) digits = digits.replace(/^0+/, "");
    return digits.slice(0, 10);
  }

  function formatPhFullPhone(localRaw) {
    const digits = sanitizePhLocalPhone(localRaw);
    return digits ? `+63${digits}` : "";
  }

  function isValidPhLocalPhone(localRaw) {
    return /^9\d{9}$/.test(sanitizePhLocalPhone(localRaw));
  }

  // DRY: enforce digits-only max 10 chars (9XXXXXXXXX) on all [data-ph-phone] fields
  document.addEventListener("input", (e) => {
    const el = e.target;
    if (!el || !el.hasAttribute || !el.hasAttribute("data-ph-phone")) return;
    const cleaned = sanitizePhLocalPhone(el.value);
    if (el.value !== cleaned) el.value = cleaned;
  });

  document.addEventListener("paste", (e) => {
    const el = e.target;
    if (!el || !el.hasAttribute || !el.hasAttribute("data-ph-phone")) return;
    e.preventDefault();
    const pasted = (e.clipboardData || window.clipboardData).getData("text");
    el.value = sanitizePhLocalPhone(pasted);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });

  // DRY: clear red validation highlight immediately when user types or selects
  document.addEventListener("input", (e) => {
    if (e.target && e.target.classList && e.target.classList.contains("is-invalid")) {
      if (String(e.target.value || "").trim()) e.target.classList.remove("is-invalid");
    }
  });
  document.addEventListener("change", (e) => {
    if (e.target && e.target.classList && e.target.classList.contains("is-invalid")) {
      if (String(e.target.value || "").trim()) e.target.classList.remove("is-invalid");
    }
  });

  // DRY: reusable password visibility toggle for any button with data-toggle-password="<inputId>"
  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-toggle-password]");
    if (!btn) return;
    const input = document.getElementById(btn.getAttribute("data-toggle-password"));
    if (!input) return;
    const reveal = input.type === "password";
    input.type = reveal ? "text" : "password";
    btn.setAttribute("aria-label", reveal ? "Hide password" : "Show password");
    btn.setAttribute("title", reveal ? "Hide password" : "Show password");
    const icon = btn.querySelector("i");
    if (icon) icon.className = reveal ? "bi bi-eye-slash" : "bi bi-eye";
  });

  function formatDuration(req) {
    if (!req) return "Not specified";
    if (req.time_duration) return req.time_duration;
    if (req.date_start && req.date_finish) {
      const ds = new Date(`${String(req.date_start).slice(0, 10)}T00:00:00`);
      const df = new Date(`${String(req.date_finish).slice(0, 10)}T00:00:00`);
      if (!Number.isNaN(ds.getTime()) && !Number.isNaN(df.getTime()) && df >= ds) {
        const days = Math.round((df - ds) / 86400000) + 1;
        return days === 1 ? "1 day" : `${days} days`;
      }
    }
    return "Not specified";
  }

  function calculateDurationPreview(dateStart, dateFinish, timeStart, timeFinish) {
    if (!dateStart || !dateFinish || !timeStart || !timeFinish) return "";
    const [sh, sm] = timeStart.split(":").map(Number);
    const [fh, fm] = timeFinish.split(":").map(Number);
    if ([sh, sm, fh, fm].some(Number.isNaN)) return "";

    const startMins = sh * 60 + sm;
    const finishMins = fh * 60 + fm;
    const fmt = (mins) => {
      const hrs = Math.floor(mins / 60);
      const rem = mins % 60;
      const out = [];
      if (hrs) out.push(`${hrs} ${hrs === 1 ? "hr" : "hrs"}`);
      if (rem) out.push(`${rem} ${rem === 1 ? "min" : "mins"}`);
      return out.length ? out.join(" ") : "0 mins";
    };

    const ds = new Date(`${dateStart}T00:00:00`);
    const df = new Date(`${dateFinish}T00:00:00`);
    if (Number.isNaN(ds.getTime()) || Number.isNaN(df.getTime()) || df < ds) return "";

    const daySpan = Math.round((df - ds) / 86400000) + 1;
    if (daySpan === 1) {
      if (finishMins <= startMins) return "";
      return fmt(finishMins - startMins);
    }
    if (finishMins > startMins) {
      return `${daySpan} days (${fmt(finishMins - startMins)}/day)`;
    }
    const startDt = new Date(`${dateStart}T${timeStart}:00`);
    const finishDt = new Date(`${dateFinish}T${timeFinish}:00`);
    const totalMins = Math.max(0, Math.floor((finishDt - startDt) / 60000));
    return `${daySpan} days (${fmt(totalMins)} total)`;
  }

  function showToast(message, variant = "success") {
    let container = document.getElementById("ccToastContainer");
    if (!container) {
      container = document.createElement("div");
      container.id = "ccToastContainer";
      container.className = "toast-container position-fixed bottom-0 end-0 p-3";
      container.style.zIndex = "1100";
      document.body.appendChild(container);
    }
    const bgMap = {
      success: "text-bg-success",
      danger: "text-bg-danger",
      warning: "text-bg-warning",
      info: "text-bg-dark",
    };
    const toastEl = document.createElement("div");
    toastEl.className = `toast align-items-center border-0 ${bgMap[variant] || "text-bg-dark"}`;
    toastEl.setAttribute("role", "status");
    toastEl.setAttribute("aria-live", "polite");
    toastEl.innerHTML = `
      <div class="d-flex">
        <div class="toast-body">${escapeHtml(message)}</div>
        <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="Close"></button>
      </div>
    `;
    container.appendChild(toastEl);
    if (window.bootstrap && window.bootstrap.Toast) {
      const t = new window.bootstrap.Toast(toastEl, { delay: 4200 });
      t.show();
      toastEl.addEventListener("hidden.bs.toast", () => toastEl.remove());
    } else {
      setTimeout(() => toastEl.remove(), 4200);
    }
  }

  // DRY: shared 6-box single-digit OTP input controller (used by Admin & Personnel portals)
  function createOtpInputGroup(containerSelector, errorSelector = null) {
    const inputs = Array.from(document.querySelectorAll(`${containerSelector} .otp-digit-input`));
    const errorEl = errorSelector ? document.querySelector(errorSelector) : null;

    function clearError() {
      clearFieldError(null, errorEl);
    }

    function showError(message) {
      setFieldError(null, errorEl, message);
    }

    function reset(disabled = false) {
      clearError();
      inputs.forEach((inp) => {
        inp.value = "";
        inp.disabled = disabled;
        inp.classList.remove("is-invalid");
      });
      if (!disabled && inputs[0]) inputs[0].focus();
    }

    function setLocked(locked, keepInvalid = false) {
      inputs.forEach((inp) => {
        inp.disabled = locked;
        if (locked && !keepInvalid) inp.classList.remove("is-invalid");
      });
    }

    function markInvalid(clearValues = false) {
      inputs.forEach((inp) => {
        if (clearValues) inp.value = "";
        inp.classList.add("is-invalid");
      });
      if (inputs[0] && !inputs[0].disabled) inputs[0].focus();
    }

    function getCode() {
      return inputs.map((inp) => inp.value.trim()).join("");
    }

    function highlightMissing() {
      inputs.forEach((inp) => inp.classList.toggle("is-invalid", !inp.value.trim()));
      const firstBlank = inputs.find((inp) => !inp.value.trim());
      if (firstBlank) firstBlank.focus();
    }

    inputs.forEach((inp, idx) => {
      inp.addEventListener("input", () => {
        const digit = inp.value.replace(/\D/g, "").slice(-1);
        inp.value = digit;
        inputs.forEach((b) => b.classList.remove("is-invalid"));
        clearError();
        if (digit && idx < inputs.length - 1) inputs[idx + 1].focus();
      });

      inp.addEventListener("keydown", (e) => {
        if (e.key === "Backspace" && !inp.value && idx > 0) {
          inputs[idx - 1].value = "";
          inputs[idx - 1].focus();
        } else if (e.key === "ArrowLeft" && idx > 0) {
          inputs[idx - 1].focus();
        } else if (e.key === "ArrowRight" && idx < inputs.length - 1) {
          inputs[idx + 1].focus();
        }
      });

      inp.addEventListener("paste", (e) => {
        e.preventDefault();
        if (inp.disabled) return;
        const digits = (e.clipboardData || window.clipboardData).getData("text").replace(/\D/g, "").slice(0, inputs.length);
        if (!digits) return;
        clearError();
        digits.split("").forEach((ch, offset) => {
          if (inputs[offset]) {
            inputs[offset].value = ch;
            inputs[offset].classList.remove("is-invalid");
          }
        });
        inputs[Math.min(digits.length, inputs.length - 1)].focus();
      });
    });

    return { inputs, reset, setLocked, markInvalid, getCode, highlightMissing, showError, clearError };
  }

  // DRY: reliable clipboard copy that works on both HTTPS and local HTTP/LAN origins
  async function copyTextToClipboard(text) {
    const value = String(text || "");
    if (!value) return false;
    if (window.isSecureContext && navigator.clipboard && navigator.clipboard.writeText) {
      try {
        await navigator.clipboard.writeText(value);
        return true;
      } catch {
        // Fall through to legacy execCommand fallback below
      }
    }
    const ta = document.createElement("textarea");
    ta.value = value;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.top = "-9999px";
    ta.style.left = "-9999px";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    ta.setSelectionRange(0, value.length);
    let copied = false;
    try {
      copied = document.execCommand("copy");
    } catch {
      copied = false;
    }
    document.body.removeChild(ta);
    return copied;
  }

  // DRY: client-side image compression for fast mobile/Supabase uploads (< 200 KB)
  async function compressImageFile(file, maxDimension = 1400, quality = 0.82) {
    if (!file || !file.type || !/^image\/(jpeg|jpg|png|webp)$/i.test(file.type)) return file;
    if (file.size <= 300 * 1024) return file;
    try {
      const bitmap = await new Promise((resolve, reject) => {
        const img = new Image();
        const url = URL.createObjectURL(file);
        img.onload = () => {
          URL.revokeObjectURL(url);
          resolve(img);
        };
        img.onerror = (err) => {
          URL.revokeObjectURL(url);
          reject(err);
        };
        img.src = url;
      });
      let { width, height } = bitmap;
      if (width > maxDimension || height > maxDimension) {
        if (width >= height) {
          height = Math.round((height * maxDimension) / width);
          width = maxDimension;
        } else {
          width = Math.round((width * maxDimension) / height);
          height = maxDimension;
        }
      }
      const canvas = document.createElement("canvas");
      canvas.width = width;
      canvas.height = height;
      const ctx = canvas.getContext("2d");
      if (!ctx) return file;
      ctx.drawImage(bitmap, 0, 0, width, height);
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
      if (!blob || blob.size >= file.size) return file;
      const baseName = (file.name || "site-photo").replace(/\.[^.]+$/, "");
      return new File([blob], `${baseName}.jpg`, { type: "image/jpeg", lastModified: Date.now() });
    } catch {
      return file;
    }
  }

  // DRY: shared 5-rule live password checklist (Admin Profile/Forgot & Personnel Activation/Forgot)
  function evaluatePasswordChecklist(pwInput, confirmInput, prefix) {
    const pw = pwInput ? pwInput.value : "";
    const confirm = confirmInput ? confirmInput.value : "";
    const pwRules = [
      [`${prefix}Len`, pw.length >= 8],
      [`${prefix}Letter`, /[A-Za-z]/.test(pw)],
      [`${prefix}Number`, /[0-9]/.test(pw)],
      [`${prefix}Special`, /[^A-Za-z0-9\s]/.test(pw)],
    ];
    let pwValid = true;
    pwRules.forEach(([id, ok]) => {
      const el = document.getElementById(id);
      if (el) {
        el.classList.toggle("is-met", ok);
        const icon = el.querySelector("i");
        if (icon) icon.className = ok ? "bi bi-check-circle-fill" : "bi bi-circle";
      }
      if (!ok) pwValid = false;
    });
    const matchOk = pw.length > 0 && pw === confirm;
    const matchEl = document.getElementById(`${prefix}Match`);
    if (matchEl) {
      matchEl.classList.toggle("is-met", matchOk);
      const icon = matchEl.querySelector("i");
      if (icon) icon.className = matchOk ? "bi bi-check-circle-fill" : "bi bi-circle";
    }
    return { allOk: pwValid && matchOk, pwValid, matchOk };
  }

  // DRY: shared sliding inactivity guard for authenticated portals (default 90 minutes)
  function createInactivityGuard({ timeoutMinutes = 90, refreshIntervalMinutes = 15, onRefresh, onTimeout }) {
    let active = false;
    let timeoutMs = Math.max(1, Number(timeoutMinutes) || 90) * 60 * 1000;
    const refreshMs = Math.max(1, Number(refreshIntervalMinutes) || 15) * 60 * 1000;
    let lastActivityAt = Date.now();
    let lastServerTouchAt = Date.now();
    let checkTimer = null;
    let refreshing = false;

    const EVENTS = ["pointerdown", "keydown", "scroll", "touchstart", "click"];

    function triggerTimeout() {
      stop();
      if (typeof onTimeout === "function") onTimeout();
    }

    function onUserActivity() {
      if (!active) return;
      const now = Date.now();
      if (now - lastActivityAt >= timeoutMs) {
        triggerTimeout();
        return;
      }
      lastActivityAt = now;
      if (!refreshing && typeof onRefresh === "function" && now - lastServerTouchAt >= refreshMs) {
        refreshing = true;
        lastServerTouchAt = now;
        Promise.resolve(onRefresh())
          .catch(() => {})
          .finally(() => {
            refreshing = false;
          });
      }
    }

    function checkIdle() {
      if (!active) return;
      if (Date.now() - lastActivityAt >= timeoutMs) {
        triggerTimeout();
      }
    }

    function onVisibilityChange() {
      if (document.visibilityState === "visible") checkIdle();
    }

    function start(customTimeoutMinutes) {
      if (customTimeoutMinutes) {
        timeoutMs = Math.max(1, Number(customTimeoutMinutes) || 90) * 60 * 1000;
      }
      stop();
      active = true;
      lastActivityAt = Date.now();
      lastServerTouchAt = Date.now();
      EVENTS.forEach((evt) => window.addEventListener(evt, onUserActivity, { passive: true }));
      document.addEventListener("visibilitychange", onVisibilityChange);
      checkTimer = setInterval(checkIdle, 30000);
    }

    function stop() {
      active = false;
      if (checkTimer) {
        clearInterval(checkTimer);
        checkTimer = null;
      }
      EVENTS.forEach((evt) => window.removeEventListener(evt, onUserActivity));
      document.removeEventListener("visibilitychange", onVisibilityChange);
    }

    return { start, stop };
  }

  // DRY: shared countdown cooldown controller for OTP Resend buttons
  function createCooldownTimer(buttonEl, label = "Resend OTP") {
    let timer = null;
    let remaining = 0;

    function stop() {
      if (timer) {
        clearInterval(timer);
        timer = null;
      }
    }

    function start(seconds) {
      stop();
      remaining = Math.max(0, Number(seconds) || 0);
      if (!buttonEl) return;
      if (remaining <= 0) {
        buttonEl.disabled = false;
        buttonEl.textContent = label;
        return;
      }
      buttonEl.disabled = true;
      buttonEl.textContent = `${label} (${remaining}s)`;
      timer = setInterval(() => {
        remaining -= 1;
        if (remaining <= 0) {
          stop();
          buttonEl.disabled = false;
          buttonEl.textContent = label;
        } else {
          buttonEl.textContent = `${label} (${remaining}s)`;
        }
      }, 1000);
    }

    return { start, stop };
  }

  // DRY: inline per-field error highlight + shake helper (used by all login & password forms)
  function setFieldError(inputEl, errorEl, message) {
    if (inputEl) inputEl.classList.add("is-invalid");
    if (errorEl) {
      if (message) errorEl.textContent = message;
      errorEl.classList.remove("d-none", "cc-shake");
      void errorEl.offsetWidth; // restart shake animation on repeated attempts
      errorEl.classList.add("cc-shake");
    }
  }

  function clearFieldError(inputEl, errorEl) {
    if (inputEl) inputEl.classList.remove("is-invalid");
    if (errorEl) {
      errorEl.classList.add("d-none");
      errorEl.classList.remove("cc-shake");
    }
  }

  function bindFieldErrorClear(pairs) {
    pairs.forEach(([inputEl, errorEl]) => {
      if (!inputEl || !errorEl) return;
      inputEl.addEventListener("input", () => clearFieldError(inputEl, errorEl));
    });
  }

  function validatePasswordFields(pwInput, pwErrEl, confirmInput, confirmErrEl, prefix) {
    const { allOk, pwValid, matchOk } = evaluatePasswordChecklist(pwInput, confirmInput, prefix);
    const pw = pwInput ? pwInput.value : "";
    const confirm = confirmInput ? confirmInput.value : "";
    let firstInvalid = null;

    if (!pw) {
      setFieldError(pwInput, pwErrEl, "Enter a new password");
      firstInvalid = pwInput;
    } else if (!pwValid) {
      setFieldError(pwInput, pwErrEl, "Password does not meet requirements");
      firstInvalid = pwInput;
    } else {
      clearFieldError(pwInput, pwErrEl);
    }

    if (!confirm) {
      setFieldError(confirmInput, confirmErrEl, "Confirm your password");
      if (!firstInvalid) firstInvalid = confirmInput;
    } else if (!matchOk) {
      setFieldError(confirmInput, confirmErrEl, "Passwords do not match");
      if (!firstInvalid) firstInvalid = confirmInput;
    } else {
      clearFieldError(confirmInput, confirmErrEl);
    }

    return { allOk, firstInvalid };
  }

  return {
    escapeHtml,
    apiFetch,
    statusLabel,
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
    calculateDurationPreview,
    createOtpInputGroup,
    evaluatePasswordChecklist,
    createCooldownTimer,
    createInactivityGuard,
    copyTextToClipboard,
    compressImageFile,
    showToast,
  };
})();
