/* ==========================================================================
   Curio — core helpers and shared interface behaviour (loaded on every page)

   window.Curio exposes: csrfToken, getJSON, postJSON, submitForm, flashesFrom,
   showToast, confirm, cover, observeCovers, debounce, MEDIA.
   Page scripts: shell.js (app shell + global search), charts.js (dashboard),
   lookup.js (add/edit item), item-detail.js (quick rating/status), discover.js.
   ========================================================================== */
(function () {
  "use strict";

  var MEDIA = {
    book: { label: "Book", plural: "Books", icon: "bi-book", creator: "Author" },
    movie: { label: "Movie", plural: "Movies", icon: "bi-film", creator: "Director" },
    tv: { label: "TV Show", plural: "TV Shows", icon: "bi-tv", creator: "Creator" },
    song: { label: "Song", plural: "Songs", icon: "bi-music-note-beamed", creator: "Artist" },
    album: { label: "Album", plural: "Albums", icon: "bi-vinyl", creator: "Artist" },
    other: { label: "Other", plural: "Other interests", icon: "bi-stars", creator: "Creator" },
  };

  function reducedMotion() {
    return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  function debounce(fn, wait) {
    var timer = null;
    return function () {
      var args = arguments, self = this;
      clearTimeout(timer);
      timer = setTimeout(function () { fn.apply(self, args); }, wait);
    };
  }

  function csrfToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") : "";
  }

  function errorMessage(data, status) {
    if (data && typeof data.detail === "string") { return data.detail; }
    if (data && Array.isArray(data.detail) && data.detail[0] && data.detail[0].msg) { return data.detail[0].msg; }
    return status ? "Request failed (" + status + ")." : "Something went wrong. Please try again.";
  }

  /** GET JSON; resolves with parsed JSON or throws an Error with the server's message. */
  async function getJSON(url, options) {
    var response = await fetch(url, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
      signal: options && options.signal,
    });
    var data = await response.json().catch(function () { return {}; });
    if (!response.ok) { throw new Error(errorMessage(data, response.status)); }
    return data;
  }

  /** POST JSON with the CSRF header; resolves with parsed JSON or throws. */
  async function postJSON(url, body) {
    var response = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRF-Token": csrfToken() },
      body: JSON.stringify(body || {}),
    });
    var data = await response.json().catch(function () { return {}; });
    if (!response.ok) { throw new Error(errorMessage(data)); }
    return data;
  }

  /**
   * Submit an ordinary HTML form in the background. The server answers with a
   * redirect (Post/Redirect/Get), which fetch follows; the page it lands on is
   * parsed so its one-time flash messages can be shown as toasts.
   */
  async function submitForm(form) {
    var response = await fetch(form.action, {
      method: "POST",
      credentials: "same-origin",
      headers: { Accept: "text/html,application/xhtml+xml" },
      body: new URLSearchParams(new FormData(form)),
    });
    var html = await response.text();
    var url = new URL(response.url || form.action, window.location.href);
    return { response: response, url: url, doc: new DOMParser().parseFromString(html, "text/html") };
  }

  function flashesFrom(doc) {
    return Array.prototype.map.call(doc.querySelectorAll("[data-flash]"), function (el) {
      var text = el.querySelector(".toast-message");
      return { message: text ? text.textContent.trim() : "", variant: el.getAttribute("data-variant") || "success" };
    });
  }

  // Dialogs live in page templates; Bootstrap expects them as direct children of <body> so no
  // ancestor (transforms, isolation, stacking contexts) can ever place them under the backdrop.
  document.querySelectorAll(".modal").forEach(function (modal) {
    if (modal.parentElement !== document.body) { document.body.appendChild(modal); }
  });

  /* ------------------------------------------------------------------------
     Toasts
     ------------------------------------------------------------------------ */
  var TOAST_ICONS = {
    success: "bi-check-circle-fill",
    danger: "bi-exclamation-octagon-fill",
    warning: "bi-exclamation-triangle-fill",
    info: "bi-info-circle-fill",
  };

  function dismissToast(toast) {
    if (!toast || toast.classList.contains("is-leaving")) { return; }
    toast.classList.add("is-leaving");
    setTimeout(function () { toast.remove(); }, reducedMotion() ? 0 : 220);
  }

  function autoDismiss(toast, variant) {
    if (variant === "danger" || variant === "warning") { return; } // problems stay until dismissed
    var timer = setTimeout(function () { dismissToast(toast); }, 5000);
    toast.addEventListener("mouseenter", function () { clearTimeout(timer); });
    toast.addEventListener("focusin", function () { clearTimeout(timer); });
    toast.addEventListener("mouseleave", function () {
      clearTimeout(timer);
      timer = setTimeout(function () { dismissToast(toast); }, 2500);
    });
  }

  function showToast(message, variant) {
    var stack = document.getElementById("toast-stack");
    if (!stack || !message) { return null; }
    variant = TOAST_ICONS[variant] ? variant : (variant === "dark" ? "info" : "success");
    var toast = document.createElement("div");
    toast.className = "toast-card";
    toast.setAttribute("data-variant", variant);
    toast.setAttribute("role", variant === "danger" ? "alert" : "status");
    var icon = document.createElement("i");
    icon.className = "bi " + TOAST_ICONS[variant] + " toast-icon";
    icon.setAttribute("aria-hidden", "true");
    var text = document.createElement("div");
    text.className = "toast-message";
    text.textContent = message;
    var close = document.createElement("button");
    close.type = "button";
    close.className = "toast-close";
    close.setAttribute("aria-label", "Dismiss");
    close.setAttribute("data-toast-close", "");
    close.innerHTML = '<i class="bi bi-x-lg" aria-hidden="true"></i>';
    toast.appendChild(icon);
    toast.appendChild(text);
    toast.appendChild(close);
    stack.appendChild(toast);
    while (stack.children.length > 4) { stack.firstElementChild.remove(); }
    autoDismiss(toast, variant);
    return toast;
  }

  document.addEventListener("click", function (event) {
    var close = event.target.closest("[data-toast-close]");
    if (close) { dismissToast(close.closest(".toast-card")); }
  });

  // Server-rendered flash messages: re-add them as toasts so screen readers announce them.
  (function promoteFlashes() {
    var flashes = Array.prototype.slice.call(document.querySelectorAll("#toast-stack [data-flash]"));
    flashes.forEach(function (el) {
      var message = el.querySelector(".toast-message").textContent.trim();
      var variant = el.getAttribute("data-variant");
      el.remove();
      showToast(message, variant);
    });
  })();

  /* ------------------------------------------------------------------------
     Confirmation dialog (styled modal; falls back to window.confirm)
     ------------------------------------------------------------------------ */
  function confirmDialog(message, options) {
    options = options || {};
    var modalEl = document.getElementById("confirm-modal");
    if (!modalEl || !window.bootstrap) { return Promise.resolve(window.confirm(message)); }
    return new Promise(function (resolve) {
      modalEl.querySelector("#confirm-title").textContent = options.title || "Are you sure?";
      modalEl.querySelector("#confirm-message").textContent = message;
      var ok = modalEl.querySelector("#confirm-ok");
      ok.textContent = options.label || "Confirm";
      var modal = window.bootstrap.Modal.getOrCreateInstance(modalEl);
      var confirmed = false;
      function onOk() { confirmed = true; modal.hide(); }
      function onShown() { modalEl.querySelector("#confirm-cancel").focus(); }
      function onHidden() {
        ok.removeEventListener("click", onOk);
        modalEl.removeEventListener("shown.bs.modal", onShown);
        modalEl.removeEventListener("hidden.bs.modal", onHidden);
        resolve(confirmed);
      }
      ok.addEventListener("click", onOk);
      modalEl.addEventListener("shown.bs.modal", onShown);
      modalEl.addEventListener("hidden.bs.modal", onHidden);
      modal.show();
    });
  }

  // <form data-confirm="Message" data-confirm-title="…" data-confirm-label="Delete">
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form.matches || !form.matches("form[data-confirm]")) { return; }
    if (form.dataset.confirmed === "1") { delete form.dataset.confirmed; return; }
    event.preventDefault();
    event.stopImmediatePropagation();
    var submitter = event.submitter || null;
    confirmDialog(form.getAttribute("data-confirm"), {
      title: form.getAttribute("data-confirm-title"),
      label: form.getAttribute("data-confirm-label"),
    }).then(function (ok) {
      if (!ok) { return; }
      form.dataset.confirmed = "1";
      if (form.requestSubmit) { form.requestSubmit(submitter); } else { form.submit(); }
    });
  }, true);

  /* ------------------------------------------------------------------------
     Artwork
     ------------------------------------------------------------------------ */
  /** Build a cover element like the server's `cover` macro (used for live search results). */
  function cover(obj, options) {
    options = options || {};
    var type = MEDIA[obj.media_type] ? obj.media_type : "other";
    var el = document.createElement("div");
    el.className = "cover" + (type === "song" || type === "album" ? " cover--square" : "");
    el.setAttribute("data-type", type);
    var placeholder = document.createElement("div");
    placeholder.className = "cover-placeholder" + (options.mini ? " is-mini" : "");
    placeholder.setAttribute("aria-hidden", "true");
    var icon = document.createElement("i");
    icon.className = "bi " + MEDIA[type].icon;
    placeholder.appendChild(icon);
    if (!options.mini) {
      var title = document.createElement("span");
      title.textContent = obj.title || "";
      placeholder.appendChild(title);
    }
    el.appendChild(placeholder);
    if (obj.image_url) {
      var img = document.createElement("img");
      img.className = "cover-img";
      img.src = obj.image_url;
      img.alt = "";
      img.loading = "lazy";
      img.referrerPolicy = "no-referrer";
      el.appendChild(img);
    }
    return el;
  }

  // Broken images fall back to the styled placeholder underneath (mosaics just hide the tile).
  document.addEventListener("error", function (event) {
    var img = event.target;
    if (!img || img.tagName !== "IMG") { return; }
    if (img.classList.contains("cover-img") && !img.hasAttribute("data-preview-img")) { img.remove(); }
    else if (img.hasAttribute("data-mosaic-img")) { img.style.visibility = "hidden"; }
  }, true);

  function addCoverImage(coverEl, url) {
    if (!url || coverEl.querySelector(".cover-img")) { return; }
    var img = document.createElement("img");
    img.className = "cover-img";
    img.alt = "";
    img.loading = "lazy";
    img.referrerPolicy = "no-referrer";
    img.src = url;
    coverEl.appendChild(img);
    // A recommendation saved to the wishlist keeps the cover that was found.
    var card = coverEl.closest(".rec-card, .item-card");
    var field = card && card.querySelector('input[name="image_url"]');
    if (field && !field.value) { field.value = url; }
    // The item page's quick-edit form must not wipe the cover that was just saved.
    var itemId = coverEl.getAttribute("data-item-id");
    if (itemId) {
      document.querySelectorAll('form[data-quick-update][data-item-id="' + itemId + '"] input[name="image_url"]').forEach(function (input) {
        if (!input.value) { input.value = url; }
      });
    }
  }

  async function fetchCover(coverEl) {
    if (coverEl.getAttribute("data-cover-auto") === "item") {
      var saved = await postJSON("/api/items/" + coverEl.getAttribute("data-item-id") + "/cover");
      return saved.image_url;
    }
    var params = new URLSearchParams({
      type: coverEl.getAttribute("data-type"),
      title: coverEl.getAttribute("data-cover-title") || "",
      creator: coverEl.getAttribute("data-cover-creator") || "",
      year: coverEl.getAttribute("data-cover-year") || "",
    });
    var found = await getJSON("/api/metadata/cover?" + params.toString());
    return found.image_url;
  }

  // Missing covers are looked up only when they scroll near the screen, a few at a time, and
  // remembered for this browser session, so coming back to a page doesn't ask the server again.
  var COVER_MEMORY_KEY = "curio:covers";
  var MAX_COVER_REQUESTS = 3;
  var coverMemory = (function () {
    try { return JSON.parse(sessionStorage.getItem(COVER_MEMORY_KEY) || "{}") || {}; } catch (e) { return {}; }
  })();
  var coverQueue = [];
  var coversInFlight = 0;

  function coverMemoryKey(coverEl) {
    if (coverEl.getAttribute("data-cover-auto") === "item") { return "item:" + coverEl.getAttribute("data-item-id"); }
    return ["type", "cover-title", "cover-creator", "cover-year"].map(function (name) {
      return (coverEl.getAttribute("data-" + name) || "").toLowerCase();
    }).join("|");
  }

  function rememberCover(coverEl, url) {
    var key = coverMemoryKey(coverEl);
    // A cover found for a library item is saved with the item, so only misses need remembering there.
    if (!key || (url && key.indexOf("item:") === 0)) { return; }
    coverMemory[key] = url || "";
    try { sessionStorage.setItem(COVER_MEMORY_KEY, JSON.stringify(coverMemory)); } catch (e) { /* storage full or off */ }
  }

  function pumpCovers() {
    while (coversInFlight < MAX_COVER_REQUESTS && coverQueue.length) {
      var coverEl = coverQueue.shift();
      coversInFlight += 1;
      fetchCover(coverEl)
        .then(function (el) {
          return function (url) { rememberCover(el, url); addCoverImage(el, url); };
        }(coverEl))
        .catch(function () { /* keep the styled placeholder */ })
        .then(function () { coversInFlight -= 1; pumpCovers(); });
    }
  }

  var coverObserver = "IntersectionObserver" in window
    ? new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) { return; }
        coverObserver.unobserve(entry.target);
        coverQueue.push(entry.target);
      });
      pumpCovers();
    }, { rootMargin: "320px 320px" })
    : null;

  /** Start watching covers without art inside `root` (pages call this for content they add). */
  function observeCovers(root) {
    (root || document).querySelectorAll(".cover[data-cover-auto]:not([data-cover-watched])").forEach(function (coverEl) {
      coverEl.setAttribute("data-cover-watched", "");
      var key = coverMemoryKey(coverEl);
      if (key && Object.prototype.hasOwnProperty.call(coverMemory, key)) {
        addCoverImage(coverEl, coverMemory[key]);
      } else if (coverObserver) {
        coverObserver.observe(coverEl);
      } else {
        coverQueue.push(coverEl);
      }
    });
    pumpCovers();
  }
  observeCovers(document);

  /** A small ring of sparks around a button that has just become a favourite. */
  function burst(button) {
    var sparks = document.createElement("span");
    sparks.className = "fav-burst";
    sparks.setAttribute("aria-hidden", "true");
    for (var i = 0; i < 8; i++) {
      var spark = document.createElement("i");
      spark.style.setProperty("--a", (i * 45) + "deg");
      sparks.appendChild(spark);
    }
    button.appendChild(sparks);
    setTimeout(function () { sparks.remove(); }, 800);
  }

  /* ------------------------------------------------------------------------
     Favourites: <button data-favourite-toggle data-item-id="1">
     ------------------------------------------------------------------------ */
  document.addEventListener("click", async function (event) {
    var button = event.target.closest("[data-favourite-toggle]");
    if (!button) { return; }
    event.preventDefault();
    if (button.getAttribute("aria-busy") === "true") { return; }
    button.setAttribute("aria-busy", "true");
    try {
      var data = await postJSON("/api/items/" + button.getAttribute("data-item-id") + "/favourite");
      document.querySelectorAll('[data-favourite-toggle][data-item-id="' + data.id + '"]').forEach(function (btn) {
        btn.classList.toggle("is-active", data.is_favourite);
        btn.setAttribute("aria-pressed", data.is_favourite ? "true" : "false");
        if (btn.hasAttribute("title")) { btn.setAttribute("title", data.is_favourite ? "Remove from favourites" : "Add to favourites"); }
        var icon = btn.querySelector("i");
        if (icon) {
          icon.classList.toggle("bi-heart-fill", data.is_favourite);
          icon.classList.toggle("bi-heart", !data.is_favourite);
        }
        var label = btn.querySelector("[data-favourite-label]");
        if (label) {
          label.textContent = data.is_favourite
            ? (btn.getAttribute("data-label-on") || "Favourite")
            : (btn.getAttribute("data-label-off") || "Add to favourites");
        }
      });
      // Keep the item page's quick-edit form in sync so a later rating change doesn't undo this.
      document.querySelectorAll('form[data-quick-update][data-item-id="' + data.id + '"] [data-quick-favourite]').forEach(function (input) {
        input.value = data.is_favourite ? "1" : "";
      });
      if (data.is_favourite && !reducedMotion()) {
        button.classList.remove("is-popping");
        void button.offsetWidth; // restart the animation
        button.classList.add("is-popping");
        burst(button);
      }
      showToast(data.is_favourite ? "Added to favourites" : "Removed from favourites", "success");
    } catch (error) {
      showToast(error.message, "danger");
    } finally {
      button.removeAttribute("aria-busy");
    }
  });

  /* ------------------------------------------------------------------------
     Save recommendations / search results to the wishlist without leaving the page
     ------------------------------------------------------------------------ */
  document.addEventListener("submit", async function (event) {
    var form = event.target;
    if (!form.matches || !form.matches("form[data-ajax-save]")) { return; }
    event.preventDefault();
    var button = form.querySelector('[type="submit"]');
    if (button) { button.disabled = true; }
    try {
      var result = await submitForm(form);
      if (result.url.pathname === "/login") { window.location.href = result.url.href; return; }
      if (!result.response.ok) { throw new Error("Couldn't save that right now. Please try again."); }
      var flashes = flashesFrom(result.doc);
      flashes.forEach(function (flash) { showToast(flash.message, flash.variant); });
      if (flashes.some(function (flash) { return flash.variant === "danger"; })) {
        if (button) { button.disabled = false; }
        return;
      }
      var owned = flashes.some(function (flash) { return flash.variant === "info"; });
      var card = form.closest(".rec-card");
      if (card) { card.classList.add("is-saved"); }
      if (button) {
        button.innerHTML = '<i class="bi bi-bookmark-check-fill" aria-hidden="true"></i><span>' +
          (owned ? "In your library" : "In your wishlist") + "</span>";
      }
    } catch (error) {
      showToast(error.message, "danger");
      if (button) { button.disabled = false; }
    }
  });

  /* ------------------------------------------------------------------------
     Forms that change data are sent once
     ------------------------------------------------------------------------ */
  // A double click (or an impatient second click) must not create two collections or add an
  // item twice. The server refuses duplicates anyway; this keeps the second request from being sent.
  var SUBMIT_BUTTONS = 'button[type="submit"], button:not([type]), input[type="submit"]';
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (event.defaultPrevented || !form.matches || (form.getAttribute("method") || "get").toLowerCase() !== "post") { return; }
    if (form.matches("[data-ajax-save]")) { return; } // stays on the page; handled above
    if (form.getAttribute("data-submitting") === "true") { event.preventDefault(); return; }
    form.setAttribute("data-submitting", "true");
    var submitter = event.submitter;
    // Wait until the browser has collected the form's values: a disabled button's name would be left out.
    setTimeout(function () {
      var buttons = Array.prototype.filter.call(form.querySelectorAll(SUBMIT_BUTTONS), function (button) { return !button.disabled; });
      buttons.forEach(function (button) { button.disabled = true; button.setAttribute("data-disabled-while-sending", ""); });
      var busy = submitter && form.contains(submitter) ? submitter : buttons[buttons.length - 1];
      if (busy) { busy.setAttribute("aria-busy", "true"); }
    }, 0);
  });
  // Coming back with the Back button can restore a page from memory: give its buttons back.
  window.addEventListener("pageshow", function (event) {
    if (!event.persisted) { return; }
    document.querySelectorAll("form[data-submitting]").forEach(function (form) {
      form.removeAttribute("data-submitting");
      form.querySelectorAll("[data-disabled-while-sending]").forEach(function (button) {
        button.disabled = false;
        button.removeAttribute("data-disabled-while-sending");
        button.removeAttribute("aria-busy");
      });
    });
  });

  /* ------------------------------------------------------------------------
     Collection names: warn about a duplicate before the form is sent
     <input data-unique-name="#error-id" data-taken-names='["Movies"]' data-current-name="Movies">
     or data-taken-names-url="/api/collections" to fetch the names when first needed.
     ------------------------------------------------------------------------ */
  function nameKey(value) {
    // Same rule as the server: ignore case and extra spaces ("Movies" = " movies ").
    var text = (value || "").normalize ? (value || "").normalize("NFKC") : (value || "");
    return text.trim().split(/\s+/).join(" ").toUpperCase().toLowerCase();
  }

  document.querySelectorAll("input[data-unique-name]").forEach(function (input) {
    var form = input.form;
    var feedback = document.querySelector(input.getAttribute("data-unique-name"));
    var current = nameKey(input.getAttribute("data-current-name") || "");
    var taken = null;
    var loading = null;

    function load() {
      if (taken) { return Promise.resolve(taken); }
      if (!loading) {
        var inline = input.getAttribute("data-taken-names");
        var url = input.getAttribute("data-taken-names-url");
        var names = inline ? Promise.resolve(JSON.parse(inline)) : url
          ? getJSON(url).then(function (list) { return list.map(function (c) { return c.name; }); })
          : Promise.resolve([]);
        loading = names.catch(function () { return []; }).then(function (list) {
          taken = {};
          list.forEach(function (name) { taken[nameKey(name)] = name; });
          return taken;
        });
      }
      return loading;
    }

    function clashFor(value) {
      var key = nameKey(value);
      return taken && key && key !== current ? taken[key] : null;
    }

    function show(clash) {
      input.classList.toggle("is-invalid", !!clash);
      if (clash) { input.setAttribute("aria-invalid", "true"); } else { input.removeAttribute("aria-invalid"); }
      if (feedback) {
        feedback.textContent = clash ? "You already have a collection called “" + clash + "”. Choose a different name." : "";
      }
    }

    input.addEventListener("focus", load);
    input.addEventListener("input", debounce(function () {
      // A message from the server described the previous value.
      var stale = input.parentElement.querySelector(".invalid-feedback.d-block");
      if (stale) { stale.remove(); }
      load().then(function () { show(clashFor(input.value)); });
    }, 120));
    if (form) {
      form.addEventListener("submit", function (event) {
        var clash = clashFor(input.value);
        if (!clash) { return; }
        event.preventDefault();
        show(clash);
        input.focus();
      });
    }
  });

  /* ------------------------------------------------------------------------
     Parts of a page that arrive later: <div data-fragment-src="/url"> is replaced by
     the HTML the URL returns (e.g. recommendations that include online suggestions).
     ------------------------------------------------------------------------ */
  function loadFragments(root) {
    (root || document).querySelectorAll("[data-fragment-src]").forEach(async function (slot) {
      var src = slot.getAttribute("data-fragment-src");
      slot.removeAttribute("data-fragment-src");
      try {
        var response = await fetch(src, { credentials: "same-origin", headers: { Accept: "text/html" } });
        if (new URL(response.url, window.location.href).pathname === "/login") { window.location.href = response.url; return; }
        if (!response.ok) { throw new Error("HTTP " + response.status); }
        slot.innerHTML = await response.text();
        slot.setAttribute("aria-busy", "false");
        slot.classList.add("is-arriving"); // fades in (see curio.css)
        observeCovers(slot);
        var note = slot.querySelector("[data-fragment-message]");
        if (note) { showToast(note.getAttribute("data-fragment-message"), note.getAttribute("data-variant") || "success"); }
      } catch (error) {
        slot.setAttribute("aria-busy", "false");
        var status = slot.querySelector("[data-fragment-status]");
        if (status) {
          status.classList.add("is-error");
          status.lastElementChild.textContent = "Online suggestions couldn’t be loaded right now. The suggestions below are still up to date.";
        }
      }
    });
  }
  loadFragments(document);

  /* ------------------------------------------------------------------------
     Small behaviours
     ------------------------------------------------------------------------ */
  // Copy-to-clipboard buttons: <button data-copy="#input-id">
  document.addEventListener("click", async function (event) {
    var button = event.target.closest("[data-copy]");
    if (!button) { return; }
    var target = document.querySelector(button.getAttribute("data-copy"));
    if (!target) { return; }
    try {
      await navigator.clipboard.writeText(target.value || target.textContent);
      showToast("Link copied to clipboard", "success");
    } catch (error) {
      if (target.select) { target.select(); }
      showToast("Press Ctrl+C to copy the link", "info");
    }
  });

  // Auto-submit filter forms when a select, checkbox or radio changes.
  document.addEventListener("change", function (event) {
    var field = event.target;
    var form = field.closest && field.closest("form[data-autosubmit]");
    if (form && (field.tagName === "SELECT" || field.type === "checkbox" || field.type === "radio")) {
      if (form.requestSubmit) { form.requestSubmit(); } else { form.submit(); }
    }
  });

  // Live preview for image URL inputs: <input data-image-preview="#preview">
  document.querySelectorAll("[data-image-preview]").forEach(function (input) {
    var target = document.querySelector(input.getAttribute("data-image-preview"));
    var img = target && target.querySelector("img");
    if (!img) { return; }
    img.setAttribute("data-preview-img", "");
    img.addEventListener("error", function () { img.classList.add("d-none"); });
    img.addEventListener("load", function () { img.classList.remove("d-none"); });
    function update() {
      var url = input.value.trim();
      var valid = /^https?:\/\//i.test(url);
      target.classList.toggle("d-none", !valid);
      if (valid && img.getAttribute("src") !== url) { img.src = url; }
    }
    input.addEventListener("input", update);
    update();
  });

  // Re-open a modal after a failed submission so its validation errors are visible.
  document.querySelectorAll(".modal[data-open-on-load]").forEach(function (modal) {
    if (window.bootstrap) { window.bootstrap.Modal.getOrCreateInstance(modal).show(); }
  });

  // Instant client-side filtering: <input data-filter-list="#list"> + rows with data-filter-text
  document.querySelectorAll("[data-filter-list]").forEach(function (input) {
    var list = document.querySelector(input.getAttribute("data-filter-list"));
    if (!list) { return; }
    input.addEventListener("input", function () {
      var term = input.value.trim().toLowerCase();
      list.querySelectorAll("[data-filter-text]").forEach(function (row) {
        row.classList.toggle("d-none", term !== "" && row.getAttribute("data-filter-text").indexOf(term) === -1);
      });
    });
  });

  // Star ratings: "Clear" selects the hidden "not rated" radio; the button only shows when rated.
  document.addEventListener("click", function (event) {
    var button = event.target.closest("[data-clear-rating]");
    if (!button) { return; }
    event.preventDefault();
    var group = document.querySelector(button.getAttribute("data-clear-rating"));
    var none = group && group.querySelector('input[name="rating"][value=""]');
    if (!none) { return; }
    none.checked = true;
    none.dispatchEvent(new Event("change", { bubbles: true }));
  });
  document.addEventListener("change", function (event) {
    var radio = event.target;
    if (radio.name !== "rating" || !radio.closest) { return; }
    var wrap = radio.closest(".star-input-wrap");
    var clear = wrap && wrap.querySelector("[data-clear-rating]");
    if (clear) { clear.hidden = radio.value === ""; }
  });

  // Show / hide password: <button data-password-toggle="#password">
  document.addEventListener("click", function (event) {
    var button = event.target.closest("[data-password-toggle]");
    if (!button) { return; }
    var input = document.querySelector(button.getAttribute("data-password-toggle"));
    if (!input) { return; }
    var show = input.type === "password";
    input.type = show ? "text" : "password";
    button.setAttribute("aria-pressed", show ? "true" : "false");
    button.setAttribute("aria-label", show ? "Hide password" : "Show password");
    button.setAttribute("title", show ? "Hide password" : "Show password");
    var icon = button.querySelector("i");
    if (icon) { icon.className = show ? "bi bi-eye-slash" : "bi bi-eye"; }
    input.focus();
  });

  // Grid / list switch remembered per page: <div data-layout-switch="library" data-layout-target="#grid">
  // Switching layout glides every visible card from its old place to its new one (FLIP).
  function flip(container, change) {
    var cards = Array.prototype.slice.call(container.children, 0, 48);
    if (reducedMotion() || !cards.length || !cards[0].animate) { change(); return; }
    var before = cards.map(function (card) { return card.getBoundingClientRect(); });
    change();
    cards.forEach(function (card, i) {
      var after = card.getBoundingClientRect();
      var dx = before[i].left - after.left;
      var dy = before[i].top - after.top;
      if (Math.abs(dx) < 1 && Math.abs(dy) < 1) { return; }
      if (after.bottom < 0 || after.top > window.innerHeight) { return; } // off screen: no need
      card.animate(
        [{ transform: "translate(" + dx + "px, " + dy + "px)", opacity: 0.6 }, { transform: "none", opacity: 1 }],
        { duration: 420, easing: "cubic-bezier(0.16, 1, 0.3, 1)", delay: Math.min(i, 12) * 12 }
      );
    });
  }

  document.querySelectorAll("[data-layout-switch]").forEach(function (group) {
    var key = "curio:layout:" + group.getAttribute("data-layout-switch");
    var target = document.querySelector(group.getAttribute("data-layout-target"));
    var ready = false;
    function apply(layout) {
      if (target) {
        var change = function () { target.classList.toggle("is-list", layout === "list"); };
        if (ready && target.classList.contains("is-list") !== (layout === "list")) { flip(target, change); } else { change(); }
      }
      group.querySelectorAll("[data-layout]").forEach(function (btn) {
        btn.setAttribute("aria-pressed", btn.getAttribute("data-layout") === layout ? "true" : "false");
      });
    }
    var saved = "grid";
    try { saved = localStorage.getItem(key) || "grid"; } catch (e) { /* storage unavailable */ }
    apply(saved);
    ready = true;
    group.addEventListener("click", function (event) {
      var btn = event.target.closest("[data-layout]");
      if (!btn) { return; }
      var layout = btn.getAttribute("data-layout");
      apply(layout);
      try { localStorage.setItem(key, layout); } catch (e) { /* storage unavailable */ }
    });
  });

  // Horizontal galleries with previous/next buttons: [data-scroller] > [data-scroller-track]
  document.querySelectorAll("[data-scroller]").forEach(function (scroller) {
    var track = scroller.querySelector("[data-scroller-track]");
    if (!track) { return; }
    var prev = scroller.querySelector('[data-scroll="-1"]');
    var next = scroller.querySelector('[data-scroll="1"]');
    function update() {
      var max = track.scrollWidth - track.clientWidth - 2;
      if (prev) { prev.disabled = track.scrollLeft <= 2; }
      if (next) { next.disabled = track.scrollLeft >= max; }
    }
    scroller.addEventListener("click", function (event) {
      var button = event.target.closest("[data-scroll]");
      if (!button) { return; }
      track.scrollBy({ left: Number(button.getAttribute("data-scroll")) * track.clientWidth * 0.85, behavior: reducedMotion() ? "auto" : "smooth" });
    });
    track.addEventListener("scroll", debounce(update, 60), { passive: true });
    window.addEventListener("resize", debounce(update, 120));
    update();
  });

  // Tabs that follow the URL hash: [data-tabs] > [data-tab] controlling [aria-controls] panels.
  document.querySelectorAll("[data-tabs]").forEach(function (list) {
    var tabs = Array.prototype.slice.call(list.querySelectorAll("[data-tab]"));
    function select(name, focus) {
      var match = tabs.some(function (tab) { return tab.getAttribute("data-tab") === name; });
      if (!match) { return; }
      tabs.forEach(function (tab) {
        var on = tab.getAttribute("data-tab") === name;
        tab.setAttribute("aria-selected", on ? "true" : "false");
        tab.tabIndex = on ? 0 : -1;
        var panel = document.getElementById(tab.getAttribute("aria-controls"));
        if (panel) { panel.toggleAttribute("data-tab-inactive", !on); }
        if (on && focus) { tab.focus(); }
      });
      document.dispatchEvent(new CustomEvent("curio:tab", { detail: name }));
    }
    list.addEventListener("click", function (event) {
      var tab = event.target.closest("[data-tab]");
      if (!tab) { return; }
      event.preventDefault();
      select(tab.getAttribute("data-tab"));
      history.replaceState(null, "", "#" + tab.getAttribute("data-tab"));
    });
    list.addEventListener("keydown", function (event) {
      if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") { return; }
      var index = tabs.indexOf(document.activeElement);
      if (index === -1) { return; }
      var next = tabs[(index + (event.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
      select(next.getAttribute("data-tab"), true);
      history.replaceState(null, "", "#" + next.getAttribute("data-tab"));
    });
    function fromHash() { if (window.location.hash) { select(window.location.hash.slice(1)); } }
    window.addEventListener("hashchange", fromHash);
    tabs.forEach(function (tab) { tab.tabIndex = tab.getAttribute("aria-selected") === "true" ? 0 : -1; });
    fromHash();
  });

  // Sticky headers get a hairline once the page scrolls.
  document.querySelectorAll("[data-scroll-header]").forEach(function (header) {
    function update() { header.classList.toggle("is-scrolled", window.scrollY > 4); }
    window.addEventListener("scroll", update, { passive: true });
    update();
  });

  window.Curio = {
    MEDIA: MEDIA,
    csrfToken: csrfToken,
    getJSON: getJSON,
    postJSON: postJSON,
    submitForm: submitForm,
    flashesFrom: flashesFrom,
    showToast: showToast,
    confirm: confirmDialog,
    cover: cover,
    observeCovers: observeCovers,
    debounce: debounce,
    reducedMotion: reducedMotion,
  };
})();
