(function () {
  const {
    apiFetch,
    escapeHtml,
    formatDate,
    formatTime,
    formatRequestType,
    sanitizeText,
    capitalizeName,
    capitalizeFirst,
    validateRequiredFields,
    calculateDurationPreview,
    copyTextToClipboard,
    compressImageFile,
    showToast,
  } = window.CampusCare;

  const form = document.getElementById("workRequestForm");
  const errorAlert = document.getElementById("formErrorAlert");
  const formWorkspace = document.getElementById("formWorkspace");
  const confirmationView = document.getElementById("confirmationView");

  const typeCheckboxes = document.querySelectorAll('input[name="request_type"]');
  const typeOthersCb = document.getElementById("typeOthers");
  const otherTypeGroup = document.getElementById("otherTypeGroup");
  const otherTypeInput = document.getElementById("requestTypeOther");

  const dateStartEl = document.getElementById("dateStart");
  const dateFinishEl = document.getElementById("dateFinish");
  const timeStartEl = document.getElementById("timeStart");
  const timeFinishEl = document.getElementById("timeFinish");
  const durationEl = document.getElementById("timeDurationPreview");
  const personnelNeededEl = document.getElementById("personnelNeeded");

  const photoInput = document.getElementById("photoInput");
  const photoDropzone = document.getElementById("photoDropzone");
  const photoEmptyState = document.getElementById("photoEmptyState");
  const photoPreviewState = document.getElementById("photoPreviewState");
  const photoPreviewImg = document.getElementById("photoPreviewImg");
  const photoFileMeta = document.getElementById("photoFileMeta");
  const replacePhotoBtn = document.getElementById("replacePhotoBtn");

  const submitBtn = document.getElementById("submitBtn");
  const copyCodeBtn = document.getElementById("copyCodeBtn");
  const submitAnotherBtn = document.getElementById("submitAnotherBtn");

  let selectedFile = null;
  let previewObjectUrl = null;

  // Default Date Start & Date Finish to today
  const todayIso = new Date().toISOString().slice(0, 10);
  dateStartEl.value = todayIso;
  dateFinishEl.value = todayIso;
  dateFinishEl.min = todayIso;

  function showError(msg) {
    errorAlert.textContent = msg;
    errorAlert.classList.remove("d-none");
    errorAlert.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  function clearError() {
    errorAlert.classList.add("d-none");
    errorAlert.textContent = "";
  }

  // Toggle "Others" specify input (multi-select checkboxes)
  const typeGrid = document.querySelector(".type-option-grid");
  typeCheckboxes.forEach((cb) => {
    cb.addEventListener("change", () => {
      if (typeGrid) typeGrid.classList.remove("cc-field-invalid");
      const isOthers = Boolean(typeOthersCb && typeOthersCb.checked);
      otherTypeGroup.classList.toggle("d-none", !isOthers);
      otherTypeInput.required = isOthers;
      if (!isOthers) {
        otherTypeInput.value = "";
        otherTypeInput.classList.remove("is-invalid");
      }
    });
  });

  // Live Time Duration preview & date sync
  function refreshDuration() {
    if (dateStartEl.value) {
      dateFinishEl.min = dateStartEl.value;
      if (dateFinishEl.value && dateFinishEl.value < dateStartEl.value) {
        dateFinishEl.value = dateStartEl.value;
      }
    }
    const preview = calculateDurationPreview(
      dateStartEl.value,
      dateFinishEl.value,
      timeStartEl.value,
      timeFinishEl.value
    );
    durationEl.value = preview || "";
  }

  [dateStartEl, dateFinishEl, timeStartEl, timeFinishEl].forEach((el) => {
    el.addEventListener("change", refreshDuration);
    el.addEventListener("input", refreshDuration);
  });

  function normalizePersonnelNeeded() {
    const parsed = parseInt(String(personnelNeededEl.value || "").trim(), 10);
    const normalized = Number.isNaN(parsed) || parsed < 1 ? 1 : Math.min(parsed, 100);
    personnelNeededEl.value = String(normalized);
    personnelNeededEl.classList.remove("is-invalid");
    return normalized;
  }

  personnelNeededEl.addEventListener("blur", normalizePersonnelNeeded);
  personnelNeededEl.addEventListener("change", normalizePersonnelNeeded);

  // Photo picker & preview
  function handleSelectedPhoto(file) {
    if (!file) return;
    if (!file.type || !file.type.startsWith("image/")) {
      showError("Please choose a valid image file (JPEG, PNG, WEBP, GIF, or HEIC).");
      return;
    }
    if (file.size > 10 * 1024 * 1024) {
      showError("Photo is larger than 10 MB. Please capture or choose a smaller image.");
      return;
    }
    clearError();
    photoDropzone.classList.remove("cc-field-invalid");
    selectedFile = file;
    if (previewObjectUrl) URL.revokeObjectURL(previewObjectUrl);
    previewObjectUrl = URL.createObjectURL(file);
    photoPreviewImg.src = previewObjectUrl;
    const sizeKb = file.size >= 1048576 ? `${(file.size / 1048576).toFixed(2)} MB` : `${Math.round(file.size / 1024)} KB`;
    photoFileMeta.textContent = `${file.name} (${sizeKb})`;
    photoEmptyState.classList.add("d-none");
    photoPreviewState.classList.remove("d-none");
  }

  photoDropzone.addEventListener("click", (e) => {
    if (e.target.closest("#replacePhotoBtn")) return;
    photoInput.click();
  });

  photoDropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      photoInput.click();
    }
  });

  replacePhotoBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    photoInput.click();
  });

  photoInput.addEventListener("change", () => {
    if (photoInput.files && photoInput.files[0]) {
      handleSelectedPhoto(photoInput.files[0]);
    }
  });

  photoDropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    photoDropzone.classList.add("is-dragover");
  });

  photoDropzone.addEventListener("dragleave", () => {
    photoDropzone.classList.remove("is-dragover");
  });

  photoDropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    photoDropzone.classList.remove("is-dragover");
    if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]) {
      handleSelectedPhoto(e.dataTransfer.files[0]);
    }
  });

  function setSubmitting(loading) {
    submitBtn.disabled = loading;
    submitBtn.querySelector(".btn-label").classList.toggle("d-none", loading);
    submitBtn.querySelector(".btn-spinner").classList.toggle("d-none", !loading);
  }

  // Form Submission (with red highlights on missing required fields + sanitization/capitalization)
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearError();

    const officeEl = document.getElementById("requestingOffice");
    const firstEl = document.getElementById("requesterFirstName");
    const middleEl = document.getElementById("requesterMiddleName");
    const lastEl = document.getElementById("requesterLastName");
    const locationEl = document.getElementById("location");
    const descEl = document.getElementById("descriptionOfWork");

    const selectedTypes = Array.from(document.querySelectorAll('input[name="request_type"]:checked')).map((el) => el.value);
    const hasOthers = selectedTypes.includes("Others");
    const reqFields = [officeEl, firstEl, lastEl, locationEl, descEl, dateStartEl, dateFinishEl];
    if (hasOthers) reqFields.push(otherTypeInput);

    const fieldsValid = validateRequiredFields(reqFields);
    if (typeGrid) typeGrid.classList.toggle("cc-field-invalid", selectedTypes.length === 0);
    photoDropzone.classList.toggle("cc-field-invalid", !selectedFile);

    if (!fieldsValid || selectedTypes.length === 0 || !selectedFile) {
      return;
    }
    if (dateFinishEl.value < dateStartEl.value) {
      dateFinishEl.classList.add("is-invalid");
      showError("Date Finish cannot be earlier than Date Start.");
      return;
    }
    if (
      dateStartEl.value === dateFinishEl.value &&
      timeStartEl.value &&
      timeFinishEl.value &&
      timeFinishEl.value <= timeStartEl.value
    ) {
      timeFinishEl.classList.add("is-invalid");
      showError("Time Finish must be later than Time Start for same-day requests.");
      return;
    }

    const cleanOffice = sanitizeText(officeEl.value);
    const cleanFirst = capitalizeName(firstEl.value);
    const cleanMiddle = capitalizeName(middleEl.value);
    const cleanLast = capitalizeName(lastEl.value);
    const cleanLocation = capitalizeFirst(locationEl.value);
    const cleanDesc = descEl.value.replace(/[<>]/g, "").trim();
    const cleanOther = hasOthers
      ? otherTypeInput.value
          .split(",")
          .map((part) => capitalizeFirst(part))
          .filter(Boolean)
          .join(", ")
      : "";

    firstEl.value = cleanFirst;
    middleEl.value = cleanMiddle;
    lastEl.value = cleanLast;
    if (cleanOther) otherTypeInput.value = cleanOther;

    const formData = new FormData();
    formData.append("requesting_office", cleanOffice);
    formData.append("requester_first_name", cleanFirst);
    if (cleanMiddle) formData.append("requester_middle_name", cleanMiddle);
    formData.append("requester_last_name", cleanLast);
    selectedTypes.forEach((t) => formData.append("request_type", t));
    if (hasOthers) {
      formData.append("request_type_other", cleanOther);
    }
    formData.append("location", cleanLocation);
    formData.append("description_of_work", cleanDesc);
    formData.append("date_start", dateStartEl.value);
    formData.append("date_finish", dateFinishEl.value);
    if (timeStartEl.value) formData.append("time_start", timeStartEl.value);
    if (timeFinishEl.value) formData.append("time_finish", timeFinishEl.value);
    const pNeeded = normalizePersonnelNeeded();
    formData.append("personnel_needed", String(pNeeded));
    const matAvail = document.getElementById("materialsAvailability").value || "Not Applicable";
    formData.append("materials_availability", matAvail);

    setSubmitting(true);
    try {
      const uploadFile = await compressImageFile(selectedFile);
      formData.append("photo", uploadFile, uploadFile.name || "site-photo.jpg");

      const result = await apiFetch("/api/public/requests", {
        method: "POST",
        body: formData,
      });

      const req = result.request;
      document.getElementById("confirmTrackingCode").textContent = req.tracking_code;
      document.getElementById("trackNowLink").href = `/track?code=${encodeURIComponent(req.tracking_code)}`;

      const scheduleStr = `${formatDate(req.date_start)} to ${formatDate(req.date_finish)}` +
        (req.time_start && req.time_finish ? ` (${formatTime(req.time_start)} to ${formatTime(req.time_finish)})` : "");

      document.getElementById("confirmSummary").innerHTML = `
        <div class="col-sm-6">
          <div class="text-muted-cc">Requesting Office</div>
          <div class="fw-semibold">${escapeHtml(req.requesting_office)}</div>
        </div>
        <div class="col-sm-6">
          <div class="text-muted-cc">Requested By</div>
          <div class="fw-semibold">${escapeHtml(req.requested_by)}</div>
        </div>
        <div class="col-sm-6">
          <div class="text-muted-cc">Type of Request</div>
          <div class="fw-semibold">${escapeHtml(formatRequestType(req))}</div>
        </div>
        <div class="col-sm-6">
          <div class="text-muted-cc">Location</div>
          <div class="fw-semibold">${escapeHtml(req.location)}</div>
        </div>
        <div class="col-sm-6">
          <div class="text-muted-cc">Target Schedule</div>
          <div class="fw-semibold tabular-nums">${escapeHtml(scheduleStr)}</div>
        </div>
        <div class="col-sm-6">
          <div class="text-muted-cc">Duration</div>
          <div class="fw-semibold tabular-nums">${escapeHtml(req.time_duration || "Not specified")}</div>
        </div>
      `;

      formWorkspace.classList.add("d-none");
      confirmationView.classList.remove("d-none");
      window.scrollTo({ top: 0, behavior: "smooth" });
      showToast(`Work request ${req.tracking_code} submitted.`, "success");
    } catch (err) {
      showError(err.message || "Unable to submit work request. Please review all fields.");
    } finally {
      setSubmitting(false);
    }
  });

  copyCodeBtn.addEventListener("click", async () => {
    const code = document.getElementById("confirmTrackingCode").textContent.trim();
    const ok = await copyTextToClipboard(code);
    if (ok) {
      const origHtml = copyCodeBtn.innerHTML;
      copyCodeBtn.innerHTML = '<i class="bi bi-check2 me-1"></i>Copied!';
      setTimeout(() => {
        copyCodeBtn.innerHTML = origHtml;
      }, 2000);
      showToast(`Copied ${code} to clipboard.`, "success");
    } else {
      showToast(`Copy failed. Your code is ${code}.`, "warning");
    }
  });

  submitAnotherBtn.addEventListener("click", () => {
    form.reset();
    dateStartEl.value = todayIso;
    dateFinishEl.value = todayIso;
    durationEl.value = "";
    personnelNeededEl.value = "1";
    otherTypeGroup.classList.add("d-none");
    otherTypeInput.required = false;
    selectedFile = null;
    photoDropzone.classList.remove("cc-field-invalid");
    photoEmptyState.classList.remove("d-none");
    photoPreviewState.classList.add("d-none");
    clearError();
    confirmationView.classList.add("d-none");
    formWorkspace.classList.remove("d-none");
    window.scrollTo({ top: 0, behavior: "smooth" });
  });
})();
