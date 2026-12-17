/* Search, filter & fare calculator controller for Bus Routes Page */

document.addEventListener("DOMContentLoaded", () => {
  const searchInput = document.getElementById("routeSearchInput");
  const typeSelect = document.getElementById("routeTypeFilter");
  const cards = Array.from(document.querySelectorAll(".route-card-col"));
  const emptyState = document.getElementById("routesEmptyState");
  const countBadge = document.getElementById("routesVisibleCount");

  function applyFilter() {
    const query = (searchInput ? searchInput.value : "").trim().toLowerCase();
    const selectedType = (typeSelect ? typeSelect.value : "").trim().toLowerCase();

    let visibleCount = 0;
    cards.forEach((col) => {
      const searchText = (col.dataset.search || "").toLowerCase();
      const routeType = (col.dataset.type || "").toLowerCase();

      const matchesQuery = !query || searchText.includes(query);
      const matchesType = !selectedType || routeType === selectedType;

      if (matchesQuery && matchesType) {
        col.classList.remove("d-none");
        visibleCount += 1;
      } else {
        col.classList.add("d-none");
      }
    });

    if (countBadge) {
      countBadge.textContent = `${visibleCount} Route${visibleCount === 1 ? "" : "s"}`;
    }
    if (emptyState) {
      emptyState.classList.toggle("d-none", visibleCount > 0);
    }
  }

  if (cards.length) {
    if (searchInput) searchInput.addEventListener("input", applyFilter);
    if (typeSelect) typeSelect.addEventListener("change", applyFilter);
  }

  // User Ticket Fare Calculator
  const fareForm = document.getElementById("userFareCalcForm");
  const fareResultEl = document.getElementById("userFareResult");
  if (fareForm && fareResultEl) {
    fareForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const busType = document.getElementById("userFareBusType").value;
      const startStop = document.getElementById("userFareStart").value;
      const destStop = document.getElementById("userFareDest").value;

      const params = new URLSearchParams({
        bus_type: busType,
        starting_stop: startStop,
        destination_stop: destStop,
      });

      try {
        const resp = await fetch(`/api/fares/calculate?${params.toString()}`);
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error || "Unable to calculate fare.");

        fareResultEl.className = "alert alert-info border-0 mt-3 mb-0";
        fareResultEl.innerHTML = "";

        const wrap = document.createElement("div");
        wrap.className = "d-flex flex-wrap justify-content-between align-items-center gap-2";

        const info = document.createElement("div");
        const heading = document.createElement("div");
        heading.className = "fw-semibold";
        heading.textContent = `${data.bus_type}: ${data.starting_stop} -> ${data.destination_stop} (${data.distance_km} km)`;
        const sub = document.createElement("div");
        sub.className = "small text-muted";
        sub.textContent = data.formula || "";
        info.appendChild(heading);
        info.appendChild(sub);

        const cost = document.createElement("div");
        cost.className = "fs-5 fw-bold text-primary";
        cost.textContent = `INR ${Number(data.total_cost).toFixed(2)}`;

        wrap.appendChild(info);
        wrap.appendChild(cost);
        fareResultEl.appendChild(wrap);
      } catch (err) {
        fareResultEl.className = "alert alert-danger border-0 mt-3 mb-0";
        fareResultEl.textContent = err.message;
      }
    });
  }
});
