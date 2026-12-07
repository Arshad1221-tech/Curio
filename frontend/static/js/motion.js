/* ==========================================================================
   Curio — motion: scroll reveals, staggered cards, growing charts, counters,
   the sliding sidebar marker, navigation feedback and card tilt.

   Rules:
   * Nothing here delays rendering or navigation. Content that waits to animate
     is hidden by CSS only while <html class="motion"> is set (by the pre-paint
     script in base.html, never for prefers-reduced-motion); base.html removes
     the class again if this file fails to start.
   * Markup opts in with attributes:
       data-animate          the element rises into view
       data-stagger          its children rise in one after another, row by row
       data-chart            chart marks grow when the chart scrolls into view
       data-count-up="12.5"  the number counts up when it scrolls into view
       data-tilt             artwork tilts a little towards the pointer
   * Uses CSS and IntersectionObserver only; no animation library.
   ========================================================================== */
(function () {
  "use strict";

  var root = document.documentElement;
  var motion = root.classList.contains("motion");
  var STAGGER_STEP_MS = 55;
  var MAX_STAGGER = 10;
  var TARGETS = "[data-animate], [data-stagger], [data-chart], [data-count-up]";

  /* ------------------------------------------------------------------------
     Counters
     ------------------------------------------------------------------------ */
  function countUp(el) {
    var target = parseFloat(el.getAttribute("data-count-up"));
    if (!isFinite(target) || el.hasAttribute("data-counted")) { return; }
    el.setAttribute("data-counted", "");
    var text = el.getAttribute("data-count-up");
    var decimals = text.indexOf(".") === -1 ? 0 : text.split(".")[1].length;
    var final = el.textContent;
    var start = null;
    var duration = 1100;
    function frame(now) {
      if (start === null) { start = now; }
      var t = Math.min(1, (now - start) / duration);
      var eased = 1 - Math.pow(1 - t, 4);
      el.textContent = t < 1 ? (target * eased).toFixed(decimals) : final;
      if (t < 1) { requestAnimationFrame(frame); }
    }
    el.textContent = (0).toFixed(decimals);
    requestAnimationFrame(frame);
  }

  /* ------------------------------------------------------------------------
     Reveals
     ------------------------------------------------------------------------ */
  function indexChartMarks(chart) {
    var groups = chart.querySelectorAll(".hbars, .colchart-plot, .thinbar, .donut");
    groups.forEach(function (group) {
      group.querySelectorAll(".hbar-fill, .colchart-bar, .thinbar > span, .donut-seg").forEach(function (mark, i) {
        mark.style.setProperty("--i", Math.min(i, 12));
      });
    });
  }

  function show(el) {
    if (el.matches("[data-chart]")) { indexChartMarks(el); }
    el.classList.add("is-in");
    if (!motion) { return; } // numbers simply stay as written
    el.querySelectorAll("[data-count-up]").forEach(countUp);
    if (el.hasAttribute("data-count-up")) { countUp(el); }
  }

  var observer = null;
  var childObserver = null;

  if (motion) {
    observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) { return; }
        observer.unobserve(entry.target);
        show(entry.target);
      });
    }, { rootMargin: "0px 0px -6% 0px", threshold: 0 });

    // Children of a [data-stagger] container are watched one by one, so a long grid fills in
    // row by row as it scrolls into view; each batch is staggered in reading order.
    childObserver = new IntersectionObserver(function (entries) {
      var arriving = entries.filter(function (entry) { return entry.isIntersecting; }).map(function (entry) { return entry.target; });
      arriving.sort(function (a, b) {
        var ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
        return (ra.top - rb.top) || (ra.left - rb.left);
      });
      arriving.forEach(function (child, i) {
        childObserver.unobserve(child);
        child.style.setProperty("--i", Math.min(i, MAX_STAGGER));
        child.classList.add("is-in");
        child.querySelectorAll("[data-count-up]").forEach(countUp);
      });
    }, { rootMargin: "0px 0px -4% 0px", threshold: 0 });
  }

  function watchChild(child) {
    if (child.nodeType !== 1 || child.classList.contains("is-in")) { return; }
    if (childObserver) { childObserver.observe(child); } else { child.classList.add("is-in"); }
  }

  function watch(el) {
    if (el.hasAttribute("data-motion-watched")) { return; }
    el.setAttribute("data-motion-watched", "");
    if (el.hasAttribute("data-stagger")) {
      Array.prototype.forEach.call(el.children, watchChild);
      el.classList.add("is-in");
      return;
    }
    if (observer) { observer.observe(el); } else { show(el); }
  }

  /** Start animating everything opted in inside `scope` (also used for content added later). */
  function observe(scope) {
    scope = scope || document;
    if (scope.nodeType === 1 && scope.matches(TARGETS)) { watch(scope); }
    scope.querySelectorAll(TARGETS).forEach(watch);
  }
  observe(document);

  // Content added later (online results, background updates, new toasts) is picked up too.
  if (motion && "MutationObserver" in window) {
    new MutationObserver(function (mutations) {
      mutations.forEach(function (mutation) {
        mutation.addedNodes.forEach(function (node) {
          if (node.nodeType !== 1) { return; }
          var parent = node.parentElement;
          if (parent && parent.hasAttribute("data-stagger")) { watchChild(node); }
          observe(node);
        });
      });
    }).observe(document.body, { childList: true, subtree: true });
  }

  /* ------------------------------------------------------------------------
     Sidebar: the current-page marker glides from the previous page's item
     ------------------------------------------------------------------------ */
  (function sidebarMarker() {
    var sidebar = document.querySelector(".sidebar");
    var marker = sidebar && sidebar.querySelector(".nav-marker");
    if (!marker) { return; }
    var KEY = "curio:nav-marker";

    function current() { return sidebar.querySelector('.nav-item-link[aria-current="page"]'); }
    function geometry(link) {
      var s = sidebar.getBoundingClientRect();
      var r = link.getBoundingClientRect();
      return { x: r.left - s.left, y: r.top - s.top + sidebar.scrollTop, w: r.width, h: r.height };
    }
    function apply(g, animate) {
      marker.classList.toggle("is-instant", !animate);
      marker.style.transform = "translate(" + g.x + "px, " + g.y + "px)";
      marker.style.width = g.w + "px";
      marker.style.height = g.h + "px";
    }
    function place(animate) {
      var link = current();
      if (!link || !link.getClientRects().length) { sidebar.classList.remove("has-marker"); return; }
      apply(geometry(link), animate);
      sidebar.classList.add("has-marker");
    }

    var previous = null;
    try { previous = JSON.parse(sessionStorage.getItem(KEY) || "null"); } catch (e) { previous = null; }
    var link = current();
    if (motion && previous && link) {
      var target = geometry(link);
      if (Math.abs(previous.y - target.y) > 2 && Math.abs(previous.w - target.w) < 4) {
        apply(previous, false);
        sidebar.classList.add("has-marker");
        void marker.offsetWidth; // commit the starting point before gliding
        requestAnimationFrame(function () { apply(target, true); });
      } else {
        place(false);
      }
    } else {
      place(false);
    }

    window.addEventListener("pagehide", function () {
      var active = current();
      if (!active || !active.getClientRects().length) { return; }
      try { sessionStorage.setItem(KEY, JSON.stringify(geometry(active))); } catch (e) { /* storage unavailable */ }
    });
    var resizeTimer = null;
    window.addEventListener("resize", function () { clearTimeout(resizeTimer); resizeTimer = setTimeout(function () { place(false); }, 120); });
    document.addEventListener("curio:tab", function () { place(true); });
    // The sidebar collapsing or expanding changes every item's size.
    new MutationObserver(function () { setTimeout(function () { place(false); }, 340); })
      .observe(root, { attributes: true, attributeFilter: ["class"] });
  })();

  /* ------------------------------------------------------------------------
     Navigation feedback: a progress line and a soft fade while the next page
     loads. The click is never held back.
     ------------------------------------------------------------------------ */
  var leaveTimer = null;
  document.addEventListener("click", function (event) {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) { return; }
    var link = event.target.closest && event.target.closest("a[href]");
    if (!link || (link.target && link.target !== "_self") || link.hasAttribute("download") || link.hasAttribute("data-bs-toggle")) { return; }
    var url;
    try { url = new URL(link.href, window.location.href); } catch (e) { return; }
    if (url.origin !== window.location.origin || /\.pdf$/i.test(url.pathname)) { return; }
    if (url.pathname === window.location.pathname && url.search === window.location.search) { return; } // same page or #anchor
    root.classList.add("is-leaving");
    clearTimeout(leaveTimer);
    // Downloads and very slow pages: never leave the current page looking stuck.
    leaveTimer = setTimeout(function () { root.classList.remove("is-leaving"); }, 4000);
  });
  window.addEventListener("pageshow", function () { root.classList.remove("is-leaving"); });

  /* ------------------------------------------------------------------------
     Artwork tilt (fine pointers only)
     ------------------------------------------------------------------------ */
  if (motion && window.matchMedia("(hover: hover) and (pointer: fine)").matches) {
    var tilted = null;
    var pending = null;
    document.addEventListener("pointermove", function (event) {
      var host = event.target.closest && event.target.closest("[data-tilt]");
      if (tilted && tilted !== host) { tilted.style.removeProperty("--rx"); tilted.style.removeProperty("--ry"); tilted.classList.remove("is-tilting"); }
      tilted = host;
      if (!host) { return; }
      var x = event.clientX, y = event.clientY;
      if (pending) { return; }
      pending = requestAnimationFrame(function () {
        pending = null;
        if (!tilted) { return; }
        var r = tilted.getBoundingClientRect();
        var px = (x - r.left) / r.width - 0.5;
        var py = (y - r.top) / r.height - 0.5;
        tilted.style.setProperty("--rx", (-py * 7).toFixed(2) + "deg");
        tilted.style.setProperty("--ry", (px * 9).toFixed(2) + "deg");
        tilted.style.setProperty("--gx", ((px + 0.5) * 100).toFixed(1) + "%");
        tilted.style.setProperty("--gy", ((py + 0.5) * 100).toFixed(1) + "%");
        tilted.classList.add("is-tilting");
      });
    }, { passive: true });
    document.addEventListener("pointerleave", function () {
      if (tilted) { tilted.classList.remove("is-tilting"); tilted.style.removeProperty("--rx"); tilted.style.removeProperty("--ry"); tilted = null; }
    });
  }

  window.CurioMotion = { observe: observe, enabled: motion };
})();
