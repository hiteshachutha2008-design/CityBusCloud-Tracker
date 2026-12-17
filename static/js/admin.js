/* Shared Admin Dashboard Utilities (CSRF-aware Fetch, Toasts, Confirm Dialogs) */

window.AdminUI = (function () {
  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") || "" : "";
  }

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
    const method = (options.method || "GET").toUpperCase();
    const headers = Object.assign({}, options.headers || {});
    if (method !== "GET" && method !== "HEAD") {
      headers["X-CSRFToken"] = getCsrfToken();
      if (options.body && !(options.body instanceof FormData) && !headers["Content-Type"]) {
        headers["Content-Type"] = "application/json";
      }
    }
    const resp = await fetch(url, Object.assign({}, options, { headers }));
    let data = {};
    try {
      data = await resp.json();
    } catch (_err) {
      data = {};
    }
    if (!resp.ok) {
      throw new Error(data.error || `Request failed (${resp.status})`);
    }
    return data;
  }

  function showToast(message, type = "success") {
    const container = document.getElementById("adminToastContainer");
    if (!container) return;

    const palette = {
      success: "text-bg-success",
      danger: "text-bg-danger",
      warning: "text-bg-warning",
      info: "text-bg-primary",
    };
    const toastClass = palette[type] || "text-bg-primary";
    const id = `adm-toast-${Date.now()}-${Math.floor(Math.random() * 1000)}`;

    const el = document.createElement("div");
    el.id = id;
    el.className = `toast align-items-center ${toastClass} border-0 shadow`;
    el.setAttribute("role", "alert");
    el.setAttribute("aria-live", "assertive");
    el.setAttribute("aria-atomic", "true");
    el.innerHTML = `
      <div class="d-flex">
        <div class="toast-body fw-medium">${escapeHtml(message)}</div>
        <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="Close"></button>
      </div>`;
    container.appendChild(el);
    const toast = new bootstrap.Toast(el, { delay: 4000 });
    el.addEventListener("hidden.bs.toast", () => el.remove());
    toast.show();
  }

  let pendingConfirmHandler = null;
  function confirmDelete(title, message, onConfirm) {
    const modalEl = document.getElementById("adminConfirmModal");
    if (!modalEl) {
      if (window.confirm(message)) onConfirm();
      return;
    }
    const titleEl = document.getElementById("adminConfirmTitle");
    const bodyEl = document.getElementById("adminConfirmBody");
    const confirmBtn = document.getElementById("adminConfirmActionBtn");

    if (titleEl) titleEl.textContent = title || "Confirm Deletion";
    if (bodyEl) bodyEl.textContent = message || "Are you sure you want to delete this record?";

    if (pendingConfirmHandler && confirmBtn) {
      confirmBtn.removeEventListener("click", pendingConfirmHandler);
    }

    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    pendingConfirmHandler = async () => {
      confirmBtn.disabled = true;
      try {
        await onConfirm();
        modal.hide();
      } finally {
        confirmBtn.disabled = false;
      }
    };
    confirmBtn.addEventListener("click", pendingConfirmHandler);
    modal.show();
  }

  function statusBadge(status) {
    const s = (status || "Active").toLowerCase();
    if (s === "active") {
      return '<span class="badge bg-success-subtle text-success border border-success-subtle">Active</span>';
    }
    if (s === "under maintenance") {
      return '<span class="badge bg-warning-subtle text-warning-emphasis border border-warning-subtle">Under Maintenance</span>';
    }
    return '<span class="badge bg-secondary-subtle text-secondary border border-secondary-subtle">Inactive</span>';
  }

  return {
    getCsrfToken,
    escapeHtml,
    apiFetch,
    showToast,
    confirmDelete,
    statusBadge,
  };
})();
