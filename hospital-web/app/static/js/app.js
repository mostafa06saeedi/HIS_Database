/* =====================================================================
   HIS Ops Console — front-end behaviour (no framework, no build step)
   Theme · rail · clock · dropdowns · notifications · command palette ·
   toasts · confirm dialogs · tables · tabs · charts · ECG monitors ·
   live dashboard polling.
   ===================================================================== */
(function () {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const html = document.documentElement;
  const cssVar = (name) => getComputedStyle(html).getPropertyValue(name).trim();
  const escapeHtml = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const ICONS = {
    user: '<path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
    users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
    pill: '<path d="m10.5 20.5 10-10a4.95 4.95 0 1 0-7-7l-10 10a4.95 4.95 0 1 0 7 7Z"/><path d="m8.5 8.5 7 7"/>',
    cpu: '<rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M9 1v3M15 1v3M9 20v3M15 20v3M20 9h3M20 14h3M1 9h3M1 14h3"/>',
    arrow: '<path d="M5 12h14M12 5l7 7-7 7"/>',
    bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>',
    flask: '<path d="M9 3h6"/><path d="M10 3v6.5L4.5 19a1.5 1.5 0 0 0 1.3 2.2h12.4a1.5 1.5 0 0 0 1.3-2.2L14 9.5V3"/><path d="M7.5 15h9"/>',
    shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
    alert: '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4M12 17h.01"/>',
    info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
    x: '<path d="M18 6 6 18M6 6l12 12"/>',
    grid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/>',
  };
  const icon = (name, cls = "i") => `<svg class="${cls}" viewBox="0 0 24 24">${ICONS[name] || ICONS.arrow}</svg>`;

  /* ------------------------------------------------------------ theme */
  function setTheme(theme) {
    html.setAttribute("data-theme", theme);
    localStorage.setItem("his-theme", theme);
    renderCharts();
  }
  $$("[data-theme-toggle]").forEach((btn) =>
    btn.addEventListener("click", () => setTheme(html.getAttribute("data-theme") === "light" ? "dark" : "light"))
  );

  /* ------------------------------------------------------------- rail */
  const rail = $("#rail");
  const scrim = $(".rail-scrim");
  $$("[data-rail-toggle]").forEach((btn) =>
    btn.addEventListener("click", () => {
      html.classList.toggle("rail-collapsed");
      localStorage.setItem("his-rail", html.classList.contains("rail-collapsed") ? "collapsed" : "open");
      setTimeout(renderCharts, 320);
    })
  );
  $$("[data-rail-open]").forEach((btn) =>
    btn.addEventListener("click", () => {
      rail && rail.classList.add("open");
      scrim && scrim.classList.add("open");
    })
  );
  const closeRail = () => {
    rail && rail.classList.remove("open");
    scrim && scrim.classList.remove("open");
  };
  scrim && scrim.addEventListener("click", closeRail);

  /* ------------------------------------------------------------ clock */
  const clocks = $$("[data-clock]");
  function tick() {
    const now = new Date();
    const text = now.toLocaleDateString(undefined, { weekday: "short", day: "2-digit", month: "short" }) +
      " · " + now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    clocks.forEach((el) => (el.textContent = text));
  }
  if (clocks.length) {
    tick();
    setInterval(tick, 1000);
  }

  /* -------------------------------------------------------- dropdowns */
  function closeDropdowns(except) {
    $$(".dropdown.open").forEach((d) => d !== except && d.classList.remove("open"));
  }
  $$("[data-dropdown]").forEach((trigger) => {
    trigger.addEventListener("click", (event) => {
      event.stopPropagation();
      const box = trigger.closest(".dropdown");
      const opening = !box.classList.contains("open");
      closeDropdowns(box);
      box.classList.toggle("open", opening);
      if (opening && box.hasAttribute("data-notifications")) loadNotifications(box);
    });
  });
  document.addEventListener("click", (event) => {
    if (!event.target.closest(".menu")) closeDropdowns();
  });

  /* ---------------------------------------------------- notifications */
  const notifBox = $("[data-notifications]");
  function severityTone(severity) {
    return { Critical: "critical", Moderate: "warn", Normal: "good" }[severity] || "info";
  }
  function loadNotifications(box) {
    const list = $(".notif-list", box);
    fetch(box.dataset.url, { headers: { Accept: "application/json" } })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (!data) return;
        updateBellCount(data.total);
        if (!data.items.length) {
          list.innerHTML = '<div class="palette-empty">All clear — no open alerts.</div>';
          return;
        }
        list.innerHTML = data.items
          .map((item) => {
            const tone = severityTone(item.severity);
            const ic = item.kind === "lab" ? "flask" : item.kind === "safety" ? "shield" : "bell";
            return `<a class="notif-item" href="${item.url}">
              <span class="feed-icon t-${tone}">${icon(ic)}</span>
              <span class="grow"><span class="t">${escapeHtml(item.title)}</span><br>
              <span class="m">${escapeHtml(item.meta)} · ${escapeHtml(item.when)}</span></span>
              <span class="pill pill-${tone}">${escapeHtml(item.severity)}</span></a>`;
          })
          .join("");
      })
      .catch(() => {
        list.innerHTML = '<div class="palette-empty">Could not load notifications.</div>';
      });
  }
  function updateBellCount(total) {
    const badge = $("[data-bell-count]");
    if (!badge) return;
    badge.textContent = total > 99 ? "99+" : total;
    badge.classList.toggle("hidden", !total);
  }
  if (notifBox) {
    setInterval(() => {
      fetch(notifBox.dataset.url, { headers: { Accept: "application/json" } })
        .then((r) => (r.ok ? r.json() : null))
        .then((data) => data && updateBellCount(data.total))
        .catch(() => {});
    }, 60000);
  }

  /* --------------------------------------------------------- toasts */
  const toastStack = $(".toast-stack");
  const TOAST_ICON = { success: "check", error: "alert", warning: "alert", info: "info", message: "info" };
  function toast(message, category = "success") {
    if (!toastStack) return;
    const kind = category === "message" ? "info" : category;
    const el = document.createElement("div");
    el.className = `toast toast-${kind}`;
    el.setAttribute("role", kind === "error" ? "alert" : "status");
    el.innerHTML = `<span class="toast-icon">${icon(TOAST_ICON[kind] || "info")}</span>
      <div class="toast-msg">${escapeHtml(message)}</div>
      <button class="toast-close" aria-label="Dismiss">${icon("x", "i i-sm")}</button>
      <span class="toast-bar"></span>`;
    const remove = () => {
      el.classList.add("leaving");
      setTimeout(() => el.remove(), 280);
    };
    el.querySelector(".toast-close").addEventListener("click", remove);
    toastStack.appendChild(el);
    setTimeout(remove, kind === "error" ? 9000 : 5600);
  }
  window.hisToast = toast;
  $$("[data-flash]").forEach((node, index) => {
    setTimeout(() => toast(node.dataset.message, node.dataset.flash), index * 140);
  });

  /* ----------------------------------------------------- confirmation */
  const confirmModal = $("#confirm-modal");
  let pendingForm = null;
  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!form.matches("[data-confirm]") || form.dataset.confirmed === "1" || !confirmModal) return;
    event.preventDefault();
    pendingForm = form;
    $("[data-confirm-text]", confirmModal).textContent = form.dataset.confirm;
    const okButton = $("[data-confirm-ok]", confirmModal);
    okButton.textContent = form.dataset.confirmLabel || "Confirm";
    okButton.className = "btn " + (form.dataset.confirmTone === "danger" ? "btn-danger" : "");
    confirmModal.classList.add("open");
    okButton.focus();
  }, true);
  if (confirmModal) {
    $("[data-confirm-ok]", confirmModal).addEventListener("click", () => {
      if (!pendingForm) return;
      pendingForm.dataset.confirmed = "1";
      confirmModal.classList.remove("open");
      if (pendingForm.requestSubmit) pendingForm.requestSubmit();
      else pendingForm.submit();
    });
    $$("[data-confirm-cancel]", confirmModal).forEach((b) =>
      b.addEventListener("click", () => confirmModal.classList.remove("open"))
    );
    confirmModal.addEventListener("click", (e) => e.target === confirmModal && confirmModal.classList.remove("open"));
  }

  /* -------------------------------------------------- command palette */
  const palette = $("#palette");
  const paletteInput = palette && $("input", palette);
  const paletteResults = palette && $(".palette-results", palette);
  let paletteItems = [];
  let paletteIndex = 0;
  let searchTimer = null;
  const pageCommands = $$(".rail-link").map((a) => ({
    title: a.querySelector("span") ? a.querySelector("span").textContent.trim() : a.title,
    meta: "Go to page",
    url: a.getAttribute("href"),
    icon: "grid",
  }));

  function renderPalette(groups) {
    paletteItems = [];
    let markup = "";
    groups.forEach((group) => {
      if (!group.items.length) return;
      markup += `<div class="palette-group">${escapeHtml(group.title)}</div>`;
      group.items.forEach((item) => {
        const idx = paletteItems.push(item) - 1;
        markup += `<a class="palette-item" href="${item.url}" data-index="${idx}">
          <span class="pi-icon">${icon(item.icon || "arrow")}</span>
          <span class="grow"><div class="pi-t">${escapeHtml(item.title)}</div><div class="pi-m">${escapeHtml(item.meta || "")}</div></span>
          ${icon("arrow", "i i-sm")}</a>`;
      });
    });
    paletteResults.innerHTML = markup || '<div class="palette-empty">No matches. Try a name, national ID, drug or MAC address.</div>';
    paletteIndex = 0;
    highlight();
  }
  function highlight() {
    $$(".palette-item", paletteResults).forEach((el, i) => el.classList.toggle("active", i === paletteIndex));
    const active = $(".palette-item.active", paletteResults);
    active && active.scrollIntoView({ block: "nearest" });
  }
  function filterCommands(term) {
    const q = term.toLowerCase();
    return pageCommands.filter((c) => c.title.toLowerCase().includes(q)).slice(0, 6);
  }
  function openPalette() {
    if (!palette) return;
    palette.classList.add("open");
    paletteInput.value = "";
    renderPalette([{ title: "Jump to", items: pageCommands.slice(0, 9) }]);
    setTimeout(() => paletteInput.focus(), 20);
  }
  function closePalette() {
    palette && palette.classList.remove("open");
  }
  if (palette) {
    $$("[data-palette-open]").forEach((b) => b.addEventListener("click", openPalette));
    palette.addEventListener("click", (e) => e.target === palette && closePalette());
    paletteInput.addEventListener("input", () => {
      const term = paletteInput.value.trim();
      clearTimeout(searchTimer);
      const commands = { title: "Pages", items: filterCommands(term) };
      if (term.length < 2) {
        renderPalette([term ? commands : { title: "Jump to", items: pageCommands.slice(0, 9) }]);
        return;
      }
      searchTimer = setTimeout(() => {
        fetch(palette.dataset.url + "?q=" + encodeURIComponent(term), { headers: { Accept: "application/json" } })
          .then((r) => (r.ok ? r.json() : { groups: [] }))
          .then((data) => renderPalette([...(data.groups || []), commands]))
          .catch(() => renderPalette([commands]));
      }, 160);
    });
    paletteInput.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        paletteIndex = Math.min(paletteIndex + 1, paletteItems.length - 1);
        highlight();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        paletteIndex = Math.max(paletteIndex - 1, 0);
        highlight();
      } else if (e.key === "Enter") {
        const item = paletteItems[paletteIndex];
        if (item) window.location = item.url;
        else if (paletteInput.value.trim()) window.location = palette.dataset.page + "?q=" + encodeURIComponent(paletteInput.value.trim());
      }
    });
  }
  document.addEventListener("keydown", (e) => {
    const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) || document.activeElement.isContentEditable;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      palette && palette.classList.contains("open") ? closePalette() : openPalette();
    } else if (e.key === "/" && !typing && palette) {
      e.preventDefault();
      openPalette();
    } else if (e.key === "Escape") {
      closePalette();
      closeDropdowns();
      closeRail();
      confirmModal && confirmModal.classList.remove("open");
    }
  });

  /* ------------------------------------------------------- row links */
  document.addEventListener("click", (e) => {
    const row = e.target.closest("tr[data-href]");
    if (!row || e.target.closest("a, button, form, input, select, label")) return;
    if (e.ctrlKey || e.metaKey) window.open(row.dataset.href, "_blank");
    else window.location = row.dataset.href;
  });

  /* ---------------------------------------------------------- tables */
  function cellValue(row, index) {
    const cell = row.children[index];
    if (!cell) return "";
    const raw = cell.dataset.value !== undefined ? cell.dataset.value : cell.textContent.trim();
    const number = parseFloat(String(raw).replace(/[, ]/g, ""));
    return raw !== "" && !isNaN(number) && /^[-\d.,\s]+$/.test(raw) ? number : String(raw).toLowerCase();
  }
  $$("table[data-enhance]").forEach((table) => {
    const tbody = table.tBodies[0];
    if (!tbody) return;
    $$("th[data-sort]", table).forEach((th) => {
      th.addEventListener("click", () => {
        const index = Array.from(th.parentNode.children).indexOf(th);
        const dir = th.dataset.dir === "asc" ? "desc" : "asc";
        $$("th[data-sort]", table).forEach((h) => delete h.dataset.dir);
        th.dataset.dir = dir;
        const rows = Array.from(tbody.rows);
        rows.sort((a, b) => {
          const x = cellValue(a, index);
          const y = cellValue(b, index);
          if (x < y) return dir === "asc" ? -1 : 1;
          if (x > y) return dir === "asc" ? 1 : -1;
          return 0;
        });
        rows.forEach((r) => tbody.appendChild(r));
      });
    });
  });
  $$("[data-table-filter]").forEach((input) => {
    const table = $(input.dataset.tableFilter);
    if (!table) return;
    input.addEventListener("input", () => {
      const q = input.value.trim().toLowerCase();
      Array.from(table.tBodies[0].rows).forEach((row) => {
        row.style.display = !q || row.textContent.toLowerCase().includes(q) ? "" : "none";
      });
    });
  });
  $$("[data-export]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const table = $(btn.dataset.export);
      if (!table) return;
      const rows = Array.from(table.rows).filter((r) => r.style.display !== "none");
      const csv = rows
        .map((r) =>
          Array.from(r.cells)
            .filter((c) => !c.classList.contains("actions"))
            .map((c) => '"' + c.innerText.replace(/\s+/g, " ").trim().replace(/"/g, '""') + '"')
            .join(",")
        )
        .join("\n");
      const blob = new Blob(["\ufeff" + csv], { type: "text/csv;charset=utf-8" });
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = (btn.dataset.filename || "export") + ".csv";
      link.click();
      URL.revokeObjectURL(link.href);
    });
  });

  /* ------------------------------------------------------------ tabs */
  $$("[data-tabs]").forEach((container) => {
    const tabs = $$(".tab[data-tab]", container);
    const scope = container.parentElement;
    function activate(name, updateHash) {
      tabs.forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
      $$(".tab-panel[data-panel]", scope).forEach((p) => p.classList.toggle("active", p.dataset.panel === name));
      if (updateHash) history.replaceState(null, "", "#" + name);
      setTimeout(renderCharts, 30);
    }
    tabs.forEach((t) => t.addEventListener("click", () => activate(t.dataset.tab, true)));
    const fromHash = location.hash.replace("#", "");
    if (fromHash && tabs.some((t) => t.dataset.tab === fromHash)) activate(fromHash, false);
    else if (tabs.length) activate(tabs[0].dataset.tab, false);
  });

  /* ---------------------------------------------- select auto-refresh */
  $$("select[data-refresh]").forEach((select) => {
    select.addEventListener("change", () => {
      const form = select.form;
      let flag = $("input[name=refresh]", form);
      if (!flag) {
        flag = document.createElement("input");
        flag.type = "hidden";
        flag.name = "refresh";
        form.appendChild(flag);
      }
      flag.value = "1";
      form.noValidate = true;
      form.submit();
    });
  });

  /* ------------------------------------------- login demo quick-fill */
  $$("[data-fill-user]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const user = $("#username");
      const pass = $("#password");
      if (user) user.value = btn.dataset.fillUser;
      if (pass) pass.value = btn.dataset.fillPass;
      const form = btn.closest("form") || (user && user.form);
      if (btn.hasAttribute("data-submit") && form) form.submit();
    });
  });
  $$("[data-toggle-password]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = $(btn.dataset.togglePassword);
      if (input) input.type = input.type === "password" ? "text" : "password";
    });
  });

  /* -------------------------------------------------------- count up */
  function countUp(el) {
    const target = parseFloat(el.dataset.count);
    if (isNaN(target)) return;
    const decimals = parseInt(el.dataset.decimals || "0", 10);
    const duration = 900;
    const start = performance.now();
    const format = (v) => v.toLocaleString(undefined, { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
    function frame(now) {
      const p = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - p, 3);
      el.textContent = format(target * eased);
      if (p < 1) requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
  }
  if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) $$("[data-count]").forEach(countUp);

  /* ---------------------------------------------------------- charts */
  const charts = [];
  const TONES = ["cyan", "violet", "good", "warn", "critical", "info", "muted"];
  function toneColor(tone, alpha) {
    const rgb = cssVar("--" + (tone || "cyan") + "-rgb") || "34, 211, 238";
    return alpha === undefined ? `rgb(${rgb})` : `rgba(${rgb}, ${alpha})`;
  }
  function buildChart(canvas) {
    if (typeof Chart === "undefined") return;
    let spec;
    try {
      spec = JSON.parse(canvas.dataset.chart);
    } catch (err) {
      return;
    }
    if (!canvas.offsetParent) return; // hidden tab — rendered when shown
    const text = cssVar("--text-dim");
    const grid = cssVar("--border");
    const isPie = spec.type === "doughnut" || spec.type === "pie";
    const ctx = canvas.getContext("2d");
    const datasets = (spec.datasets || []).map((ds, i) => {
      const tone = ds.tone || TONES[i % TONES.length];
      if (isPie) {
        const tones = ds.tones || TONES;
        return {
          label: ds.label,
          data: ds.data,
          backgroundColor: ds.data.map((_, j) => toneColor(tones[j % tones.length], 0.85)),
          borderColor: cssVar("--surface-solid"),
          borderWidth: 3,
          hoverOffset: 8,
        };
      }
      if (spec.type === "line") {
        const gradient = ctx.createLinearGradient(0, 0, 0, canvas.clientHeight || 260);
        gradient.addColorStop(0, toneColor(tone, 0.32));
        gradient.addColorStop(1, toneColor(tone, 0));
        return {
          label: ds.label,
          data: ds.data,
          borderColor: toneColor(tone),
          backgroundColor: ds.fill ? gradient : toneColor(tone, 0.2),
          fill: !!ds.fill,
          tension: 0.32,
          borderWidth: 2.4,
          pointRadius: 0,
          pointHoverRadius: 5,
          pointBackgroundColor: toneColor(tone),
        };
      }
      const bg = (spec.labels || []).map((_, j) =>
        spec.highlight !== undefined && j !== spec.highlight ? toneColor(tone, 0.45) : toneColor(tone, 0.85)
      );
      return {
        label: ds.label,
        data: ds.data,
        backgroundColor: spec.highlight !== undefined ? bg : toneColor(tone, 0.8),
        hoverBackgroundColor: toneColor(tone, 1),
        borderRadius: spec.stacked ? 4 : 8,
        borderSkipped: false,
        maxBarThickness: 34,
      };
    });
    const scaleBase = {
      grid: { color: grid, drawBorder: false },
      border: { display: false },
      ticks: { color: text, font: { family: "Inter", size: 11 } },
    };
    const options = {
      responsive: true,
      maintainAspectRatio: false,
      animation: { duration: 700, easing: "easeOutQuart" },
      interaction: { mode: isPie ? "nearest" : "index", intersect: false },
      indexAxis: spec.horizontal ? "y" : "x",
      plugins: {
        legend: {
          display: datasets.length > 1 || isPie,
          position: isPie ? "right" : "top",
          align: "end",
          labels: { color: text, usePointStyle: true, pointStyle: "circle", boxWidth: 8, boxHeight: 8, padding: 14, font: { family: "Inter", size: 11.5 } },
        },
        tooltip: {
          backgroundColor: cssVar("--surface-solid"),
          titleColor: cssVar("--text"),
          bodyColor: cssVar("--text-dim"),
          borderColor: cssVar("--border-strong"),
          borderWidth: 1,
          padding: 12,
          cornerRadius: 10,
          titleFont: { family: "Inter", weight: "600" },
          bodyFont: { family: "IBM Plex Mono" },
          boxPadding: 4,
        },
      },
      scales: isPie
        ? {}
        : {
            x: Object.assign({}, scaleBase, { stacked: !!spec.stacked, grid: { display: !!spec.horizontal, color: grid } }),
            y: Object.assign({}, scaleBase, { stacked: !!spec.stacked, beginAtZero: spec.zero !== false, grace: spec.zero === false ? "10%" : 0, grid: { display: !spec.horizontal, color: grid } }),
          },
      cutout: isPie ? "68%" : undefined,
    };
    const plugins = [];
    if (spec.band && spec.band.length === 2 && spec.band[0] !== null && spec.band[1] !== null) {
      plugins.push({
        id: "band",
        beforeDatasetsDraw(chart) {
          const { ctx: c, chartArea, scales } = chart;
          const top = scales.y.getPixelForValue(spec.band[1]);
          const bottom = scales.y.getPixelForValue(spec.band[0]);
          c.save();
          c.fillStyle = toneColor("good", 0.08);
          c.fillRect(chartArea.left, top, chartArea.right - chartArea.left, bottom - top);
          c.strokeStyle = toneColor("good", 0.35);
          c.setLineDash([4, 4]);
          [top, bottom].forEach((y) => {
            c.beginPath();
            c.moveTo(chartArea.left, y);
            c.lineTo(chartArea.right, y);
            c.stroke();
          });
          c.restore();
        },
      });
    }
    const fallback = canvas.parentElement.querySelector(".chart-fallback");
    fallback && fallback.remove();
    charts.push(new Chart(ctx, { type: spec.type === "doughnut" ? "doughnut" : spec.type, data: { labels: spec.labels, datasets }, options, plugins }));
  }
  function renderCharts() {
    while (charts.length) charts.pop().destroy();
    $$("canvas[data-chart]").forEach(buildChart);
  }
  window.addEventListener("load", renderCharts);

  /* ------------------------------------------------------ ECG monitors */
  function ecgSample(phase) {
    // a stylised PQRST complex over one beat (phase 0..1)
    const g = (x, mu, sigma, amp) => amp * Math.exp(-Math.pow((x - mu) / sigma, 2) / 2);
    return g(phase, 0.18, 0.025, 0.12) - g(phase, 0.285, 0.01, 0.16) + g(phase, 0.31, 0.012, 1.0) -
      g(phase, 0.335, 0.012, 0.25) + g(phase, 0.55, 0.045, 0.28);
  }
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  function startMonitor(canvas) {
    const ctx = canvas.getContext("2d");
    const ratio = window.devicePixelRatio || 1;
    const alarm = canvas.dataset.alarm === "1";
    const bpm = Math.max(40, Math.min(160, parseFloat(canvas.dataset.bpm) || 72));
    const color = alarm ? "#fb7185" : "#22d3ee";
    const speed = 70; // sweep speed in px per second, like a bedside monitor
    const offset = Math.random();
    let width = 0;
    let height = 0;
    let lastX = 0;
    let start = performance.now();
    const yAt = (seconds) => height * 0.62 - ecgSample((((seconds * bpm) / 60) + offset) % 1) * height * 0.5;
    function pen() {
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.8;
      ctx.lineJoin = "round";
      ctx.shadowColor = color;
      ctx.shadowBlur = 7;
    }
    function prime() {
      // draw a full trace straight away so a monitor never starts empty
      ctx.clearRect(0, 0, width, height);
      pen();
      ctx.beginPath();
      for (let px = 0; px <= width; px += 1) {
        const y = yAt(px / speed);
        if (px === 0) ctx.moveTo(px, y);
        else ctx.lineTo(px, y);
      }
      ctx.stroke();
    }
    function resize() {
      width = canvas.clientWidth;
      height = canvas.clientHeight;
      if (!width || !height) return;
      canvas.width = width * ratio;
      canvas.height = height * ratio;
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      prime();
      start = performance.now();
      lastX = 0;
    }
    resize();
    window.addEventListener("resize", resize);
    if (reducedMotion) return;
    function frame(now) {
      if (width && height) {
        const seconds = (now - start) / 1000;
        const sweep = Math.floor((seconds * speed) / width);
        const sweepStart = (sweep * width) / speed;
        const x = seconds * speed - sweep * width;
        if (x < lastX) lastX = 0;
        ctx.clearRect(x + 1, 0, 18, height); // the gap ahead of the beam
        pen();
        ctx.beginPath();
        ctx.moveTo(lastX, yAt(sweepStart + lastX / speed));
        for (let px = lastX + 1; px <= x; px += 1) ctx.lineTo(px, yAt(sweepStart + px / speed));
        ctx.stroke();
        lastX = Math.floor(x);
      }
      requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
  }
  $$("canvas[data-ecg]").forEach(startMonitor);

  /* ----------------------------------------------------- live polling */
  const liveRoot = $("[data-live-url]");
  if (liveRoot) {
    const pick = (obj, path) => path.split(".").reduce((o, k) => (o == null ? o : o[k]), obj);
    setInterval(() => {
      fetch(liveRoot.dataset.liveUrl, { headers: { Accept: "application/json" } })
        .then((r) => (r.ok ? r.json() : null))
        .then((data) => {
          if (!data) return;
          $$("[data-live]").forEach((el) => {
            const value = pick(data, el.dataset.live);
            if (value === undefined || value === null) return;
            if (String(el.textContent).replace(/,/g, "") !== String(value)) {
              el.textContent = Number(value).toLocaleString();
              el.animate([{ opacity: 0.3 }, { opacity: 1 }], { duration: 500 });
            }
          });
        })
        .catch(() => {});
    }, 30000);
  }

  /* ----------------------------------------------- live elapsed timers */
  const timers = $$("[data-since]");
  if (timers.length) {
    const render = () =>
      timers.forEach((el) => {
        const started = new Date(el.dataset.since);
        if (isNaN(started)) return;
        const minutes = Math.max(0, Math.floor((Date.now() - started.getTime()) / 60000));
        if (minutes >= 1440) {
          el.textContent = `${Math.floor(minutes / 1440)}d ${Math.floor((minutes % 1440) / 60)}h`;
        } else {
          el.textContent = `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
        }
      });
    render();
    setInterval(render, 20000);
  }
})();
