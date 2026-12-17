/* Interactive Leaflet.js + OpenStreetMap Bus Tracking Controller
   Displays simulated/demo GPS coordinates from /api/buses.
*/

(function () {
  const mapEl = document.getElementById("busMap");
  if (!mapEl) return;

  const busListEl = document.getElementById("busListContainer");
  const searchInput = document.getElementById("busSearchInput");
  const routeSelect = document.getElementById("routeFilterSelect");
  const refreshBtn = document.getElementById("refreshLocationBtn");
  const autoRefreshToggle = document.getElementById("autoRefreshToggle");
  const lastUpdatedEl = document.getElementById("lastUpdatedLabel");
  const busCountEl = document.getElementById("activeBusCountBadge");
  const selectedDetailsEl = document.getElementById("selectedBusDetails");

  // Initialize Leaflet Map centered on Andhra Pradesh transit corridors
  const map = L.map("busMap").setView([15.55, 80.85], 7);

  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: "&copy; OpenStreetMap contributors",
  }).addTo(map);

  const markersLayer = L.layerGroup().addTo(map);
  const routeLineLayer = L.layerGroup().addTo(map);

  let currentBuses = [];
  let selectedBusId = null;
  let refreshTimer = null;

  function escapeHtml(value) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") || "" : "";
  }

  function statusBadgeClass(status) {
    const s = (status || "").toLowerCase();
    if (s.includes("delay")) return "bg-danger-subtle text-danger border border-danger-subtle";
    if (s.includes("approach") || s.includes("arrived")) {
      return "bg-info-subtle text-info-emphasis border border-info-subtle";
    }
    return "bg-success-subtle text-success border border-success-subtle";
  }

  function markerPinClass(status) {
    const s = (status || "").toLowerCase();
    if (s.includes("delay")) return "bus-pin-marker delayed";
    if (s.includes("approach")) return "bus-pin-marker approaching";
    return "bus-pin-marker";
  }

  function createBusIcon(status) {
    return L.divIcon({
      className: "",
      html: `<div class="${markerPinClass(status)}"><i class="bi bi-bus-front-fill"></i></div>`,
      iconSize: [34, 34],
      iconAnchor: [17, 17],
      popupAnchor: [0, -16],
    });
  }

  function drawRoutePolyline(bus) {
    routeLineLayer.clearLayers();
    if (!bus || !Array.isArray(bus.waypoints) || bus.waypoints.length < 2) return;

    const coords = bus.waypoints.map((wp) => [wp.lat, wp.lng]);
    L.polyline(coords, {
      color: "#1d4ed8",
      weight: 4,
      opacity: 0.75,
      dashArray: "8, 6",
    }).addTo(routeLineLayer);

    bus.waypoints.forEach((wp) => {
      L.circleMarker([wp.lat, wp.lng], {
        radius: 5,
        color: "#1e3a8a",
        fillColor: "#ffffff",
        fillOpacity: 1,
        weight: 2,
      })
        .bindTooltip(wp.name, { direction: "top" })
        .addTo(routeLineLayer);
    });
  }

  function renderSelectedDetails(bus) {
    if (!selectedDetailsEl) return;
    if (!bus) {
      selectedDetailsEl.innerHTML =
        '<div class="text-muted small">Click any bus card or map pin to view route path, demo GPS coordinates, and send an SNS alert.</div>';
      return;
    }

    const stopsText = Array.isArray(bus.stops) && bus.stops.length
      ? bus.stops.map((s) => escapeHtml(s)).join(" &rarr; ")
      : `${escapeHtml(bus.starting_point || bus.current_location)} &rarr; ${escapeHtml(bus.destination)}`;

    selectedDetailsEl.innerHTML = `
      <div class="d-flex flex-wrap justify-content-between align-items-start gap-3">
        <div>
          <div class="d-flex flex-wrap align-items-center gap-2 mb-1">
            <span class="badge bg-primary">${escapeHtml(bus.route_id || "Direct")}</span>
            <h6 class="mb-0 fw-bold">${escapeHtml(bus.bus_number)} &bull; ${escapeHtml(bus.bus_name || "")}</h6>
            <span class="badge bg-light text-dark border">${escapeHtml(bus.bus_type || "Express")}</span>
            <span class="badge ${statusBadgeClass(bus.status)}">${escapeHtml(bus.status)}</span>
            <span class="badge ${bus.gps_active === false ? "bg-secondary-subtle text-secondary" : "bg-primary-subtle text-primary"}">
              ${bus.gps_active === false ? "GPS Paused" : "Simulated GPS Active"}
            </span>
          </div>
          <div class="small text-muted mb-2">${escapeHtml(bus.route_name || bus.route_id || "")}</div>
          <div class="row g-2 small">
            <div class="col-sm-6">
              <strong>Current Stop (Demo):</strong> ${escapeHtml(bus.current_location)}
            </div>
            <div class="col-sm-6">
              <strong>Destination:</strong> ${escapeHtml(bus.destination)}
            </div>
            <div class="col-sm-6">
              <strong>Estimated Arrival:</strong> <span class="text-primary fw-semibold">${escapeHtml(bus.eta || "N/A")}</span>
            </div>
            <div class="col-sm-6">
              <strong>Demo GPS:</strong> ${Number(bus.latitude).toFixed(4)}, ${Number(bus.longitude).toFixed(4)}
            </div>
            <div class="col-12 text-muted">
              <strong>Assigned Stops:</strong> ${stopsText}
            </div>
          </div>
        </div>
        <div class="d-flex flex-column gap-2">
          <button type="button" class="btn btn-sm btn-cb-primary" id="sendSnsBusAlertBtn" data-bus-id="${escapeHtml(bus.bus_id)}">
            <i class="bi bi-bell-fill me-1"></i>Send SNS Bus Alert
          </button>
          <span class="text-muted" style="font-size:0.75rem;">Updated: ${escapeHtml(bus.updated_at)}</span>
        </div>
      </div>
      <div id="snsAlertFeedback" class="mt-2 small"></div>
    `;

    const alertBtn = document.getElementById("sendSnsBusAlertBtn");
    if (alertBtn) {
      alertBtn.addEventListener("click", () => sendBusAlert(bus.bus_id));
    }
  }

  async function sendBusAlert(busId) {
    const feedback = document.getElementById("snsAlertFeedback");
    const btn = document.getElementById("sendSnsBusAlertBtn");
    if (btn) btn.disabled = true;
    if (feedback) {
      feedback.innerHTML = '<span class="text-primary">Sending notification...</span>';
    }

    try {
      const resp = await fetch("/api/buses/notify", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": getCsrfToken(),
        },
        body: JSON.stringify({ bus_id: busId }),
      });
      const data = await resp.json();
      if (resp.ok && data.notification) {
        feedback.innerHTML = `<div class="alert alert-info py-2 px-3 mb-0">${data.notification.message}</div>`;
      } else {
        feedback.innerHTML = `<div class="alert alert-danger py-2 px-3 mb-0">${data.error || "Unable to send SNS alert."}</div>`;
      }
    } catch (err) {
      if (feedback) {
        feedback.innerHTML = `<div class="alert alert-danger py-2 px-3 mb-0">Network error while sending alert.</div>`;
      }
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function selectBus(bus, panMap = true) {
    selectedBusId = bus.bus_id;
    drawRoutePolyline(bus);
    renderSelectedDetails(bus);
    renderBusList(currentBuses);
    if (panMap) {
      if (Array.isArray(bus.waypoints) && bus.waypoints.length > 1) {
        const bounds = L.latLngBounds(bus.waypoints.map((wp) => [wp.lat, wp.lng]));
        map.fitBounds(bounds, { padding: [36, 36], maxZoom: 11, animate: true });
      } else {
        map.setView([bus.latitude, bus.longitude], 11, { animate: true });
      }
    }
  }

  function renderBusList(buses) {
    if (!busListEl) return;
    if (!buses.length) {
      busListEl.innerHTML = `
        <div class="text-center py-4 text-muted">
          <i class="bi bi-search fs-3 d-block mb-2"></i>
          No buses match your search criteria.
        </div>`;
      return;
    }

    busListEl.innerHTML = buses
      .map(
        (bus) => `
      <div class="bus-item-card mb-2 ${bus.bus_id === selectedBusId ? "selected" : ""}" data-bus-id="${escapeHtml(bus.bus_id)}">
        <div class="d-flex justify-content-between align-items-center mb-1">
          <span class="fw-bold text-primary">${escapeHtml(bus.bus_number)}</span>
          <span class="badge ${statusBadgeClass(bus.status)}">${escapeHtml(bus.status)}</span>
        </div>
        <div class="small fw-semibold mb-1">${escapeHtml(bus.bus_name || "")} &bull; ${escapeHtml(bus.bus_type || "")}</div>
        <div class="small text-muted">
          <i class="bi bi-signpost-2 me-1 text-primary"></i>${escapeHtml(bus.route_id || "Direct")} &bull; ETA ${escapeHtml(bus.eta || "N/A")}
        </div>
        <div class="small text-muted">
          <i class="bi bi-geo-alt-fill text-primary me-1"></i>${escapeHtml(bus.current_location)}
        </div>
        <div class="small text-muted">
          <i class="bi bi-flag-fill text-secondary me-1"></i>To: ${escapeHtml(bus.destination)}
        </div>
      </div>`
      )
      .join("");

    busListEl.querySelectorAll(".bus-item-card").forEach((card) => {
      card.addEventListener("click", () => {
        const found = buses.find((b) => b.bus_id === card.dataset.busId);
        if (found) selectBus(found, true);
      });
    });
  }

  function renderMarkers(buses) {
    markersLayer.clearLayers();
    buses.forEach((bus) => {
      const marker = L.marker([bus.latitude, bus.longitude], {
        icon: createBusIcon(bus.status),
      });
      marker.bindPopup(`
        <div style="min-width:190px;">
          <div class="fw-bold text-primary">${escapeHtml(bus.bus_number)} (${escapeHtml(bus.route_id || "Direct")})</div>
          <div class="small"><strong>Name:</strong> ${escapeHtml(bus.bus_name || "")} (${escapeHtml(bus.bus_type || "")})</div>
          <div class="small"><strong>Stop:</strong> ${escapeHtml(bus.current_location)}</div>
          <div class="small"><strong>Destination:</strong> ${escapeHtml(bus.destination)}</div>
          <div class="small"><strong>Status:</strong> ${escapeHtml(bus.status)}</div>
          <div class="small"><strong>ETA:</strong> ${escapeHtml(bus.eta || "N/A")}</div>
          <div class="text-muted mt-1" style="font-size:11px;">Simulated Demo GPS Position</div>
        </div>
      `);
      marker.on("click", () => selectBus(bus, false));
      marker.addTo(markersLayer);
    });
  }

  async function fetchBuses(simulateStep = true) {
    const query = searchInput ? searchInput.value.trim() : "";
    const routeId = routeSelect ? routeSelect.value.trim() : "";
    const params = new URLSearchParams();
    params.set("simulate", simulateStep ? "1" : "0");
    if (query) params.set("q", query);
    if (routeId) params.set("route_id", routeId);

    if (refreshBtn) {
      refreshBtn.disabled = true;
      refreshBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Refreshing...';
    }

    try {
      const resp = await fetch(`/api/buses?${params.toString()}`);
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "Failed to fetch buses");

      currentBuses = data.buses || [];
      if (busCountEl) busCountEl.textContent = `${currentBuses.length} Buses`;
      if (lastUpdatedEl) lastUpdatedEl.textContent = `Updated: ${data.timestamp}`;

      renderMarkers(currentBuses);
      renderBusList(currentBuses);

      if (selectedBusId) {
        const updatedSelected = currentBuses.find((b) => b.bus_id === selectedBusId);
        if (updatedSelected) {
          drawRoutePolyline(updatedSelected);
          renderSelectedDetails(updatedSelected);
        }
      } else if (currentBuses.length > 0) {
        selectBus(currentBuses[0], false);
      }
    } catch (err) {
      if (busListEl) {
        busListEl.innerHTML = `<div class="alert alert-danger small">${err.message}</div>`;
      }
    } finally {
      if (refreshBtn) {
        refreshBtn.disabled = false;
        refreshBtn.innerHTML = '<i class="bi bi-arrow-clockwise me-1"></i>Refresh Location';
      }
    }
  }

  function startAutoRefresh() {
    stopAutoRefresh();
    refreshTimer = setInterval(() => {
      if (!autoRefreshToggle || autoRefreshToggle.checked) {
        fetchBuses(true);
      }
    }, 10000);
  }

  function stopAutoRefresh() {
    if (refreshTimer) {
      clearInterval(refreshTimer);
      refreshTimer = null;
    }
  }

  if (refreshBtn) {
    refreshBtn.addEventListener("click", () => fetchBuses(true));
  }
  if (searchInput) {
    searchInput.addEventListener("input", () => fetchBuses(false));
  }
  if (routeSelect) {
    routeSelect.addEventListener("change", () => fetchBuses(false));
  }

  // Check URL ?route_id= pre-filter if navigated from Routes page
  const urlParams = new URLSearchParams(window.location.search);
  const initialRoute = urlParams.get("route_id");
  if (initialRoute && routeSelect) {
    routeSelect.value = initialRoute;
  }

  fetchBuses(false);
  startAutoRefresh();
})();
