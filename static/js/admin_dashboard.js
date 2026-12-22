/* Admin dashboard charts - data from /api/admin/analytics (computed from the database). */
(async function () {
  if (!window.Chart) return;
  const BRAND = "#E8552B", GREEN = "#1F7A4F", INK = "#2A1A12", MUTED = "#8A7466", GRID = "#F3E6D8";
  const PALETTE = ["#E8552B", "#1F7A4F", "#2F80ED", "#F4B23E", "#8E6CE0", "#38A9D6", "#E5484D", "#3BAA7E", "#A93619"];
  const STATUS_COLORS = ["#F5C451", "#2F80ED", "#F08A3C", "#8E6CE0", "#38A9D6", GREEN, "#E5484D"];
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  Chart.defaults.font.family = "Inter, system-ui, sans-serif";
  Chart.defaults.font.size = 12;
  Chart.defaults.color = MUTED;
  Chart.defaults.animation = reduce ? false : { duration: 700, easing: "easeOutQuart" };
  Object.assign(Chart.defaults.plugins.tooltip, {
    backgroundColor: INK, titleColor: "#fff", bodyColor: "#E9E2D8", padding: 10, cornerRadius: 10,
    titleFont: { weight: "600" }, displayColors: true, boxPadding: 4, usePointStyle: true,
  });
  Object.assign(Chart.defaults.plugins.legend.labels, { usePointStyle: true, pointStyle: "circle", boxWidth: 8, boxHeight: 8, padding: 14 });

  const rupee = (v) => "₹" + Number(v).toLocaleString("en-IN");
  const rupeeShort = (v) => (Math.abs(v) >= 1000 ? "₹" + (v / 1000).toLocaleString("en-IN", { maximumFractionDigits: 1 }) + "k" : "₹" + v);

  function vGradient(ctx, from, to) {
    const { chart } = ctx;
    const area = chart.chartArea;
    if (!area) return from;
    const g = chart.ctx.createLinearGradient(0, area.bottom, 0, area.top);
    g.addColorStop(0, from); g.addColorStop(1, to);
    return g;
  }

  let data;
  try { data = (await DT.api("/api/admin/analytics")).charts; } catch (e) { DT.toast(e.message, "danger"); return; }

  const axis = {
    x: { grid: { display: false }, border: { display: false }, ticks: { maxRotation: 0, autoSkipPadding: 12 } },
    y: { beginAtZero: true, grid: { color: GRID }, border: { display: false } },
  };

  const rev = new Chart(document.getElementById("revChart"), {
    type: "bar",
    data: { labels: data.daily.labels, datasets: [{ label: "Revenue", data: data.daily.values,
      backgroundColor: (c) => vGradient(c, "rgba(255,138,61,.55)", "#E8552B"), hoverBackgroundColor: "#CC4420",
      borderRadius: 8, borderSkipped: false, maxBarThickness: 34 }] },
    options: { maintainAspectRatio: false, plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => " " + rupee(c.parsed.y) } } },
      scales: { ...axis, y: { ...axis.y, ticks: { callback: rupeeShort } } } },
  });
  document.querySelectorAll("[data-rev]").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll("[data-rev]").forEach((x) => x.classList.toggle("active", x === b));
    const d = data[b.dataset.rev];
    rev.data.labels = d.labels; rev.data.datasets[0].data = d.values; rev.update();
  }));

  const doughnutOpts = (fmt) => ({
    maintainAspectRatio: false, cutout: "70%",
    plugins: { legend: { position: "bottom" }, tooltip: { callbacks: { label: (c) => ` ${c.label}: ${fmt(c.parsed)}` } } },
  });
  new Chart(document.getElementById("statusChart"), {
    type: "doughnut",
    data: { labels: data.status.labels, datasets: [{ data: data.status.values, backgroundColor: STATUS_COLORS, borderColor: "#fff", borderWidth: 3, hoverOffset: 6 }] },
    options: doughnutOpts((v) => `${v} orders`),
  });
  new Chart(document.getElementById("popChart"), {
    type: "bar",
    data: { labels: data.popular.labels, datasets: [{ label: "Quantity sold", data: data.popular.values,
      backgroundColor: (c) => { const a = c.chart.chartArea; if (!a) return GREEN; const g = c.chart.ctx.createLinearGradient(a.left, 0, a.right, 0); g.addColorStop(0, "#3BAA7E"); g.addColorStop(1, GREEN); return g; },
      borderRadius: 6, borderSkipped: false, maxBarThickness: 18 }] },
    options: { indexAxis: "y", maintainAspectRatio: false, plugins: { legend: { display: false } },
      scales: { x: { beginAtZero: true, grid: { color: GRID }, border: { display: false } }, y: { grid: { display: false }, border: { display: false }, ticks: { color: "#3B342C" } } } },
  });
  new Chart(document.getElementById("catChart"), {
    type: "doughnut",
    data: { labels: data.category.labels, datasets: [{ data: data.category.values, backgroundColor: PALETTE, borderColor: "#fff", borderWidth: 3, hoverOffset: 6 }] },
    options: doughnutOpts(rupee),
  });
  new Chart(document.getElementById("growthChart"), {
    data: { labels: data.growth.labels, datasets: [
      { type: "line", label: "Total customers", data: data.growth.cumulative, borderColor: GREEN, borderWidth: 2.5, tension: .35, pointRadius: 3,
        pointBackgroundColor: "#fff", pointBorderWidth: 2, fill: true, backgroundColor: (c) => vGradient(c, "rgba(31,122,79,0)", "rgba(31,122,79,.18)"), order: 1 },
      { type: "bar", label: "New customers", data: data.growth.new, backgroundColor: "#F5C451", borderRadius: 6, borderSkipped: false, maxBarThickness: 22, order: 2 },
    ] },
    options: { maintainAspectRatio: false, interaction: { mode: "index", intersect: false }, plugins: { legend: { position: "bottom" } },
      scales: { ...axis, y: { ...axis.y, ticks: { precision: 0 } } } },
  });
})();
