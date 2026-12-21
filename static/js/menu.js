/* Live menu search & filters via /api/menu */
(function () {
  const form = document.getElementById("menuFilters");
  const grid = document.getElementById("menuGrid");
  if (!form || !grid) return;
  const empty = document.getElementById("menuEmpty");
  const loading = document.getElementById("menuLoading");
  const count = document.getElementById("resultCount");
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function card(i) {
    const portions = i.portions.length > 1
      ? `<select class="form-select form-select-sm" data-portion aria-label="Portion size for ${esc(i.name)}" ${i.available ? "" : "disabled"}>${i.portions.map((p) =>
          `<option value="${esc(p.name)}" ${p.name === "Regular" ? "selected" : ""}>${esc(p.name)} · ${DT.inr(p.price)}</option>`).join("")}</select>`
      : `<span class="price fs-5">${DT.inr(i.price)}</span>`;
    return `<div class="col-6 col-md-4 col-lg-3"><div class="card food-card lift ${i.available ? "" : "unavailable"}" style="animation:fadeUp .35s both">
      <div class="thumb"><img src="/static/${esc(i.image || "images/placeholder.svg")}" alt="${esc(i.name)}" loading="lazy">
        <span class="tag">${esc(i.category)}</span>${i.popularity > 40 ? '<span class="tag tag-right text-brand"><i class="fa-solid fa-fire"></i> Popular</span>' : ""}
        ${i.available ? "" : '<span class="unavailable-badge">Unavailable</span>'}</div>
      <div class="body"><div class="d-flex align-items-start gap-2"><span class="veg-dot ${i.is_veg ? "" : "nonveg"}"></span><h3 class="title">${esc(i.name)}</h3></div>
        <p class="desc">${esc(i.description)}</p>
        <div class="meta mb-2"><span><i class="fa-regular fa-clock"></i> ${i.prep_time} min</span>${i.portion_size ? `<span><i class="fa-solid fa-scale-balanced"></i> ${esc(i.portion_size)}</span>` : ""}</div>
        <div class="foot d-flex align-items-center justify-content-between gap-2 mt-auto" data-quick-add data-id="${i.id}">
          ${portions}
          <button class="btn btn-primary btn-sm px-3" data-quick-add-btn aria-label="Add ${esc(i.name)} to cart" ${i.available ? "" : "disabled"}><i class="fa-solid fa-plus"></i> Add</button>
        </div></div></div></div>`;
  }

  let timer, seq = 0;
  async function refresh() {
    const params = new URLSearchParams(new FormData(form));
    for (const [k, v] of [...params.entries()]) if (!v) params.delete(k);
    history.replaceState(null, "", "?" + params.toString());
    const my = ++seq;
    loading.classList.remove("d-none");
    grid.classList.add("is-loading");
    try {
      const data = await DT.api("/api/menu?" + params.toString());
      if (my !== seq) return;
      grid.innerHTML = data.items.map(card).join("");
      empty.classList.toggle("d-none", data.items.length > 0);
      count.textContent = `${data.items.length} items`;
    } catch (e) { DT.toast(e.message, "danger"); }
    finally { if (my === seq) { loading.classList.add("d-none"); grid.classList.remove("is-loading"); } }
  }
  form.addEventListener("submit", (e) => { e.preventDefault(); refresh(); });
  form.addEventListener("change", (e) => {
    if (e.target.name === "category") syncPills();
    refresh();
  });

  // Category pills mirror the Category <select> (the select stays the source of truth)
  const catSelect = form.querySelector('[name="category"]');
  const pills = document.querySelectorAll("[data-cat]");
  function syncPills() { pills.forEach((p) => p.classList.toggle("active", p.dataset.cat === (catSelect?.value || ""))); }
  pills.forEach((p) => p.addEventListener("click", () => {
    if (!catSelect) return;
    catSelect.value = p.dataset.cat;
    syncPills();
    p.scrollIntoView({ behavior: "smooth", inline: "center", block: "nearest" });
    refresh();
  }));
  form.querySelector("#q").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(refresh, 300); });
})();
