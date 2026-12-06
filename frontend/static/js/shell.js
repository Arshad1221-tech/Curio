/* ==========================================================================
   Curio — application shell: collapsible sidebar, mobile search and the
   global library search (combobox with suggestions and keyboard support).
   ========================================================================== */
(function () {
  "use strict";

  var Curio = window.Curio;
  var root = document.documentElement;
  if (!Curio) { return; }

  /* ------------------------------------------------------------------------
     Sidebar: collapse to an icon rail (remembered); tooltips only when collapsed
     ------------------------------------------------------------------------ */
  var toggle = document.querySelector("[data-sidebar-toggle]");

  function syncTooltips() {
    if (!window.bootstrap) { return; }
    var collapsed = root.classList.contains("sidebar-collapsed");
    document.querySelectorAll(".sidebar [data-tooltip]").forEach(function (el) {
      var tip = window.bootstrap.Tooltip.getInstance(el);
      if (collapsed && !tip) {
        new window.bootstrap.Tooltip(el, { title: el.getAttribute("data-tooltip"), placement: "right", trigger: "hover focus" });
      } else if (!collapsed && tip) {
        tip.dispose();
      }
    });
  }

  function syncToggle() {
    if (!toggle) { return; }
    var collapsed = root.classList.contains("sidebar-collapsed");
    toggle.setAttribute("aria-expanded", collapsed ? "false" : "true");
    var label = toggle.querySelector("[data-sidebar-toggle-label]");
    if (label) { label.textContent = collapsed ? "Expand sidebar" : "Collapse sidebar"; }
  }

  if (toggle) {
    toggle.addEventListener("click", function () {
      var collapsed = !root.classList.contains("sidebar-collapsed");
      root.classList.toggle("sidebar-collapsed", collapsed);
      try { localStorage.setItem("curio:sidebar", collapsed ? "collapsed" : "expanded"); } catch (e) { /* storage unavailable */ }
      syncToggle();
      syncTooltips();
    });
    syncToggle();
    syncTooltips();
  }

  // Profile and Settings share one page; keep the sidebar's "current" marker on the right one.
  document.addEventListener("curio:tab", function (event) {
    var profile = document.querySelector('.sidebar [data-nav="profile"]');
    var settings = document.querySelector('.sidebar [data-nav="settings"]');
    if (!profile || !settings) { return; }
    var onSettings = event.detail === "settings";
    profile.toggleAttribute("aria-current", !onSettings);
    settings.toggleAttribute("aria-current", onSettings);
    if (onSettings) { settings.setAttribute("aria-current", "page"); } else { profile.setAttribute("aria-current", "page"); }
  });

  /* ------------------------------------------------------------------------
     Global search
     ------------------------------------------------------------------------ */
  var form = document.querySelector("[data-global-search]");
  if (!form) { return; }
  var input = form.querySelector('input[type="search"]');
  var panel = form.querySelector(".search-panel");
  var topbar = form.closest(".topbar");
  var searchToggle = document.querySelector("[data-search-toggle]");
  var RECENT_KEY = "curio:recent-searches";
  var options = [];
  var active = -1;
  var controller = null;
  var requestId = 0;

  function recentSearches() {
    try { return JSON.parse(localStorage.getItem(RECENT_KEY) || "[]").filter(Boolean).slice(0, 5); } catch (e) { return []; }
  }

  function remember(query) {
    query = (query || "").trim();
    if (!query) { return; }
    var list = recentSearches().filter(function (q) { return q.toLowerCase() !== query.toLowerCase(); });
    list.unshift(query);
    try { localStorage.setItem(RECENT_KEY, JSON.stringify(list.slice(0, 5))); } catch (e) { /* storage unavailable */ }
  }

  function openPanel() {
    panel.hidden = false;
    input.setAttribute("aria-expanded", "true");
  }

  function closePanel() {
    panel.hidden = true;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    active = -1;
  }

  function setActive(index) {
    options.forEach(function (opt, i) {
      opt.classList.toggle("is-active", i === index);
      opt.setAttribute("aria-selected", i === index ? "true" : "false");
    });
    active = index;
    if (index >= 0 && options[index]) {
      input.setAttribute("aria-activedescendant", options[index].id);
      options[index].scrollIntoView({ block: "nearest" });
    } else {
      input.removeAttribute("aria-activedescendant");
    }
  }

  function groupLabel(text) {
    var label = document.createElement("div");
    label.className = "search-group-label";
    label.setAttribute("role", "presentation");
    label.textContent = text;
    return label;
  }

  function option(href, title, meta, visual, extra) {
    var link = document.createElement("a");
    link.className = "search-option";
    link.href = href;
    link.id = "global-option-" + options.length;
    link.setAttribute("role", "option");
    link.setAttribute("aria-selected", "false");
    link.tabIndex = -1;
    link.appendChild(visual);
    var text = document.createElement("span");
    text.className = "search-option-text";
    var strong = document.createElement("span");
    strong.className = "search-option-title";
    strong.textContent = title;
    text.appendChild(strong);
    if (meta) {
      var small = document.createElement("span");
      small.className = "search-option-meta";
      small.textContent = meta;
      text.appendChild(small);
    }
    link.appendChild(text);
    if (extra) { link.appendChild(extra); }
    link.addEventListener("mousedown", function (event) { event.preventDefault(); }); // keep focus in the input
    link.addEventListener("click", function () { remember(input.value); });
    options.push(link);
    return link;
  }

  function iconVisual(icon) {
    var box = document.createElement("span");
    box.className = "search-option-icon";
    box.innerHTML = '<i class="bi ' + icon + '" aria-hidden="true"></i>';
    return box;
  }

  function coverVisual(item) {
    var box = document.createElement("span");
    box.className = "search-option-thumb";
    box.appendChild(Curio.cover(item, { mini: true }));
    return box;
  }

  function message(text) {
    var el = document.createElement("div");
    el.className = "search-message";
    el.setAttribute("role", "presentation");
    el.textContent = text;
    return el;
  }

  function divider() {
    var el = document.createElement("div");
    el.className = "search-divider";
    el.setAttribute("role", "presentation");
    return el;
  }

  // Callers reset `options` and build their option nodes (which registers them) before rendering.
  function render(nodes) {
    panel.replaceChildren.apply(panel, nodes);
    setActive(-1);
    openPanel();
  }

  function renderIdle() {
    options = [];
    var nodes = [];
    var recent = recentSearches();
    if (recent.length) {
      nodes.push(groupLabel("Recent searches"));
      recent.forEach(function (query) {
        nodes.push(option("/items?q=" + encodeURIComponent(query), query, null, iconVisual("bi-clock-history")));
      });
      nodes.push(divider());
    }
    nodes.push(groupLabel("Jump to"));
    nodes.push(option("/items?favourites=1", "Favourites", "Everything you’ve hearted", iconVisual("bi-heart")));
    nodes.push(option("/items?status=in_progress", "In progress", "What you’re reading, watching and listening to", iconVisual("bi-hourglass-split")));
    nodes.push(option("/items?status=wishlist", "Wishlist", "Saved for later", iconVisual("bi-bookmark")));
    render(nodes);
  }

  function kbd(text) {
    var el = document.createElement("kbd");
    el.textContent = text;
    el.setAttribute("aria-hidden", "true");
    return el;
  }

  function renderResults(query, items) {
    options = [];
    var nodes = [groupLabel("In your library")];
    if (items.length) {
      items.slice(0, 6).forEach(function (item) {
        var meta = [Curio.MEDIA[item.media_type] ? Curio.MEDIA[item.media_type].label : "", item.creator, item.release_year]
          .filter(Boolean).join(" · ");
        nodes.push(option("/items/" + item.id, item.title, meta, coverVisual(item)));
      });
    } else {
      nodes.push(message("No matches in your library."));
    }
    nodes.push(divider());
    nodes.push(option("/items?q=" + encodeURIComponent(query), "See all results for “" + query + "”", null, iconVisual("bi-search"), kbd("Enter")));
    nodes.push(option("/discover?q=" + encodeURIComponent(query), "Search online for “" + query + "”", "Books, films, shows and music", iconVisual("bi-globe2")));
    render(nodes);
  }

  function renderLoading(query) {
    options = [];
    render([groupLabel("In your library"), message("Searching for “" + query + "”…")]);
  }

  var search = Curio.debounce(async function () {
    var query = input.value.trim();
    var mine = ++requestId;
    if (controller) { controller.abort(); }
    if (!query) { renderIdle(); return; }
    controller = new AbortController();
    try {
      var items = await Curio.getJSON("/api/items?q=" + encodeURIComponent(query), { signal: controller.signal });
      if (mine === requestId && document.activeElement === input) { renderResults(query, items); }
    } catch (error) {
      if (error.name !== "AbortError" && mine === requestId) {
        options = [];
        render([message("Search is unavailable right now.")]);
      }
    }
  }, 180);

  input.addEventListener("input", function () {
    form.classList.toggle("has-value", input.value !== "");
    if (input.value.trim()) { renderLoading(input.value.trim()); }
    search();
  });

  input.addEventListener("focus", function () {
    if (input.value.trim()) { search(); } else { renderIdle(); }
  });

  input.addEventListener("blur", function () {
    // Let clicks on options land first.
    setTimeout(function () { if (!form.contains(document.activeElement)) { closePanel(); } }, 120);
  });

  input.addEventListener("keydown", function (event) {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (panel.hidden) { openPanel(); }
      if (!options.length) { return; }
      // Moving past either end returns to the text field (index -1).
      var next = active + (event.key === "ArrowDown" ? 1 : -1);
      if (next >= options.length) { next = -1; } else if (next < -1) { next = options.length - 1; }
      setActive(next);
    } else if (event.key === "Enter") {
      if (active >= 0 && options[active]) {
        event.preventDefault();
        remember(input.value);
        window.location.href = options[active].href;
      } else if (!input.value.trim()) {
        event.preventDefault();
      }
    } else if (event.key === "Escape") {
      if (!panel.hidden) { closePanel(); } else if (input.value) { input.value = ""; form.classList.remove("has-value"); }
      else { input.blur(); if (topbar) { topbar.classList.remove("search-open"); } }
    }
  });

  form.addEventListener("submit", function (event) {
    if (!input.value.trim()) { event.preventDefault(); return; }
    remember(input.value);
  });

  document.addEventListener("click", function (event) {
    if (!form.contains(event.target) && !(searchToggle && searchToggle.contains(event.target))) { closePanel(); }
  });

  // On phones the search field drops down below the compact top bar.
  if (searchToggle && topbar) {
    searchToggle.addEventListener("click", function () {
      var open = !topbar.classList.contains("search-open");
      topbar.classList.toggle("search-open", open);
      searchToggle.setAttribute("aria-expanded", open ? "true" : "false");
      if (open) { input.focus(); } else { closePanel(); }
    });
  }

  // Keyboard shortcuts: "/" or Ctrl/⌘+K focus the search from anywhere.
  document.addEventListener("keydown", function (event) {
    var target = event.target;
    var typing = target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName);
    var shortcut = (event.key === "/" && !typing) || ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k");
    if (!shortcut) { return; }
    event.preventDefault();
    if (topbar && window.matchMedia("(max-width: 991.98px)").matches) {
      topbar.classList.add("search-open");
      if (searchToggle) { searchToggle.setAttribute("aria-expanded", "true"); }
    }
    input.focus();
    input.select();
  });

  // Keep the library's current search visible in the top bar.
  var current = new URLSearchParams(window.location.search).get("q");
  if (current && window.location.pathname === "/items") {
    input.value = current;
    form.classList.add("has-value");
  }
})();
