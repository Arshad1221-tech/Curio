/* ==========================================================================
   Curio — dashboard charts: shared tooltip, chart/table toggle and
   in-segment label fitting. Every value is also available in the table view.
   ========================================================================== */
(function () {
  "use strict";

  // One shared tooltip. Values lead, labels follow; text is set with textContent.
  var tip = null;

  function ensureTip() {
    if (tip) { return tip; }
    tip = document.createElement("div");
    tip.className = "viz-tip";
    tip.setAttribute("role", "presentation");
    var value = document.createElement("span");
    value.className = "viz-tip-value";
    var label = document.createElement("span");
    label.className = "viz-tip-label";
    var key = document.createElement("span");
    key.className = "viz-tip-key";
    var labelText = document.createElement("span");
    label.appendChild(key);
    label.appendChild(labelText);
    tip.appendChild(value);
    tip.appendChild(label);
    document.body.appendChild(tip);
    return tip;
  }

  function showTip(mark) {
    var el = ensureTip();
    el.querySelector(".viz-tip-value").textContent = mark.getAttribute("data-tip-value");
    el.querySelector(".viz-tip-label span:last-child").textContent = mark.getAttribute("data-tip-label") || "";
    var series = getComputedStyle(mark).getPropertyValue("--series").trim();
    el.querySelector(".viz-tip-key").style.background = series || "";
    var rect = mark.getBoundingClientRect();
    var x = rect.left + rect.width / 2;
    var y = rect.top;
    var angle = parseFloat(mark.getAttribute("data-tip-angle"));
    var svg = mark.closest("svg");
    if (isFinite(angle) && svg) {
      // Donut segments: point at the middle of the arc (angles run clockwise from the top).
      var box = svg.getBoundingClientRect();
      var radius = box.width * 46 / 120;
      var rad = angle * Math.PI / 180;
      x = box.left + box.width / 2 + radius * Math.sin(rad);
      y = box.top + box.height / 2 - radius * Math.cos(rad) - 8;
    }
    var left = Math.min(Math.max(x, 70), window.innerWidth - 70);
    el.style.left = left + "px";
    el.style.top = Math.max(y, 56) + "px";
    el.classList.add("is-visible");
  }

  function hideTip() {
    if (tip) { tip.classList.remove("is-visible"); }
  }

  document.addEventListener("pointerover", function (event) {
    var mark = event.target.closest && event.target.closest("[data-tip-value]");
    if (mark) { showTip(mark); }
  });
  document.addEventListener("pointerout", function (event) {
    var mark = event.target.closest && event.target.closest("[data-tip-value]");
    if (mark && !mark.contains(event.relatedTarget)) { hideTip(); }
  });
  document.addEventListener("focusin", function (event) {
    var mark = event.target.closest && event.target.closest("[data-tip-value]");
    if (mark) { showTip(mark); } else { hideTip(); }
  });
  document.addEventListener("focusout", hideTip);
  window.addEventListener("scroll", hideTip, { passive: true });

  // Chart <-> table view: <button data-view-toggle> inside [data-chart]
  document.addEventListener("click", function (event) {
    var button = event.target.closest("[data-view-toggle]");
    if (!button) { return; }
    var card = button.closest("[data-chart]");
    if (!card) { return; }
    var showTable = button.getAttribute("aria-pressed") !== "true";
    card.querySelectorAll('[data-view="chart"]').forEach(function (el) { el.hidden = showTable; });
    card.querySelectorAll('[data-view="table"]').forEach(function (el) { el.hidden = !showTable; });
    button.setAttribute("aria-pressed", showTable ? "true" : "false");
    var text = button.querySelector("span");
    if (text) { text.textContent = showTable ? "Chart" : "Table"; }
    var icon = button.querySelector("i");
    if (icon) { icon.className = showTable ? "bi bi-bar-chart" : "bi bi-table"; }
    hideTip();
  });

  // A label printed inside a segment is shown only when it fits with padding
  // (never clipped); otherwise the legend, tooltip and table view carry it.
  function fitSegmentLabels() {
    document.querySelectorAll("[data-fit]").forEach(function (label) {
      label.hidden = false;
      var segment = label.parentElement;
      if (label.offsetWidth + 12 > segment.clientWidth) { label.hidden = true; }
    });
  }
  var fitTimer = null;
  window.addEventListener("resize", function () {
    clearTimeout(fitTimer);
    fitTimer = setTimeout(fitSegmentLabels, 120);
  });
  if (document.fonts && document.fonts.ready) { document.fonts.ready.then(fitSegmentLabels); }
  fitSegmentLabels();
})();
