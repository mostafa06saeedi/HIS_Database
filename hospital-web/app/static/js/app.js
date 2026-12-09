// HIS web console - small helpers, no framework.
(function () {
  "use strict";

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  var html = document.documentElement;

  // theme toggle
  $$("[data-theme-toggle]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var next = html.getAttribute("data-theme") === "dark" ? "light" : "dark";
      html.setAttribute("data-theme", next);
      localStorage.setItem("his-theme", next);
      drawCharts();
    });
  });

  // sidebar on small screens
  var sidebar = $(".sidebar");
  $$("[data-menu]").forEach(function (btn) {
    btn.addEventListener("click", function (e) {
      e.stopPropagation();
      sidebar.classList.toggle("open");
    });
  });

  // user dropdown
  $$("[data-dropdown]").forEach(function (btn) {
    btn.addEventListener("click", function (e) {
      e.stopPropagation();
      btn.parentNode.classList.toggle("open");
    });
  });
  document.addEventListener("click", function (e) {
    $$(".dropdown.open").forEach(function (d) { if (!d.contains(e.target)) d.classList.remove("open"); });
    if (sidebar && sidebar.classList.contains("open") && !sidebar.contains(e.target)) sidebar.classList.remove("open");
  });

  // close flash messages
  $$(".flash button").forEach(function (btn) {
    btn.addEventListener("click", function () { btn.parentNode.remove(); });
  });

  // confirm before destructive actions
  document.addEventListener("submit", function (e) {
    var msg = e.target.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) e.preventDefault();
  });

  // clickable table rows
  document.addEventListener("click", function (e) {
    var row = e.target.closest("tr[data-href]");
    if (!row || e.target.closest("a, button, form, input, select")) return;
    window.location = row.getAttribute("data-href");
  });

  // sortable tables
  $$("table[data-sortable]").forEach(function (table) {
    var body = table.tBodies[0];
    $$("th[data-sort]", table).forEach(function (th) {
      th.addEventListener("click", function () {
        var col = th.cellIndex;
        var dir = th.getAttribute("data-dir") === "asc" ? "desc" : "asc";
        $$("th[data-sort]", table).forEach(function (h) { h.removeAttribute("data-dir"); });
        th.setAttribute("data-dir", dir);
        var rows = Array.prototype.slice.call(body.rows);
        rows.sort(function (a, b) {
          var x = cellValue(a.cells[col]);
          var y = cellValue(b.cells[col]);
          if (x === y) return 0;
          return (x > y ? 1 : -1) * (dir === "asc" ? 1 : -1);
        });
        rows.forEach(function (r) { body.appendChild(r); });
      });
    });
  });
  function cellValue(cell) {
    if (!cell) return "";
    var v = cell.hasAttribute("data-value") ? cell.getAttribute("data-value") : cell.textContent.trim();
    var n = parseFloat(v.replace(/,/g, ""));
    return /^-?[\d.,]+$/.test(v) && !isNaN(n) ? n : v.toLowerCase();
  }

  // quick filter + csv export
  $$("[data-filter]").forEach(function (input) {
    var table = $(input.getAttribute("data-filter"));
    input.addEventListener("input", function () {
      var q = input.value.trim().toLowerCase();
      Array.prototype.forEach.call(table.tBodies[0].rows, function (r) {
        r.style.display = !q || r.textContent.toLowerCase().indexOf(q) !== -1 ? "" : "none";
      });
    });
  });
  $$("[data-csv]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var table = $(btn.getAttribute("data-csv"));
      var lines = Array.prototype.filter.call(table.rows, function (r) { return r.style.display !== "none"; })
        .map(function (r) {
          return Array.prototype.filter.call(r.cells, function (c) { return !c.classList.contains("actions"); })
            .map(function (c) { return '"' + c.innerText.replace(/\s+/g, " ").trim().replace(/"/g, '""') + '"'; })
            .join(",");
        });
      var link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob(["\ufeff" + lines.join("\n")], { type: "text/csv" }));
      link.download = (btn.getAttribute("data-name") || "export") + ".csv";
      link.click();
    });
  });

  // tabs (remembers the open tab in the url hash)
  $$("[data-tabs]").forEach(function (bar) {
    var tabs = $$(".tab", bar);
    function show(name) {
      tabs.forEach(function (t) { t.classList.toggle("active", t.getAttribute("data-tab") === name); });
      $$(".tab-panel", bar.parentNode).forEach(function (p) {
        p.classList.toggle("active", p.getAttribute("data-panel") === name);
      });
      drawCharts();
    }
    tabs.forEach(function (t) {
      t.addEventListener("click", function () {
        show(t.getAttribute("data-tab"));
        history.replaceState(null, "", "#" + t.getAttribute("data-tab"));
      });
    });
    var start = location.hash.slice(1);
    show(tabs.some(function (t) { return t.getAttribute("data-tab") === start; }) ? start : tabs[0].getAttribute("data-tab"));
  });

  // selects that reload the form (e.g. patient -> their encounters)
  $$("select[data-refresh]").forEach(function (select) {
    select.addEventListener("change", function () {
      var form = select.form;
      var flag = document.createElement("input");
      flag.type = "hidden";
      flag.name = "refresh";
      flag.value = "1";
      form.appendChild(flag);
      form.submit();
    });
  });

  // login page: fill in a demo account
  $$("[data-demo-user]").forEach(function (link) {
    link.addEventListener("click", function (e) {
      e.preventDefault();
      $("#username").value = link.getAttribute("data-demo-user");
      $("#password").value = link.getAttribute("data-demo-pass");
      $("#username").form.submit();
    });
  });

  // charts: Chart.js is only downloaded on pages that actually have a chart
  var chartCanvases = $$("canvas[data-chart]");
  var charts = [];
  var palette = { cyan: "--accent", info: "--info", good: "--ok", warn: "--warn", critical: "--bad", violet: "--purple", muted: "--gray" };
  function color(tone) {
    return getComputedStyle(html).getPropertyValue(palette[tone] || "--accent").trim();
  }
  function drawCharts() {
    if (!window.Chart || !chartCanvases.length) return;
    while (charts.length) charts.pop().destroy();
    var textColor = getComputedStyle(html).getPropertyValue("--muted").trim();
    var gridColor = getComputedStyle(html).getPropertyValue("--line").trim();
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    Chart.defaults.font.size = 12;
    Chart.defaults.color = textColor;
    chartCanvases.forEach(function (canvas) {
      if (!canvas.offsetParent) return;
      var spec = JSON.parse(canvas.getAttribute("data-chart"));
      var round = spec.type === "doughnut";
      var datasets = spec.datasets.map(function (ds, i) {
        var tone = ds.tone || ["cyan", "violet", "good", "warn", "critical", "muted"][i % 6];
        if (round) {
          return { data: ds.data, label: ds.label, borderWidth: 1,
            backgroundColor: ds.data.map(function (_, j) { return color((ds.tones || [])[j] || "muted"); }) };
        }
        var line = spec.type === "line";
        return {
          label: ds.label, data: ds.data, borderColor: color(tone), backgroundColor: color(tone),
          borderWidth: line ? (ds.dashed ? 1 : 2) : 0, borderDash: ds.dashed ? [5, 4] : undefined,
          pointRadius: line ? (ds.dashed || ds.data.length > 20 ? 0 : 2) : undefined,
          tension: 0.2, maxBarThickness: 28,
        };
      });
      charts.push(new Chart(canvas, {
        type: spec.type,
        data: { labels: spec.labels, datasets: datasets },
        options: {
          responsive: true, maintainAspectRatio: false, animation: false,
          indexAxis: spec.horizontal ? "y" : "x",
          interaction: { mode: round ? "nearest" : "index", intersect: false },
          plugins: { legend: { display: datasets.length > 1 || round, position: round ? "right" : "top", align: "start",
            labels: { boxWidth: 10, boxHeight: 10 } } },
          scales: round ? {} : {
            x: { stacked: !!spec.stacked, grid: { color: gridColor, display: !!spec.horizontal } },
            y: { stacked: !!spec.stacked, beginAtZero: spec.zero !== false, grid: { color: gridColor, display: !spec.horizontal } },
          },
        },
      }));
    });
  }
  if (chartCanvases.length) {
    var script = document.createElement("script");
    script.src = document.body.getAttribute("data-chartjs");
    script.onload = drawCharts;
    document.head.appendChild(script);
  }
})();
