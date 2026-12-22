/* Cart page interactions - every change goes to the server, which returns the new price breakdown. */
(function () {
  const root = document.getElementById("cartLines");
  if (!root) return;
  const $ = (s) => document.querySelector(s);

  function apply(data) {
    DT.setCartCount(data.cart_count);
    const q = data.quote;
    if (!q.lines.length && !q.errors.length) { location.reload(); return; }
    const byId = new Map(q.lines.map((l) => [String(l.cart_item_id), l]));
    document.querySelectorAll("[data-line]").forEach((row) => {
      const l = byId.get(row.dataset.line);
      if (!l && !q.errors.find((e) => String(e.cart_item_id) === row.dataset.line)) { row.remove(); return; }
      if (l) {
        row.querySelector(".val").textContent = l.quantity;
        row.querySelector("[data-line-total]").textContent = DT.inr(l.line_total);
      }
    });
    $("#sSubtotal").textContent = DT.inr(q.subtotal);
    $("#sDiscount").textContent = "−" + DT.inr(q.discount);
    $("#sCoupon").textContent = q.coupon ? `(${q.coupon})` : "";
    $("#sDelivery").textContent = DT.inr(q.delivery_charge);
    $("#sTotal").textContent = DT.inr(q.total);
    $("#sEst").textContent = data.fulfilment_type === "takeaway" ? "(takeaway)"
      : q.delivery_is_estimate ? "(estimate - exact at checkout)" : q.zone_name ? `(${q.zone_name})` : "";
    const gap = $("#sFreeGap");
    if (gap) {
      gap.classList.toggle("d-none", !q.free_delivery_gap);
      if (q.free_delivery_gap) gap.querySelector("[data-gap]").textContent = DT.inr(q.free_delivery_gap);
    }
    if (q.coupon_error) DT.toast(q.coupon_error, "warning");
  }

  // "Complete your meal" suggestions: add through the normal cart API, then reload so the bill,
  // suggestions and coupon hints are all recomputed by the server.
  document.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-cart-suggest]");
    if (!btn) return;
    await DT.withLoading(btn, async () => {
      try {
        await DT.api("/api/cart/add", { method: "POST", body: { lines: JSON.parse(btn.dataset.cartSuggest) } });
        location.reload();
      } catch (err) { DT.toast(err.message, "danger"); }
    });
  });

  root.addEventListener("click", async (e) => {
    const row = e.target.closest("[data-line]");
    if (!row) return;
    const id = row.dataset.line;
    const btnQ = e.target.closest("[data-q]");
    const del = e.target.closest("[data-del]");
    try {
      if (btnQ) {
        const next = Number(row.querySelector(".val").textContent) + Number(btnQ.dataset.q);
        if (next <= 0) {
          if (!(await DT.confirmDialog("Remove this item from your cart?", { okText: "Remove", danger: true }))) return;
          apply(await DT.api(`/api/cart/items/${id}`, { method: "DELETE" }));
        } else {
          apply(await DT.api(`/api/cart/items/${id}`, { method: "PATCH", body: { quantity: next } }));
        }
      } else if (del) {
        if (!(await DT.confirmDialog("Remove this item from your cart?", { okText: "Remove", danger: true }))) return;
        apply(await DT.api(`/api/cart/items/${id}`, { method: "DELETE" }));
        if (row.classList.contains("unavailable")) location.reload();
      }
    } catch (err) { DT.toast(err.message, "danger"); }
  });

  async function applyCoupon(code) {
    try {
      const d = await DT.api("/api/cart/coupon", { method: "POST", body: { code } });
      DT.toast(d.message);
      setTimeout(() => location.reload(), 500);
    } catch (err) { DT.toast(err.message, "danger"); }
  }
  $("#couponApply")?.addEventListener("click", () => applyCoupon($("#couponInput").value));
  $("#couponInput")?.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); applyCoupon($("#couponInput").value); } });
  document.querySelectorAll("[data-coupon]").forEach((b) => b.addEventListener("click", () => { $("#couponInput").value = b.dataset.coupon; applyCoupon(b.dataset.coupon); }));
  $("#couponRemove")?.addEventListener("click", async () => {
    try { await DT.api("/api/cart/coupon", { method: "DELETE" }); location.reload(); } catch (err) { DT.toast(err.message, "danger"); }
  });

  document.querySelectorAll('input[name="fulfil"]').forEach((r) => r.addEventListener("change", async () => {
    try { apply(await DT.api("/api/cart/meta", { method: "POST", body: { fulfilment_type: r.value } })); } catch (err) { DT.toast(err.message, "danger"); }
  }));
  let t;
  $("#cartNotes")?.addEventListener("input", (e) => {
    clearTimeout(t);
    t = setTimeout(async () => {
      try { await DT.api("/api/cart/meta", { method: "POST", body: { notes: e.target.value } }); } catch (err) { DT.toast(err.message, "danger"); }
    }, 600);
  });
})();
