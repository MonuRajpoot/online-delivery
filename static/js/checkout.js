/* Checkout: toggle address fields and refresh the server-side price breakdown. */
(function () {
  const form = document.getElementById("checkoutForm");
  if (!form) return;
  const $ = (s) => document.querySelector(s);
  const val = (name) => form.querySelector(`[name="${name}"]:checked`)?.value || form.querySelector(`[name="${name}"]`)?.value;

  function toggle() {
    const ft = val("fulfilment_type");
    $("#deliveryFields").classList.toggle("d-none", ft !== "delivery");
    $("#takeawayInfo").classList.toggle("d-none", ft !== "takeaway");
    const addr = val("address_id");
    $("#newAddress").classList.toggle("d-none", ft !== "delivery" || (addr && addr !== "new"));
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
      $("#cSubtotal").textContent = DT.inr(q.subtotal);
      $("#cDiscount").textContent = "−" + DT.inr(q.discount);
      $("#cDelivery").textContent = body.fulfilment_type === "takeaway" ? "Free" : DT.inr(q.delivery_charge);
      $("#cEst").textContent = q.delivery_is_estimate && body.fulfilment_type === "delivery" ? "(enter pincode)" : "";
      $("#cTotal").textContent = DT.inr(q.total);
      const err = q.delivery_error || q.coupon_error || (q.errors[0] && q.errors[0].error) || "";
      $("#cError").textContent = err;
      $("#zoneInfo").innerHTML = body.fulfilment_type === "delivery" && !q.delivery_error && !q.delivery_is_estimate
        ? '<span class="text-green"><i class="fa-solid fa-circle-check"></i> We deliver here.</span>' : "";
    } catch (e) { $("#cError").textContent = e.message; }
  }
  form.addEventListener("change", (e) => { if (e.target.name !== "notes") refresh(); });
  $("#pincode")?.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(refresh, 400); });
  refresh();
})();
