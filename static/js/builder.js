/* Build Your Own Tiffin - interactive builder with budget mode.
   Client totals use integer paise for instant feedback; the authoritative total
   comes from the server (/api/quote) and is shown as "verified". */
(function () {
  const B = window.BUILDER;
  if (!B) return;
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const items = new Map();       // id -> item dict
  B.categories.forEach((c) => c.items.forEach((i) => items.set(i.id, { ...i, cat: c.slug })));
  const state = { sel: new Map(), budget: null, portionChoice: new Map() }; // sel key "id|portion" -> qty

  const priceOf = (item, portion) => {
    const p = item.portions.find((x) => x.name === portion) || item.portions.find((x) => x.name === "Regular") || item.portions[0];
    return p ? DT.toPaise(p.price) : DT.toPaise(item.price);
  };
  const keyOf = (id, portion) => `${id}|${portion}`;
  const qtyFor = (id) => [...state.sel.entries()].filter(([k]) => k.startsWith(id + "|")).reduce((a, [, q]) => a + q, 0);

  // ---------------------------------------------------------------- render menu
  function renderMenu() {
    $("#catPills").innerHTML = B.categories.map((c, idx) =>
      `<a class="cat-pill ${idx === 0 ? "active" : ""}" href="#cat-${c.slug}" data-cat="${c.slug}"><i class="fa-solid ${esc(c.icon)} me-1"></i>${esc(c.name)}<span class="count d-none" data-cat-count="${c.slug}"></span></a>`).join("");
    $("#builderItems").innerHTML = B.categories.map((c) => `
      <section id="cat-${c.slug}" class="mb-4" style="scroll-margin-top:140px">
        <h3 class="h5 fw-bold mb-2"><i class="fa-solid ${esc(c.icon)} text-brand me-2"></i>${esc(c.name)}</h3>
        <div class="row g-2">${c.items.map(itemRow).join("") || '<p class="text-muted small">No items right now.</p>'}</div>
      </section>`).join("");
  }

  function itemRow(i) {
    const portion = state.portionChoice.get(i.id) || "Regular";
    const q = state.sel.get(keyOf(i.id, portion)) || 0;
    const toggle = i.portions.length > 1
      ? `<div class="portion-toggle" role="group" aria-label="Portion">${i.portions.map((p) =>
          `<button type="button" class="${p.name === portion ? "active" : ""}" data-portion-btn="${i.id}" data-portion="${esc(p.name)}" ${i.available ? "" : "disabled"}>${esc(p.name)}</button>`).join("")}</div>` : "";
    return `<div class="col-md-6"><div class="item-row ${qtyFor(i.id) ? "selected" : ""} ${i.available ? "" : "unavailable"}" data-row="${i.id}">
      <img src="/static/${esc(i.image || "images/placeholder.svg")}" alt="${esc(i.name)}" loading="lazy">
      <div class="info">
        <div class="d-flex align-items-center gap-2"><span class="veg-dot ${i.is_veg ? "" : "nonveg"}"></span><p class="name text-truncate">${esc(i.name)}</p></div>
        <p class="d">${esc(i.description)}</p>
        <div class="meta"><span><i class="fa-regular fa-clock"></i> ${i.prep_time}m</span>${i.portion_size ? `<span>${esc(i.portion_size)}</span>` : ""}</div>
        ${toggle}
      </div>
      <div class="text-end">
        <div class="price mb-1">${DT.inr(priceOf(i, portion), true)}</div>
        ${i.available ? `<div class="qty qty-sm"><button type="button" data-dec="${i.id}" ${q ? "" : "disabled"} aria-label="Decrease">−</button><span class="val">${q}</span><button type="button" data-inc="${i.id}" aria-label="Increase">+</button></div>`
          : '<span class="badge text-bg-secondary">Unavailable</span>'}
      </div></div></div>`;
  }

  function refreshRow(id) {
    const row = document.querySelector(`[data-row="${id}"]`);
    if (row) row.parentElement.outerHTML = itemRow(items.get(id));
  }

  // ---------------------------------------------------------------- summary
  function lines() {
    return [...state.sel.entries()].filter(([, q]) => q > 0).map(([k, q]) => {
      const [id, portion] = k.split("|");
      return { kind: "item", food_item_id: Number(id), portion, quantity: q };
    });
  }

  function totalPaise() {
    return lines().reduce((a, l) => a + priceOf(items.get(l.food_item_id), l.portion) * l.quantity, 0);
  }

  let quoteTimer, quoteSeq = 0;
  function renderSummary() {
    const ls = lines();
    const box = $("#summaryLines");
    if (!ls.length) {
      box.innerHTML = '<div class="empty py-4"><div class="big">🍱</div><p class="small mb-0">Your tiffin is empty.<br>Add items from the left.</p></div>';
    } else {
      box.innerHTML = ls.map((l) => {
        const it = items.get(l.food_item_id);
        const pp = priceOf(it, l.portion);
        return `<div class="summary-line"><div><div class="fw-600">${esc(it.name)}${it.portions.length > 1 ? ` <span class="small text-muted">(${esc(l.portion)})</span>` : ""}</div>
          <div class="small text-muted">${l.quantity} × ${DT.inr(pp, true)}</div></div>
          <div class="d-flex align-items-center gap-2"><span class="fw-600">${DT.inr(pp * l.quantity, true)}</span>
          <button class="btn btn-sm btn-link text-danger p-0" data-remove="${l.food_item_id}|${esc(l.portion)}" aria-label="Remove"><i class="fa-solid fa-xmark"></i></button></div></div>`;
      }).join("");
    }
    const total = totalPaise();
    const count = ls.reduce((a, l) => a + l.quantity, 0);
    $("#totalVal").textContent = DT.inr(total, true);
    $("#mbTotal").textContent = DT.inr(total, true);
    $("#mbCount").textContent = count;
    $("#mobileBar").classList.toggle("d-none", !count);
    $("#addToCart").disabled = !count;
    $("#saveFav").disabled = !count;
    B.categories.forEach((c) => {
      const n = c.items.reduce((a, i) => a + qtyFor(i.id), 0);
      const el = document.querySelector(`[data-cat-count="${c.slug}"]`);
      if (el) { el.textContent = n; el.classList.toggle("d-none", !n); }
    });
    renderBudget(total);
    // server verification (debounced)
    $("#verified").innerHTML = count ? '<span class="text-muted"><span class="spinner-border spinner-inline"></span> verifying…</span>' : "";
    clearTimeout(quoteTimer);
    if (count) quoteTimer = setTimeout(verify, 350);
  }

  async function verify() {
    const my = ++quoteSeq;
    try {
      const d = await DT.api("/api/quote", { method: "POST", body: { lines: lines(), fulfilment_type: fulfil() } });
      if (my !== quoteSeq) return;
      const q = d.quote;
      if (q.errors.length) {
        $("#verified").innerHTML = `<span class="text-danger"><i class="fa-solid fa-triangle-exclamation"></i> ${esc(q.errors[0].error)}</span>`;
      } else {
        $("#verified").innerHTML = `<span class="text-green"><i class="fa-solid fa-circle-check"></i> Server-verified: ${DT.inr(q.subtotal)}</span>`;
        $("#totalVal").textContent = DT.inr(q.subtotal);
      }
    } catch (e) {
      if (my === quoteSeq) $("#verified").innerHTML = `<span class="text-danger small">${esc(e.message)}</span>`;
    }
  }

  function renderBudget(total) {
    const box = $("#budgetBox");
    if (state.budget == null) { box.classList.add("d-none"); $("#clearBudget").classList.add("d-none"); return; }
    box.classList.remove("d-none");
    $("#clearBudget").classList.remove("d-none");
    const b = state.budget;
    const remaining = b - total;
    $("#budgetVal").textContent = DT.inr(b, true);
    $("#remainingVal").textContent = remaining >= 0 ? `${DT.inr(remaining, true)} left` : `${DT.inr(-remaining, true)} over`;
    $("#remainingVal").className = remaining >= 0 ? "text-green" : "text-danger";
    const meter = $("#budgetMeter");
    meter.classList.toggle("over", remaining < 0);
    meter.firstElementChild.style.width = Math.min(100, b ? (total * 100) / b : 0) + "%";
    const warn = $("#budgetWarn");
    warn.classList.toggle("d-none", remaining >= 0);
    warn.querySelector("span").textContent = `Your selection is ${DT.inr(-remaining, true)} over your ${DT.inr(b, true)} budget.`;
  }

  function setQty(id, portion, qty) {
    qty = Math.max(0, Math.min(50, qty));
    const k = keyOf(id, portion);
    if (qty) state.sel.set(k, qty); else state.sel.delete(k);
    refreshRow(id);
    renderSummary();
  }

  // ---------------------------------------------------------------- budget suggestions
  async function suggest(amount) {
    const box = $("#suggestions");
    document.querySelectorAll("[data-budget]").forEach((c) => c.classList.toggle("active", Number(c.dataset.budget) === Number(amount)));
    box.innerHTML = '<div class="text-center py-3"><div class="spinner-border text-success"></div></div>';
    try {
      const d = await DT.api("/api/budget-suggestions?budget=" + encodeURIComponent(amount));
      state.budget = DT.toPaise(d.budget);
      renderSummary();
      if (d.suggestions.length) {
        box.innerHTML = `<div class="small fw-600 mb-2">Tiffins within ${DT.inr(d.budget)} <span class="fw-normal text-muted">(food total - delivery, if any, is added at checkout)</span> - tap to use, then customise freely:</div>
          <div class="row g-2">${d.suggestions.map((s, idx) => `
          <div class="col-sm-6 col-xl-3"><div class="suggestion">
            <div class="d-flex justify-content-between align-items-start gap-2"><span class="fw-bold">${esc(s.title)}</span><span class="badge rounded-pill flex-shrink-0 save-pill">${s.utilisation}% used</span></div>
            <ul>${s.items.map((i) => `<li><span>${i.quantity} × ${esc(i.name)}${i.portion && i.portion !== "Regular" ? ` <span class="text-muted">(${esc(i.portion)})</span>` : ""}</span><span>${DT.inr(i.line_total)}</span></li>`).join("")}</ul>
            <div class="d-flex justify-content-between fw-600 border-top pt-2"><span>Total ${DT.inr(s.total)}</span><span class="text-green">${DT.inr(s.remaining)} left</span></div>
            <button class="btn btn-success btn-sm mt-2" data-use="${idx}">Use this tiffin</button>
          </div></div>`).join("")}</div>`;
        box.querySelectorAll("[data-use]").forEach((btn) => btn.addEventListener("click", () => {
          const s = d.suggestions[Number(btn.dataset.use)];
          state.sel.clear();
          s.items.forEach((i) => { state.sel.set(keyOf(i.food_item_id, i.portion), i.quantity); state.portionChoice.set(i.food_item_id, i.portion); });
          renderMenu(); renderSummary();
          DT.toast(`${s.title} loaded - modify it as you like.`);
          if (window.innerWidth < 992) $("#summaryPanel").scrollIntoView({ behavior: "smooth" });
        }));
      } else {
        const a = d.alternative;
        box.innerHTML = `<div class="alert alert-warning rounded-4 border-0 mb-0"><i class="fa-solid fa-circle-info me-2"></i>${esc(a.message)}
          ${a.min_budget ? `<div class="mt-2"><button class="btn btn-sm btn-success" data-try="${esc(a.min_budget)}">Try ${DT.inr(a.min_budget)} budget</button></div>` : ""}
          ${a.affordable_items.length ? `<div class="small mt-2">Items within your budget: ${a.affordable_items.map((i) => `${esc(i.name)} (${DT.inr(i.unit_price)})`).join(", ")}</div>` : ""}</div>`;
        box.querySelector("[data-try]")?.addEventListener("click", (e) => suggest(Math.ceil(Number(e.target.dataset.try))));
      }
    } catch (e) {
      box.innerHTML = `<div class="alert alert-danger rounded-4 border-0 mb-0">${esc(e.message)}</div>`;
    }
  }

  // ---------------------------------------------------------------- misc helpers
  const fulfil = () => document.querySelector('input[name="fulfil"]:checked').value;

  function fillDates() {
    const sel = $("#dateSel");
    const base = new Date(B.today + "T00:00:00");
    for (let i = 1; i <= 3; i++) {
      const d = new Date(base); d.setDate(base.getDate() + i);
      const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
      sel.insertAdjacentHTML("beforeend", `<option value="${iso}">${i === 1 ? "Tomorrow" : d.toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" })}</option>`);
    }
  }

  function requireCustomer() {
    if (!B.loggedIn) {
      DT.toast("Please log in to continue.", "info");
      setTimeout(() => { window.location.href = "/login?next=" + encodeURIComponent("/build-tiffin"); }, 700);
      return false;
    }
    if (!B.isCustomer) { DT.toast("Staff accounts can't place orders. Log in as a customer.", "warning"); return false; }
    return true;
  }

  // ---------------------------------------------------------------- events
  document.addEventListener("click", (e) => {
    const inc = e.target.closest("[data-inc]"), dec = e.target.closest("[data-dec]");
    if (inc || dec) {
      const id = Number((inc || dec).dataset.inc || (inc || dec).dataset.dec);
      const portion = state.portionChoice.get(id) || "Regular";
      setQty(id, portion, (state.sel.get(keyOf(id, portion)) || 0) + (inc ? 1 : -1));
      return;
    }
    const pb = e.target.closest("[data-portion-btn]");
    if (pb) { const id = Number(pb.dataset.portionBtn); state.portionChoice.set(id, pb.dataset.portion); refreshRow(id); return; }
    const rm = e.target.closest("[data-remove]");
    if (rm) { const [id, portion] = rm.dataset.remove.split("|"); setQty(Number(id), portion, 0); return; }
    const chip = e.target.closest("[data-budget]");
    if (chip) { $("#customBudget").value = chip.dataset.budget; suggest(chip.dataset.budget); return; }
    const note = e.target.closest("[data-note]");
    if (note) { const t = $("#notes"); t.value = t.value ? (t.value.includes(note.dataset.note) ? t.value : t.value + ", " + note.dataset.note) : note.dataset.note; }
    const pill = e.target.closest("[data-cat]");
    if (pill) { document.querySelectorAll("[data-cat]").forEach((p) => p.classList.toggle("active", p === pill)); }
  });

  $("#applyBudget").addEventListener("click", () => {
    const v = $("#customBudget").value;
    if (!v || Number(v) < 10) return DT.toast("Enter a budget of at least ₹10.", "warning");
    suggest(v);
  });
  $("#customBudget").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("#applyBudget").click(); } });
  $("#clearBudget").addEventListener("click", () => { state.budget = null; $("#suggestions").innerHTML = ""; document.querySelectorAll("[data-budget]").forEach((c) => c.classList.remove("active")); renderSummary(); });
  $("#clearTiffin").addEventListener("click", () => { state.sel.clear(); renderMenu(); renderSummary(); });
  document.querySelectorAll('input[name="fulfil"]').forEach((r) => r.addEventListener("change", renderSummary));

  $("#addToCart").addEventListener("click", async (e) => {
    if (!requireCustomer()) return;
    if (state.budget != null && totalPaise() > state.budget) {
      const ok = await DT.confirmDialog("This tiffin is over your budget. Add it to the cart anyway?");
      if (!ok) return;
    }
    const btn = e.currentTarget;
    await DT.withLoading(btn, async () => {
      try {
        const d = await DT.api("/api/cart/add", { method: "POST", body: {
          lines: lines(), fulfilment_type: fulfil(), time_slot: $("#slotSel").value,
          scheduled_date: $("#dateSel").value, notes: $("#notes").value } });
        DT.setCartCount(d.cart_count);
        DT.flyToCart?.(btn);
        DT.toast(d.message);
        state.sel.clear(); renderMenu(); renderSummary();
        setTimeout(() => { window.location.href = "/cart"; }, 600);
      } catch (err) { DT.toast(err.message, "danger"); }
    });
  });

  const favModal = new bootstrap.Modal("#favModal");
  $("#saveFav").addEventListener("click", () => { if (requireCustomer()) { favModal.show(); setTimeout(() => $("#favName").focus(), 300); } });
  $("#favSave").addEventListener("click", async (e) => {
    const name = $("#favName").value.trim();
    if (name.length < 2) return DT.toast("Give your favourite a name.", "warning");
    await DT.withLoading(e.currentTarget, async () => {
      try {
        const d = await DT.api("/api/favorites", { method: "POST", body: { name, lines: lines(), notes: $("#notes").value } });
        favModal.hide(); $("#favName").value = "";
        DT.toast(d.message);
      } catch (err) { DT.toast(err.message, "danger"); }
    });
  });

  // ---------------------------------------------------------------- init
  (B.prefill || []).forEach((p) => {
    const it = items.get(p.food_item_id);
    if (it && it.available) state.sel.set(keyOf(p.food_item_id, p.portion || "Regular"), p.quantity);
  });
  fillDates();
  renderMenu();
  renderSummary();
  const urlBudget = new URLSearchParams(location.search).get("budget");
  if (urlBudget) { $("#customBudget").value = urlBudget; suggest(urlBudget); }
})();
