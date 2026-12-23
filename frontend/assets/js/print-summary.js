(function () {
  const { apiFetch, escapeHtml, formatDate, formatDateTime, statusLabel, formatRequestType } = window.CampusCare;

  document.getElementById("printSummaryBtn").addEventListener("click", () => window.print());

  async function init() {
    const qs = window.location.search;
    const loadingEl = document.getElementById("sumLoading");
    const errorEl = document.getElementById("sumError");
    const sheetEl = document.getElementById("summarySheet");

    try {
      const data = await apiFetch(`/api/admin/reports/summary${qs}`);
      const k = data.kpis;
      const df = data.filters.date_from;
      const dt = data.filters.date_to;
      const stFilter = data.filters.status;
      const rtFilter = data.filters.request_type;

      const periodParts = [
        df || dt ? `${df ? formatDate(df) : "Start"} to ${dt ? formatDate(dt) : "Present"}` : "All Dates",
      ];
      if (stFilter) periodParts.push(`Status: ${statusLabel(stFilter)}`);
      if (rtFilter) periodParts.push(`Type: ${rtFilter}`);
      document.getElementById("sumPeriod").textContent = periodParts.join(" · ");
      document.getElementById("sumRate").textContent = `${k.completion_rate}%`;
      document.getElementById("sumGenerated").textContent = formatDateTime(data.generated_at);

      document.getElementById("skTotal").textContent = k.total;
      document.getElementById("skPending").textContent = k.pending;
      document.getElementById("skProgress").textContent = k.in_progress;
      document.getElementById("skHold").textContent = k.on_hold;
      document.getElementById("skCompleted").textContent = k.completed;
      document.getElementById("skRejected").textContent = k.rejected;

      document.getElementById("sumTypeBody").innerHTML = data.by_type
        .map((row) => `<tr><td>${escapeHtml(row.request_type)}</td><td style="text-align:right; font-weight:700;">${row.count}</td></tr>`)
        .join("");

      document.getElementById("sumDeptBody").innerHTML = data.by_department.length
        ? data.by_department
            .map((row) => `<tr><td>${escapeHtml(row.department)}</td><td style="text-align:right; font-weight:700;">${row.count}</td></tr>`)
            .join("")
        : `<tr><td colspan="2" style="text-align:center;">No records</td></tr>`;

      document.getElementById("sumListBody").innerHTML = data.recent_requests.length
        ? data.recent_requests
            .map(
              (r) => `
          <tr>
            <td style="font-weight:700; white-space:nowrap;">${escapeHtml(r.tracking_code)}</td>
            <td>${escapeHtml(r.requesting_office)}<br/><span style="font-size:8pt; color:#444;">${escapeHtml(r.requested_by)}</span></td>
            <td>${escapeHtml(formatRequestType(r))}</td>
            <td>${escapeHtml(r.location)}</td>
            <td style="white-space:nowrap;">${escapeHtml(formatDate(r.date_start))} - ${escapeHtml(formatDate(r.date_finish))}</td>
            <td style="text-transform:uppercase; font-weight:700; font-size:8pt;">${escapeHtml(statusLabel(r.status))}</td>
          </tr>
        `
            )
            .join("")
        : `<tr><td colspan="6" style="text-align:center;">No work requests in selected period.</td></tr>`;

      const sigs = data.signatories || {};
      if (sigs.recommending) {
        if (sigs.recommending.name) document.getElementById("sumRecName").textContent = sigs.recommending.name.toUpperCase();
        const recRole = sigs.recommending.position_title || sigs.recommending.full_title;
        if (recRole) document.getElementById("sumRecRole").textContent = recRole;
      }
      if (sigs.approved_by) {
        if (sigs.approved_by.name) document.getElementById("sumDirName").textContent = sigs.approved_by.name.toUpperCase();
        const dirRole = sigs.approved_by.position_title || sigs.approved_by.full_title;
        if (dirRole) document.getElementById("sumDirRole").textContent = dirRole;
      }

      loadingEl.style.display = "none";
      sheetEl.style.display = "block";
    } catch (err) {
      loadingEl.style.display = "none";
      errorEl.style.display = "block";
      errorEl.textContent =
        err.status === 401
          ? "MESO Admin authentication required. Sign in at /admin first."
          : err.message || "Unable to load summary report.";
    }
  }

  init();
})();
