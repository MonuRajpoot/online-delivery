/* Shared helpers: CSRF-aware fetch, toasts, confirm dialogs, cart badge, money formatting. */
(function () {
  const CSRF = document.querySelector('meta[name="csrf-token"]')?.content || "";

  async function api(url, { method = "GET", body } = {}) {
    const opts = { method, headers: { Accept: "application/json", "X-CSRFToken": CSRF }, credentials: "same-origin" };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    let res;
    try {
      res = await fetch(url, opts);
    } catch (e) {
      throw new Error("Network error - please check your connection.");
    }
    let data;
    try { data = await res.json(); } catch (e) { data = { ok: false, error: "Unexpected server response." }; }
    if (res.status === 401) {
      window.location.href = "/login?next=" + encodeURIComponent(location.pathname + location.search);
      throw new Error("Please log in to continue.");
    }
    if (!res.ok || data.ok === false) throw new Error(data.error || "Something went wrong.");
    return data;
  }

  // Money: work in integer paise on the client, display with Indian grouping.
  function toPaise(v) {
    const s = String(v ?? "0");
    const neg = s.trim().startsWith("-");
    const [w, f = ""] = s.replace("-", "").split(".");
    const p = parseInt(w || "0", 10) * 100 + parseInt((f + "00").slice(0, 2), 10);
    return neg ? -p : p;
  }
  function inr(v, fromPaise = false) {
    const paise = fromPaise ? v : toPaise(v);
    const rupees = paise / 100;
    const opts = paise % 100 === 0 ? { maximumFractionDigits: 0 } : { minimumFractionDigits: 2, maximumFractionDigits: 2 };
    return "₹" + rupees.toLocaleString("en-IN", opts);
  }

  function toast(message, type = "success") {
    const area = document.getElementById("toastArea");
    if (!area) return alert(message);
    const icons = { success: "fa-check", danger: "fa-circle-exclamation", warning: "fa-bell", info: "fa-circle-info" };
    if (!icons[type]) type = "info";
    const delay = type === "danger" ? 6000 : 3500;
    const el = document.createElement("div");
    el.className = `toast dt-toast t-${type}`;
    el.setAttribute("role", type === "danger" ? "alert" : "status");
    el.style.setProperty("--t", delay + "ms");
    el.innerHTML = `<div class="d-flex align-items-center"><div class="toast-body flex-fill"><span class="t-ico"><i class="fa-solid ${icons[type]}"></i></span><span class="t-msg"></span></div>
      <button type="button" class="btn-close me-3" data-bs-dismiss="toast" aria-label="Close"></button></div><div class="t-bar"></div>`;
    el.querySelector(".t-msg").textContent = message;
    area.appendChild(el);
    const t = new bootstrap.Toast(el, { delay });
    el.addEventListener("hidden.bs.toast", () => el.remove());
    t.show();
  }

  function setCartCount(n) {
    document.querySelectorAll("[data-cart-count]").forEach((el) => {
      const changed = String(el.textContent).trim() !== String(n);
      el.textContent = n;
      el.classList.toggle("hidden", !n);
      if (changed && n) { el.classList.remove("bump"); void el.offsetWidth; el.classList.add("bump"); }
    });
  }

  // Brief "Added ✓" confirmation on an add-to-cart button (runs after withLoading restores it)
  function flashAdded(btn) {
    if (!btn) return;
    const html = btn.innerHTML;
    btn.classList.add("added");
    btn.innerHTML = '<i class="fa-solid fa-check"></i> Added';
    setTimeout(() => { btn.classList.remove("added"); btn.innerHTML = html; }, 1300);
  }

  async function withLoading(btn, fn) {
    if (!btn) return fn();
    const html = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = `<span class="spinner-border spinner-inline me-1" role="status" aria-hidden="true"></span>${btn.dataset.loading || "Please wait"}`;
    try { return await fn(); } finally { btn.disabled = false; btn.innerHTML = html; }
  }

  // Bootstrap-modal confirmation dialog
  function confirmDialog(message, { okText = "Yes, continue", danger = false } = {}) {
    return new Promise((resolve) => {
      const modalEl = document.getElementById("confirmModal");
      if (!modalEl) return resolve(window.confirm(message));
      modalEl.querySelector(".modal-body p").textContent = message;
      const ok = modalEl.querySelector("[data-ok]");
      ok.textContent = okText;
      ok.className = "btn " + (danger ? "btn-danger" : "btn-primary");
      const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
      let answered = false;
      const onOk = () => { answered = true; modal.hide(); resolve(true); };
      ok.addEventListener("click", onOk, { once: true });
      modalEl.addEventListener("hidden.bs.modal", () => { ok.removeEventListener("click", onOk); if (!answered) resolve(false); }, { once: true });
      modal.show();
    });
  }

  // <form data-confirm="..."> => confirm before submit
  document.addEventListener("submit", async (e) => {
    const form = e.target;
    if (!form.matches("form[data-confirm]") || form.dataset.confirmed) return;
    e.preventDefault();
    const ok = await confirmDialog(form.dataset.confirm, { danger: form.dataset.danger === "1", okText: form.dataset.ok || "Yes, continue" });
    if (ok) { form.dataset.confirmed = "1"; form.requestSubmit ? form.requestSubmit(e.submitter) : form.submit(); }
  });

  // Prevent double submits on normal forms
  document.addEventListener("submit", (e) => {
    const form = e.target;
    if (form.matches("form[data-confirm]") && !form.dataset.confirmed) return;
    const btn = e.submitter;
    if (btn && !form.dataset.noLock && !e.defaultPrevented) {
      setTimeout(() => { btn.disabled = true; }, 0);
      setTimeout(() => { btn.disabled = false; }, 8000);
    }
  });

  // Quick add to cart: <button data-add-lines='[...]'>
  document.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-add-lines]");
    if (!btn) return;
    e.preventDefault();
    let lines;
    try { lines = JSON.parse(btn.dataset.addLines); } catch (err) { return; }
    const meta = btn.dataset.meta ? JSON.parse(btn.dataset.meta) : {};
    let ok = false;
    await withLoading(btn, async () => {
      try {
        const data = await api("/api/cart/add", { method: "POST", body: { lines, ...meta } });
        setCartCount(data.cart_count);
        toast(data.message || "Added to cart");
        ok = true;
      } catch (err) { toast(err.message, "danger"); }
    });
    if (ok) { flyToCart(btn); flashAdded(btn); }
  });

  // Food card "Add" button (reads selected portion)
  document.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-quick-add-btn]");
    if (!btn) return;
    e.preventDefault();
    const box = btn.closest("[data-quick-add]");
    const portion = box.querySelector("[data-portion]")?.value || "Regular";
    let ok = false;
    await withLoading(btn, async () => {
      try {
        const data = await api("/api/cart/add", { method: "POST", body: { lines: [{ kind: "item", food_item_id: Number(box.dataset.id), portion, quantity: 1 }] } });
        setCartCount(data.cart_count);
        toast(data.message || "Added to cart");
        ok = true;
      } catch (err) { toast(err.message, "danger"); }
    });
    if (ok) { flyToCart(btn); flashAdded(btn); }
  });

  // Notification badge polling (logged-in users)
  const bell = document.querySelector("[data-notif-count]");
  if (bell) {
    setInterval(async () => {
      try {
        const d = await api("/api/notifications/count");
        bell.textContent = d.count;
        bell.classList.toggle("hidden", !d.count);
      } catch (e) { /* ignore */ }
    }, 30000);
  }

  // Admin sidebar toggle (button opens/closes, backdrop closes)
  document.addEventListener("click", (e) => {
    const sb = document.querySelector(".admin-sidebar");
    if (!sb) return;
    if (e.target.closest("[data-sidebar-toggle]")) sb.classList.toggle("open");
    else if (e.target.closest(".sidebar-backdrop")) sb.classList.remove("open");
  });

  // Navbar elevation once the page scrolls
  const nav = document.querySelector(".site-nav");
  if (nav) {
    const onScroll = () => nav.classList.toggle("scrolled", window.scrollY > 8);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
  }

  // Scroll-reveal: cards fade/slide in as they enter the viewport. Only elements present at load are
  // enhanced (content rendered later by JS is never hidden), and reduced-motion users see everything at once.
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if ("IntersectionObserver" in window && !reduceMotion) {
    const AUTO = ".food-card, .card-soft.lift, .stat-card, .chart-card, .table-card, .section-title, .special-banner";
    const targets = [...document.querySelectorAll(`.reveal, main ${AUTO.split(", ").join(", main ")}`)]
      .filter((el) => !el.closest("[data-no-reveal]"));
    if (targets.length) {
      document.documentElement.classList.add("js-reveal");
      const siblingsIndex = new Map();
      targets.forEach((el) => {
        el.classList.add("reveal");
        const parent = el.parentElement?.parentElement || el.parentElement;
        const i = siblingsIndex.get(parent) || 0;
        siblingsIndex.set(parent, i + 1);
        if (!el.style.getPropertyValue("--d")) el.style.setProperty("--d", `${Math.min(i, 6) * 60}ms`);
      });
      const io = new IntersectionObserver((entries) => {
        entries.forEach((en) => { if (en.isIntersecting) { en.target.classList.add("in"); io.unobserve(en.target); } });
      }, { rootMargin: "0px 0px -6% 0px", threshold: 0.05 });
      targets.forEach((el) => io.observe(el));
      // Safety net: never leave anything hidden (e.g. print, very tall elements)
      setTimeout(() => targets.forEach((el) => { const r = el.getBoundingClientRect(); if (r.top < innerHeight) el.classList.add("in"); }), 1200);
      window.addEventListener("beforeprint", () => targets.forEach((el) => el.classList.add("in")));
    }
  }

  // ------------------------------------------------------------------ micro-interactions
  const canHover = window.matchMedia("(hover: hover) and (pointer: fine)").matches;

  // Add-to-cart: a small dot flies from the button to whichever cart icon is visible
  function flyToCart(fromEl) {
    if (reduceMotion || !fromEl || !fromEl.getBoundingClientRect) return;
    const target = [...document.querySelectorAll("[data-cart-count]")].map((b) => b.parentElement)
      .find((el) => el && el.offsetParent !== null);
    if (!target) return;
    const a = fromEl.getBoundingClientRect(), b = target.getBoundingClientRect();
    if (!a.width) return;
    const dot = document.createElement("div");
    dot.className = "fly-dot";
    dot.innerHTML = '<i class="fa-solid fa-plus"></i>';
    const x0 = a.left + a.width / 2 - 11, y0 = a.top + a.height / 2 - 11;
    const x1 = b.left + b.width / 2 - 11, y1 = b.top + b.height / 2 - 11;
    dot.style.left = x0 + "px"; dot.style.top = y0 + "px";
    document.body.appendChild(dot);
    const dx = x1 - x0, dy = y1 - y0;
    dot.animate([
      { transform: "translate(0,0) scale(1)", opacity: 1 },
      { transform: `translate(${dx * .5}px, ${dy * .5 - 120}px) scale(1.15)`, opacity: 1, offset: .5 },
      { transform: `translate(${dx}px, ${dy}px) scale(.4)`, opacity: .3 },
    ], { duration: 750, easing: "cubic-bezier(.5,0,.3,1)" }).onfinish = () => {
      dot.remove();
      target.animate([{ transform: "scale(1)" }, { transform: "scale(1.18)" }, { transform: "scale(1)" }], { duration: 380, easing: "ease-out" });
    };
  }
  document.addEventListener("dt:added", (e) => flyToCart(e.detail));

  // Ripple on buttons, chips and pills
  document.addEventListener("pointerdown", (e) => {
    const el = e.target.closest(".btn, .chip, .cat-pill");
    if (!el || el.disabled || reduceMotion) return;
    const r = el.getBoundingClientRect();
    const size = Math.max(r.width, r.height);
    const s = document.createElement("span");
    s.className = "ripple";
    s.style.cssText = `width:${size}px;height:${size}px;left:${e.clientX - r.left - size / 2}px;top:${e.clientY - r.top - size / 2}px`;
    el.appendChild(s);
    setTimeout(() => s.remove(), 650);
  });

  // Cursor-following glow on cards
  if (canHover && !reduceMotion) {
    const SPOT = ".food-card, .card-soft.lift, .rec-card, .cat-tile, .usual-card, .suggestion";
    document.querySelectorAll(SPOT).forEach((el) => el.classList.add("spot"));
    new MutationObserver(() => document.querySelectorAll(SPOT).forEach((el) => el.classList.add("spot")))
      .observe(document.body, { childList: true, subtree: true });
    document.addEventListener("pointermove", (e) => {
      const card = e.target.closest?.(".spot");
      if (!card) return;
      const r = card.getBoundingClientRect();
      card.style.setProperty("--mx", `${e.clientX - r.left}px`);
      card.style.setProperty("--my", `${e.clientY - r.top}px`);
    }, { passive: true });

    // Hero parallax: layers marked data-depth drift gently with the pointer
    const pr = document.querySelector("[data-parallax-root]");
    if (pr) {
      const layers = pr.querySelectorAll("[data-depth]");
      let raf;
      pr.addEventListener("pointermove", (e) => {
        cancelAnimationFrame(raf);
        raf = requestAnimationFrame(() => {
          const r = pr.getBoundingClientRect();
          const nx = (e.clientX - r.left) / r.width - .5, ny = (e.clientY - r.top) / r.height - .5;
          layers.forEach((l) => { const d = Number(l.dataset.depth) || 10; l.style.setProperty("--px", `${(-nx * d).toFixed(1)}px`); l.style.setProperty("--py", `${(-ny * d).toFixed(1)}px`); });
        });
      });
      pr.addEventListener("pointerleave", () => layers.forEach((l) => { l.style.setProperty("--px", "0px"); l.style.setProperty("--py", "0px"); }));
    }
  }

  // Count-up numbers (real values rendered by the server; JS only animates from 0)
  const counters = document.querySelectorAll("[data-countup]");
  if (counters.length && "IntersectionObserver" in window && !reduceMotion) {
    const run = (el) => {
      const end = Number(el.dataset.countup);
      if (!Number.isFinite(end) || end <= 0) return;
      const t0 = performance.now(), dur = 900 + Math.min(end, 200) * 3;
      const step = (t) => {
        const p = Math.min((t - t0) / dur, 1);
        el.textContent = Math.round(end * (1 - Math.pow(1 - p, 3))).toLocaleString("en-IN");
        if (p < 1) requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    };
    const co = new IntersectionObserver((ents) => ents.forEach((en) => { if (en.isIntersecting) { run(en.target); co.unobserve(en.target); } }), { threshold: .6 });
    counters.forEach((el) => co.observe(el));
  }

  // Scroll progress, back-to-top, and a loading bar while the next page is fetched
  const prog = document.querySelector(".page-progress");
  const toTop = document.querySelector("[data-to-top]");
  const onScrollUI = () => {
    const h = document.documentElement.scrollHeight - innerHeight;
    if (prog && !prog.classList.contains("loading")) prog.style.setProperty("--scroll", h > 0 ? `${(scrollY / h) * 100}%` : "0%");
    toTop?.classList.toggle("show", scrollY > 700);
  };
  window.addEventListener("scroll", onScrollUI, { passive: true });
  onScrollUI();
  toTop?.addEventListener("click", () => window.scrollTo({ top: 0, behavior: reduceMotion ? "auto" : "smooth" }));
  const startLoading = () => { if (prog) { prog.style.setProperty("--scroll", "0%"); void prog.offsetWidth; prog.classList.add("loading"); } };
  document.addEventListener("click", (e) => {
    const a = e.target.closest("a[href]");
    if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    if (a.target && a.target !== "_self" || a.hasAttribute("download") || a.dataset.bsToggle) return;
    const url = new URL(a.href, location.href);
    if (url.origin !== location.origin || (url.pathname === location.pathname && url.search === location.search)) return;
    if (/\.(csv|pdf|png|jpe?g|svg)$/i.test(url.pathname) || url.pathname.includes("/export")) return;
    startLoading();
  });
  document.addEventListener("submit", (e) => { setTimeout(() => { if (!e.defaultPrevented && e.target.method?.toLowerCase() !== "dialog") startLoading(); }, 0); });
  window.addEventListener("pageshow", () => { prog?.classList.remove("loading"); onScrollUI(); });

  window.DT = { api, toast, inr, toPaise, setCartCount, withLoading, confirmDialog, flyToCart };
})();
