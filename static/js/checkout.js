/* Checkout: toggle address fields, refresh the server-side price breakdown and keep the time-slot list in
   step with the server's slot rules for the chosen date. The server re-validates everything on submit. */
(function () {
  const form = document.getElementById("checkoutForm");
  if (!form) return;
  const $ = (s) => document.querySelector(s);
  const val = (name) => form.querySelector(`[name="${name}"]:checked`)?.value || form.querySelector(`[name="${name}"]`)?.value;
  const slotSel = $("#time_slot");

  function toggle() {
    const ft = val("fulfilment_type");
    $("#deliveryFields").classList.toggle("d-none", ft !== "delivery");
    $("#takeawayInfo").classList.toggle("d-none", ft !== "takeaway");
    const addr = val("address_id");
    $("#newAddress").classList.toggle("d-none", ft !== "delivery" || (addr && addr !== "new"));
  }

  function applySlots(slots) {
    if (!slots || !slotSel) return;
    const okKeys = new Set(slots.filter((s) => s.ok).map((s) => s.key));
    [...slotSel.options].forEach((o) => {
      const s = slots.find((x) => x.key === o.value);
      if (!s) return;
      o.disabled = !s.ok;
      o.textContent = s.label + (s.ok ? "" : " - closed");
    });
    if (!okKeys.has(slotSel.value)) {
      const first = slots.find((s) => s.ok);
      if (first) {
        slotSel.value = first.key;
        DT.toast("That time slot is closed - we picked the next available one.", "warning");
      }
    }
    $("#slotHint").textContent = okKeys.size ? "Slots that are less than 30 minutes away are closed."
      : "No slots left on this date - please pick another day.";
  }

  function describeWhen() {
    const ft = val("fulfilment_type");
    const opt = slotSel?.selectedOptions[0];
    const d = $("#scheduled_date").value;
    if (!opt || !d || opt.disabled) { $("#cWhen").textContent = ""; return; }
    const day = new Date(d + "T00:00:00");
    const today = new Date(); today.setHours(0, 0, 0, 0);
    const diff = Math.round((day - today) / 86400000);
    const dayTxt = diff === 0 ? "today" : diff === 1 ? "tomorrow" : day.toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "short" });
    const slotTxt = opt.value === "ASAP" ? "as soon as possible (~45 min)" : opt.textContent.replace(/^(Lunch|Dinner) · /, "");
    $("#cWhen").innerHTML = `<i class="fa-regular fa-clock me-1"></i>${ft === "takeaway" ? "Pickup" : "Delivery"} ${dayTxt}, ${slotTxt}`;
  }

  let timer;
  async function refresh() {
    toggle();
    const addr = val("address_id");
    const body = {
      fulfilment_type: val("fulfilment_type"), address_id: addr,
      pincode: addr === "new" || !addr ? $("#pincode").value : null, scheduled_date: $("#scheduled_date").value,
    };
    try {
      const d = await DT.api("/api/checkout/quote", { method: "POST", body });
      const q = d.quote;
      applySlots(d.slots);
      $("#cSubtotal").textContent = DT.inr(q.subtotal);
      $("#cDiscount").textContent = "−" + DT.inr(q.discount);
      $("#cDelivery").textContent = body.fulfilment_type === "takeaway" ? "Free" : DT.inr(q.delivery_charge);
      $("#cEst").textContent = q.delivery_is_estimate && body.fulfilment_type === "delivery" ? "(enter pincode)" : "";
      $("#cTotal").textContent = DT.inr(q.total);
      $("#cBtnTotal").textContent = DT.inr(q.total);
      const gap = $("#cFreeGap");
      gap.classList.toggle("d-none", !q.free_delivery_gap || q.delivery_is_estimate);
      if (q.free_delivery_gap) gap.querySelector("[data-gap]").textContent = DT.inr(q.free_delivery_gap);
      const err = q.delivery_error || q.coupon_error || (q.errors[0] && q.errors[0].error) || "";
      $("#cError").textContent = err;
      $("#zoneInfo").innerHTML = body.fulfilment_type === "delivery" && !q.delivery_error && !q.delivery_is_estimate
        ? `<span class="text-green"><i class="fa-solid fa-circle-check"></i> We deliver here${q.zone_name ? " (" + q.zone_name.replace(/[<>&"]/g, "") + ")" : ""}.</span>` : "";
    } catch (e) { $("#cError").textContent = e.message; }
    describeWhen();
  }
  form.addEventListener("change", (e) => {
    if (e.target.name === "notes") return;
    if (e.target === slotSel) { describeWhen(); return; }
    refresh();
  });
  $("#pincode")?.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(refresh, 400); });
  refresh();
})();
