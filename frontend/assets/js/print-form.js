(function () {
  const { apiFetch, escapeHtml, statusLabel, formatDate, formatDateTime, formatTime, formatName, parseRequestTypes } = window.CampusCare;

  const loadingEl = document.getElementById("printLoading");
  const errorEl = document.getElementById("printError");
  const sheetEl = document.getElementById("officialFormSheet");
  const photoSheetEl = document.getElementById("photoAttachmentSheet");
  const togglePhotoCb = document.getElementById("togglePhotoPage");

  document.getElementById("printNowBtn").addEventListener("click", () => window.print());
  togglePhotoCb.addEventListener("change", () => {
    photoSheetEl.classList.toggle("is-hidden", !togglePhotoCb.checked);
  });

  function setCheckboxGroup(selector, attrName, activeValue) {
    const activeSet = new Set(
      activeValue instanceof Set
        ? activeValue
        : Array.isArray(activeValue)
        ? activeValue
        : activeValue
        ? [activeValue]
        : []
    );
    document.querySelectorAll(selector).forEach((box) => {
      const match = activeSet.has(box.getAttribute(attrName));
      box.classList.toggle("is-checked", match);
      box.textContent = match ? "✓" : "";
    });
  }

  async function init() {
    const params = new URLSearchParams(window.location.search);
    const id = params.get("id");
    if (!id) {
      loadingEl.style.display = "none";
      errorEl.style.display = "block";
      errorEl.textContent = "Missing work request ID parameter (?id=...). Open this form from the MESO Admin Dashboard.";
      return;
    }

    try {
      const data = await apiFetch(`/api/admin/requests/${encodeURIComponent(id)}`);
      const req = data.request;
      const roster = data.personnel_roster || [];
      const assignedIds = new Set((req.assigned_personnel || []).map((p) => p.id));

      document.title = `${req.tracking_code} | EVSU-OC MESO Work Request Form`;
      document.getElementById("toolbarTitle").textContent = `Official Form: ${req.tracking_code}`;

      document.getElementById("pfTrackingCode").textContent = req.tracking_code;
      document.getElementById("pfDateFiled").textContent = formatDateTime(req.created_at);
      document.getElementById("pfStatus").textContent = statusLabel(req.status);

      document.getElementById("pfOffice").textContent = req.requesting_office;
      document.getElementById("pfRequestedBy").textContent = req.requested_by;
      const selectedTypes = parseRequestTypes(req);
      setCheckboxGroup("#pfTypeRow .cb-box", "data-type", selectedTypes);
      document.getElementById("pfTypeOther").textContent = selectedTypes.includes("Others") ? req.request_type_other || "" : "";

      document.getElementById("pfLocation").textContent = req.location;
      document.getElementById("pfDescription").textContent = req.description_of_work;

      document.getElementById("pfDateStart").textContent = formatDate(req.date_start);
      document.getElementById("pfDateFinish").textContent = formatDate(req.date_finish);
      document.getElementById("pfTimeStart").textContent = req.time_start ? formatTime(req.time_start) : "—";
      document.getElementById("pfTimeFinish").textContent = req.time_finish ? formatTime(req.time_finish) : "—";
      document.getElementById("pfDuration").textContent = req.time_duration || "—";
      document.getElementById("pfPersonnelNeeded").textContent =
        req.personnel_needed !== null && req.personnel_needed !== undefined ? String(req.personnel_needed) : "—";

      setCheckboxGroup("#pfMaterialsRow .cb-box", "data-mat", req.materials_availability || "");

      // Build 13-person (or full roster) numbered checkbox grid, padded to multiples of 3 (min 15 cells = 13+ slots neatly aligned)
      const gridEl = document.getElementById("pfPersonnelGrid");
      const displayStaff = roster.slice();
      const targetMin = Math.max(13, displayStaff.length);
      const paddedCount = Math.ceil(targetMin / 3) * 3;
      const cells = [];

      for (let i = 0; i < paddedCount; i += 1) {
        const person = displayStaff[i];
        if (person) {
          const checked = assignedIds.has(person.id);
          const pName = formatName(person);
          cells.push(`
            <div class="personnel-cell ${checked ? "is-assigned" : ""}">
              <span class="cb-box ${checked ? "is-checked" : ""}">${checked ? "✓" : ""}</span>
              <span class="personnel-num">${i + 1}.</span>
              <span class="personnel-name" title="${escapeHtml(pName)}">${escapeHtml(pName)}</span>
            </div>
          `);
        } else {
          cells.push(`<div class="personnel-cell"></div>`);
        }
      }
      gridEl.innerHTML = cells.join("");

      // Signatories
      const sigs = data.signatories || {};
      if (sigs.recommending) {
        if (sigs.recommending.name) document.getElementById("pfRecName").textContent = sigs.recommending.name.toUpperCase();
        const recRole = sigs.recommending.position_title || sigs.recommending.full_title;
        if (recRole) document.getElementById("pfRecRole").textContent = recRole;
      }
      if (sigs.approved_by) {
        if (sigs.approved_by.name) document.getElementById("pfDirName").textContent = sigs.approved_by.name.toUpperCase();
        const dirRole = sigs.approved_by.position_title || sigs.approved_by.full_title;
        if (dirRole) document.getElementById("pfDirRole").textContent = dirRole;
      }
      document.getElementById("pfRecStamp").textContent = req.recommending_approval
        ? `[✓] RECOMMENDED${req.recommending_approved_at ? " — " + formatDate(req.recommending_approved_at) : ""}`
        : "";
      document.getElementById("pfDirStamp").textContent = req.campus_director_approval
        ? `[✓] APPROVED${req.campus_director_approved_at ? " — " + formatDate(req.campus_director_approved_at) : ""}`
        : "";

      // Completion / Action Taken
      document.getElementById("pfDispatchedAt").textContent = req.dispatched_at ? formatDateTime(req.dispatched_at) : "—";
      document.getElementById("pfCompletedAt").textContent = req.completed_at ? formatDateTime(req.completed_at) : "—";
      document.getElementById("pfCompletedBy").textContent = req.completed_by_name || "—";

      let remarksText = "";
      if (req.status === "completed") {
        remarksText = req.completion_remarks || "Work completed.";
      } else if (req.status === "rejected") {
        remarksText = `REJECTED: ${req.rejection_reason || ""}`;
      } else if (req.status === "on_hold") {
        remarksText = `ON HOLD: ${req.admin_notes || "Pending materials or schedule availability."}`;
      } else if (req.admin_notes) {
        remarksText = req.admin_notes;
      }
      document.getElementById("pfRemarks").textContent = remarksText;
      document.getElementById("pfPrintedAt").textContent = `Printed: ${formatDateTime(new Date().toISOString())}`;

      // Page 2 Photo Attachment
      document.getElementById("pfPhotoCode").textContent = req.tracking_code;
      document.getElementById("pfPhotoLocation").textContent = `${req.requesting_office} — ${req.location}`;
      document.getElementById("pfPhotoImg").src = req.photo_url || "";

      loadingEl.style.display = "none";
      sheetEl.style.display = "block";
    } catch (err) {
      loadingEl.style.display = "none";
      errorEl.style.display = "block";
      errorEl.textContent =
        err.status === 401
          ? "MESO Admin authentication is required to view and print this form. Please sign in at /admin first."
          : err.message || "Unable to load work request form.";
    }
  }

  init();
})();
