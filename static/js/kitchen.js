/* Kitchen board - polls /kitchen/orders every 10 seconds. */
(function () {
  const cols = { new: document.querySelector('[data-col="new"]'), cooking: document.querySelector('[data-col="cooking"]'), ready: document.querySelector('[data-col="ready"]') };
  if (!cols.new) return;
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const seen = new Set();
  let first = true;

  function colFor(o) {
    if (o.status === "placed") return "new";
    if (o.status === "accepted" || o.status === "preparing") return "cooking";
    return "ready";
  }

  function card(o) {
    const late = o.minutes_left < 0 && o.status !== "out_for_delivery";
    const fresh = !first && !seen.has(o.id);
    const btnClass = { accepted: "btn-primary", preparing: "btn-warning", ready: "btn-success", out_for_delivery: "btn-success", delivered: "btn-success" };
    return `<div class="k-card st-${o.status} ${late ? "late" : ""} ${fresh ? "fresh" : ""}">
      <div class="d-flex justify-content-between align-items-start gap-2">
        <div class="min-w-0"><div class="k-no">${esc(o.number)}</div><div class="small text-muted text-truncate">${esc(o.customer)} · ${esc(o.phone)}</div></div>
        <span class="status status-${o.status}">${esc(o.status_label)}</span>
      </div>
      <div class="small mt-1 d-flex flex-wrap gap-2">
        <span class="badge ${o.fulfilment === "delivery" ? "text-bg-info" : "text-bg-secondary"}">${o.fulfilment === "delivery" ? "Delivery" : "Takeaway"}</span>
        ${o.is_subscription ? '<span class="badge text-bg-success">Subscription</span>' : ""}
        ${o.is_today ? "" : `<span class="badge text-bg-dark">${esc(o.scheduled_date)}</span>`}
      </div>
      <ul class="items">${o.items.map((i) => `<li><span class="q">${i.qty}×</span><span>${esc(i.name)}${i.portion ? ` <span class="badge text-bg-light">${esc(i.portion)}</span>` : ""}
        ${i.components.length ? `<div class="small text-muted">${i.components.map(esc).join(", ")}</div>` : ""}</span></li>`).join("")}</ul>
      ${o.notes ? `<div class="k-note mb-2"><i class="fa-solid fa-note-sticky me-1"></i>${esc(o.notes)}</div>` : ""}
      <div class="small text-muted mb-2"><i class="fa-regular fa-clock me-1"></i>Ordered ${esc(o.created)} · <strong class="${late ? "text-danger" : ""}">Due ${esc(o.required_by)}</strong>
        ${o.is_today ? `(${o.minutes_left >= 0 ? o.minutes_left + " min left" : -o.minutes_left + " min late"})` : ""}<br>${esc(o.slot)}</div>
      ${o.fulfilment === "delivery" ? `<div class="small mb-2"><i class="fa-solid fa-location-dot me-1"></i>${esc(o.address)}${o.rider ? ` · <i class="fa-solid fa-motorcycle"></i> ${esc(o.rider)}` : ""}</div>` : ""}
      <div class="d-grid gap-1">${o.actions.map((a) => `<button class="btn ${btnClass[a.status] || "btn-primary"}" data-order="${o.id}" data-status="${a.status}">${esc(a.label)}</button>`).join("")}</div>
    </div>`;
  }

  function render(data) {
    const groups = { new: [], cooking: [], ready: [] };
    data.orders.forEach((o) => groups[colFor(o)].push(o));
    let hasNew = false;
    Object.entries(groups).forEach(([k, list]) => {
      cols[k].innerHTML = list.map(card).join("") || '<div class="text-center text-muted small py-5"><i class="fa-regular fa-face-smile d-block fs-3 mb-2 opacity-50"></i>No orders here</div>';
      document.querySelector(`[data-count="${k}"]`).textContent = list.length;
    });
    data.orders.forEach((o) => { if (!seen.has(o.id)) { if (!first) hasNew = true; seen.add(o.id); } });
    if (hasNew) DT.toast("New order received!", "warning");
    Object.entries(data.stats).forEach(([k, v]) => { const el = document.querySelector(`[data-stat="${k}"]`); if (el) el.textContent = v; });
    document.getElementById("kUpdated").textContent = data.stats.updated;
    document.getElementById("kSubPending").textContent = data.stats.subscription_pending;
    document.getElementById("prepList").innerHTML = data.prep.length
      ? data.prep.map(([n, p, q]) => `<tr><td>${esc(n)}</td><td class="small">${esc(p)}</td><td class="text-end fw-bold">${q}</td></tr>`).join("")
      : '<tr><td colspan="3" class="text-muted small">Nothing pending 🎉</td></tr>';
    first = false;
  }

  async function load() {
    try { render(await DT.api("/kitchen/orders")); } catch (e) { DT.toast(e.message, "danger"); }
  }

  document.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-order][data-status]");
    if (!btn) return;
    await DT.withLoading(btn, async () => {
      try {
        const d = await DT.api(`/kitchen/orders/${btn.dataset.order}/status`, { method: "POST", body: { status: btn.dataset.status } });
        DT.toast(d.message);
        await load();
      } catch (err) { DT.toast(err.message, "danger"); }
    });
  });

  load();
  setInterval(load, 10000);
})();
