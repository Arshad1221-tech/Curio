/* Curio interface scripts. Each section runs only where its elements exist. */

/* ============================================================
   Shared helpers: requests, toasts, dialogs and forms
   ============================================================ */
(function () {
  "use strict";

  var MEDIA = {
    book: { label: "Book", icon: "bi-book", noun: "books", source: "Google Books" },
    movie: { label: "Movie", icon: "bi-film", noun: "movies", source: "TMDB" },
    tv: { label: "TV Show", icon: "bi-tv", noun: "TV shows", source: "TMDB" },
    song: { label: "Song", icon: "bi-music-note-beamed", noun: "songs", source: "iTunes" },
    album: { label: "Album", icon: "bi-vinyl", noun: "albums", source: "iTunes" },
    other: { label: "Other", icon: "bi-stars" },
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

  /* Submit a form without leaving the page. */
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

  // Keep Bootstrap dialogs above their backdrop.
  document.querySelectorAll(".modal").forEach(function (modal) {
    if (modal.parentElement !== document.body) { document.body.appendChild(modal); }
  });

  /* Toasts */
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

  // Announce server messages as toasts.
  (function promoteFlashes() {
    var flashes = Array.prototype.slice.call(document.querySelectorAll("#toast-stack [data-flash]"));
    flashes.forEach(function (el) {
      var message = el.querySelector(".toast-message").textContent.trim();
      var variant = el.getAttribute("data-variant");
      el.remove();
      showToast(message, variant);
    });
  })();

  /* Confirmation dialog */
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

  // Ignore double clicks.
  var SUBMIT_BUTTONS = 'button[type="submit"], button:not([type]), input[type="submit"]';
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (event.defaultPrevented || !form.matches || (form.getAttribute("method") || "get").toLowerCase() !== "post") { return; }
    if (form.matches("[data-ajax-save]")) { return; }
    if (form.getAttribute("data-submitting") === "true") { event.preventDefault(); return; }
    form.setAttribute("data-submitting", "true");
    var submitter = event.submitter;
    // Disable buttons after the browser collects their values.
    setTimeout(function () {
      var buttons = Array.prototype.filter.call(form.querySelectorAll(SUBMIT_BUTTONS), function (button) { return !button.disabled; });
      buttons.forEach(function (button) { button.disabled = true; button.setAttribute("data-disabled-while-sending", ""); });
      var busy = submitter && form.contains(submitter) ? submitter : buttons[buttons.length - 1];
      if (busy) { busy.setAttribute("aria-busy", "true"); }
    }, 0);
  });
  // Restore buttons after back navigation.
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

  /* Show loading placeholders while a search runs. */
  function showSkeletons(box, count) {
    var card = document.createElement("div");
    card.setAttribute("aria-hidden", "true");
    card.innerHTML = '<div class="skeleton skeleton-cover"></div><div class="skeleton skeleton-line"></div><div class="skeleton skeleton-line" style="width:60%"></div>';
    box.replaceChildren();
    for (var i = 0; i < count; i++) { box.appendChild(card.cloneNode(true)); }
  }

  window.Curio = {
    MEDIA: MEDIA,
    csrfToken: csrfToken,
    getJSON: getJSON,
    postJSON: postJSON,
    submitForm: submitForm,
    flashesFrom: flashesFrom,
    showToast: showToast,
    confirm: confirmDialog,
    debounce: debounce,
    reducedMotion: reducedMotion,
    showSkeletons: showSkeletons,
  };
})();

/* ============================================================
   Cover artwork: placeholders and lazy lookups
   ============================================================ */
(function (Curio) {
  "use strict";

  function coverImage(url) {
    var img = document.createElement("img");
    img.className = "cover-img";
    img.alt = "";
    img.loading = "lazy";
    img.referrerPolicy = "no-referrer";
    img.src = url;
    return img;
  }

  /* Build a cover for live results. */
  function cover(obj, options) {
    options = options || {};
    var type = Curio.MEDIA[obj.media_type] ? obj.media_type : "other";
    var el = document.createElement("div");
    el.className = "cover" + (type === "song" || type === "album" ? " cover--square" : "");
    el.setAttribute("data-type", type);
    var placeholder = document.createElement("div");
    placeholder.className = "cover-placeholder" + (options.mini ? " is-mini" : "");
    placeholder.setAttribute("aria-hidden", "true");
    var icon = document.createElement("i");
    icon.className = "bi " + Curio.MEDIA[type].icon;
    placeholder.appendChild(icon);
    if (!options.mini) {
      var title = document.createElement("span");
      title.textContent = obj.title || "";
      placeholder.appendChild(title);
    }
    el.appendChild(placeholder);
    if (obj.image_url) {
      el.appendChild(coverImage(obj.image_url));
    }
    return el;
  }

  // Show placeholders for broken artwork.
  document.addEventListener("error", function (event) {
    var img = event.target;
    if (!img || img.tagName !== "IMG") { return; }
    if (img.classList.contains("cover-img") && !img.hasAttribute("data-preview-img")) { img.remove(); }
    else if (img.hasAttribute("data-mosaic-img")) { img.style.visibility = "hidden"; }
  }, true);

  function addCoverImage(coverEl, url) {
    if (!url || coverEl.querySelector(".cover-img")) { return; }
    coverEl.appendChild(coverImage(url));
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
      var saved = await Curio.postJSON("/api/items/" + coverEl.getAttribute("data-item-id") + "/cover");
      return saved.image_url;
    }
    var params = new URLSearchParams({
      type: coverEl.getAttribute("data-type"),
      title: coverEl.getAttribute("data-cover-title") || "",
      creator: coverEl.getAttribute("data-cover-creator") || "",
      year: coverEl.getAttribute("data-cover-year") || "",
    });
    var found = await Curio.getJSON("/api/metadata/cover?" + params.toString());
    return found.image_url;
  }

  // Cache nearby cover lookups for this session.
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
    // Only cache misses for saved items.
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

  /* Watch for missing artwork under root. */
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

  Curio.cover = cover;
  Curio.observeCovers = observeCovers;
})(window.Curio);

/* ============================================================
   Controls: favourites, copying, filters, layouts, galleries and tabs
   ============================================================ */
(function (Curio) {
  "use strict";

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

  /* Favourites */
  document.addEventListener("click", async function (event) {
    var button = event.target.closest("[data-favourite-toggle]");
    if (!button) { return; }
    event.preventDefault();
    if (button.getAttribute("aria-busy") === "true") { return; }
    button.setAttribute("aria-busy", "true");
    try {
      var data = await Curio.postJSON("/api/items/" + button.getAttribute("data-item-id") + "/favourite");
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
      // Keep quick edits in sync with the new artwork.
      document.querySelectorAll('form[data-quick-update][data-item-id="' + data.id + '"] [data-quick-favourite]').forEach(function (input) {
        input.value = data.is_favourite ? "1" : "";
      });
      if (data.is_favourite && !Curio.reducedMotion()) {
        button.classList.remove("is-popping");
        void button.offsetWidth; // restart the animation
        button.classList.add("is-popping");
        burst(button);
      }
      Curio.showToast(data.is_favourite ? "Added to favourites" : "Removed from favourites", "success");
    } catch (error) {
      Curio.showToast(error.message, "danger");
    } finally {
      button.removeAttribute("aria-busy");
    }
  });

  // Copy-to-clipboard buttons: <button data-copy="#input-id">
  document.addEventListener("click", async function (event) {
    var button = event.target.closest("[data-copy]");
    if (!button) { return; }
    var target = document.querySelector(button.getAttribute("data-copy"));
    if (!target) { return; }
    try {
      await navigator.clipboard.writeText(target.value || target.textContent);
      Curio.showToast("Link copied to clipboard", "success");
    } catch (error) {
      if (target.select) { target.select(); }
      Curio.showToast("Press Ctrl+C to copy the link", "info");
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

  // Filter rows as the user types.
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

  // Clear ratings with the hidden radio.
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

  // Remember each page’s layout and animate changes.
  function flip(container, change) {
    var cards = Array.prototype.slice.call(container.children, 0, 48);
    if (Curio.reducedMotion() || !cards.length || !cards[0].animate) { change(); return; }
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

  // Gallery navigation
  function initScrollers(root) {
    root.querySelectorAll("[data-scroller]").forEach(function (scroller) {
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
        track.scrollBy({ left: Number(button.getAttribute("data-scroll")) * track.clientWidth * 0.85, behavior: Curio.reducedMotion() ? "auto" : "smooth" });
      });
      track.addEventListener("scroll", Curio.debounce(update, 60), { passive: true });
      new ResizeObserver(update).observe(track);
      update();
    });
  }
  initScrollers(document);

  // Synchronise tabs with the URL hash.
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

  Curio.initScrollers = initScrollers;
})(window.Curio);

/* ============================================================
   Motion: counters, scroll reveals, sidebar marker and page transitions
   ============================================================ */
(function () {
  "use strict";

  var root = document.documentElement;
  var motion = root.classList.contains("motion");
  var STAGGER_STEP_MS = 55;
  var MAX_STAGGER = 10;
  var TARGETS = "[data-animate], [data-stagger], [data-chart], [data-count-up]";

  /* Counters */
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

  /* Scroll reveals */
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

    // Reveal visible cards in reading order.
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

  /* Animate eligible elements within scope. */
  function observe(scope) {
    scope = scope || document;
    if (scope.nodeType === 1 && scope.matches(TARGETS)) { watch(scope); }
    scope.querySelectorAll(TARGETS).forEach(watch);
  }
  observe(document);

  // Observe content inserted after loading.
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

  /* Animate the sidebar marker. */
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

  /* Page transition feedback */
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

  /* Artwork tilt for fine pointers */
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

  window.curioReady = true;
})();

/* ============================================================
   Navigation: sidebar and global search
   ============================================================ */
(function (Curio) {
  "use strict";
  if (!document.querySelector(".app-body")) { return; }

  var root = document.documentElement;

  /* Remember the collapsed sidebar. */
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

  // Keep the sidebar in sync with profile tabs.
  document.addEventListener("curio:tab", function (event) {
    var profile = document.querySelector('.sidebar [data-nav="profile"]');
    var settings = document.querySelector('.sidebar [data-nav="settings"]');
    if (!profile || !settings) { return; }
    var onSettings = event.detail === "settings";
    profile.toggleAttribute("aria-current", !onSettings);
    settings.toggleAttribute("aria-current", onSettings);
    if (onSettings) { settings.setAttribute("aria-current", "page"); } else { profile.setAttribute("aria-current", "page"); }
  });

  /* Global search */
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

  // Register options before rendering.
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
})(window.Curio);

/* ============================================================
   Dashboard: chart tooltips and table views
   ============================================================ */
(function () {
  "use strict";
  if (!document.querySelector("[data-chart]")) { return; }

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
      // Measure angles clockwise from the top.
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

  // Hide labels that would clip.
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

/* ============================================================
   Collections: duplicate name warnings
   ============================================================ */
(function (Curio) {
  "use strict";
  function nameKey(value) {
    // Same rule as the server: ignore case and extra spaces ("Movies" = " movies ").
    var text = (value || "").normalize ? (value || "").normalize("NFKC") : (value || "");
    return text.trim().split(/\s+/).join(" ").toUpperCase().toLowerCase();
  }

  document.querySelectorAll("input[data-unique-name]").forEach(function (input) {
    var form = input.form;
    var names = input.parentElement;
    var feedback = document.querySelector(input.getAttribute("data-unique-name"));
    var current = nameKey(input.getAttribute("data-current-name") || "");
    var taken = null;
    var loading = null;

    function load() {
      if (taken) { return Promise.resolve(taken); }
      if (!loading) {
        var inline = names.getAttribute("data-taken-names");
        var url = names.getAttribute("data-taken-names-url");
        var request = inline ? Promise.resolve(JSON.parse(inline)) : url
          ? Curio.getJSON(url).then(function (list) { return list.map(function (c) { return c.name; }); })
          : Promise.resolve([]);
        loading = request.catch(function () { return []; }).then(function (list) {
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
    input.addEventListener("input", Curio.debounce(function () {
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
})(window.Curio);

/* ============================================================
   Item page: quick rating and status updates
   ============================================================ */
(function (Curio) {
  "use strict";

  var form = document.querySelector("form[data-quick-update]");
  if (!form) { return; }

  var STATUS_LABELS = { wishlist: "Wishlist", in_progress: "In progress", completed: "Completed" };
  var busy = false;
  var queued = null;

  function checked(name) {
    var input = document.querySelector('input[form="' + form.id + '"][name="' + name + '"]:checked');
    return input ? input.value : "";
  }

  function snapshot() {
    return { rating: checked("rating"), status: checked("status") };
  }

  function restore(state) {
    ["rating", "status"].forEach(function (name) {
      document.querySelectorAll('input[form="' + form.id + '"][name="' + name + '"]').forEach(function (input) {
        input.checked = input.value === state[name];
      });
    });
    var clear = document.querySelector("#quick-rating-group [data-clear-rating]");
    if (clear) { clear.hidden = state.rating === ""; }
  }

  var saved = snapshot();

  // The header repeats the rating and status; keep it in step with the controls.
  function updateHero(state) {
    document.querySelectorAll("[data-hero-status] .status-pill").forEach(function (pill) {
      pill.setAttribute("data-status", state.status);
      pill.textContent = STATUS_LABELS[state.status] || state.status;
    });
    document.querySelectorAll("[data-hero-rating]").forEach(function (slot) {
      slot.textContent = "";
      var rating = parseInt(state.rating, 10);
      if (!rating) { return; }
      var stars = document.createElement("span");
      stars.className = "stars";
      stars.setAttribute("role", "img");
      stars.setAttribute("aria-label", "Rated " + rating + " out of 5");
      for (var i = 1; i <= 5; i++) {
        var icon = document.createElement("i");
        icon.className = "bi " + (i <= rating ? "bi-star-fill" : "bi-star");
        icon.setAttribute("aria-hidden", "true");
        stars.appendChild(icon);
      }
      slot.appendChild(stars);
    });
  }

  function messageFor(field, state) {
    if (field === "status") { return "Marked as " + (STATUS_LABELS[state.status] || state.status); }
    return state.rating ? "Rated " + state.rating + " out of 5" : "Rating cleared";
  }

  async function save(field) {
    if (busy) { queued = field; return; }
    busy = true;
    form.setAttribute("aria-busy", "true");
    try {
      var result = await Curio.submitForm(form);
      if (result.url.pathname === "/login") { window.location.href = result.url.href; return; }
      // Validation errors return the edit form.
      if (!result.response.ok || /\/edit$/.test(result.url.pathname)) {
        throw new Error("Couldn’t save that change. Please try again.");
      }
      saved = snapshot();
      Curio.showToast(messageFor(field, saved), "success");
      document.querySelectorAll("[data-status-text]").forEach(function (el) { el.textContent = STATUS_LABELS[saved.status] || saved.status; });
      updateHero(saved);
    } catch (error) {
      restore(saved);
      Curio.showToast(error.message, "danger");
    } finally {
      busy = false;
      form.removeAttribute("aria-busy");
      if (queued) { var next = queued; queued = null; save(next); }
    }
  }

  document.addEventListener("change", function (event) {
    var input = event.target;
    if (input.getAttribute("form") !== form.id) { return; }
    if (input.name === "rating" || input.name === "status") { save(input.name); }
  });
})(window.Curio);

/* ============================================================
   Item form: online lookup
   ============================================================ */
(function (Curio) {
  "use strict";

  var form = document.querySelector("form[data-lookup]");
  if (!form) { return; }

  var SEARCH_DELAY = 400; // ms after the last keystroke
  var editing = form.getAttribute("data-editing") === "true";
  var unavailable = (form.getAttribute("data-unavailable") || "").split(",").filter(Boolean);

  var panel = document.getElementById("lookup-panel");
  var controls = document.getElementById("lookup-controls");
  var queryInput = document.getElementById("lookup-query");
  var resultsBox = document.getElementById("lookup-results");
  var statusBox = document.getElementById("lookup-status");
  var sourceLabel = document.getElementById("lookup-source");
  var creatorLabel = form.querySelector('label[for="creator"]');
  var preview = document.getElementById("lookup-preview");
  var manualButton = form.querySelector("[data-manual-entry]");

  // Preserve ratings, status, tags and notes.
  var LOOKUP_FIELDS = {
    title: "title", creator: "creator", release_year: "release_year", description: "description",
    genres: "genres", image_url: "image_url", external_source: "source", external_id: "external_id",
    external_url: "external_url", keywords: "keywords",
  };

  var latestSearch = 0;
  var latestSelection = 0;
  var searchTimer = null;

  function currentType() {
    var checked = form.querySelector('input[name="media_type"]:checked');
    return checked ? checked.value : "book";
  }

  function setStatus(message, tone) {
    statusBox.textContent = message || "";
    statusBox.className = "lookup-status" + (tone ? " is-" + tone : "");
  }

  function canSearch(type) {
    return Boolean(Curio.MEDIA[type].source) && unavailable.indexOf(type) === -1;
  }

  /** Show steps 3–4 (details and personal fields). */
  function reveal() {
    form.setAttribute("data-stage", "details");
  }

  function scrollTo(el) {
    if (el) { el.scrollIntoView({ behavior: Curio.reducedMotion() ? "auto" : "smooth", block: "start" }); }
  }

  /* --- Type */
  function refreshForType() {
    var type = currentType();
    latestSearch++; // drop any search still running for the previous type
    clearTimeout(searchTimer);
    resultsBox.replaceChildren();

    var radio = form.querySelector('input[name="media_type"]:checked');
    if (creatorLabel && radio) { creatorLabel.textContent = radio.getAttribute("data-creator-label") || "Creator"; }
    queryInput.placeholder = "Search " + (Curio.MEDIA[type].noun ? Curio.MEDIA[type].noun + " " : "") + "by title…";

    if (!Curio.MEDIA[type].source) {
      // "Other" has no online source: go straight to the details.
      panel.hidden = true;
      reveal();
      return;
    }
    panel.hidden = false;
    sourceLabel.textContent = Curio.MEDIA[type].source;
    if (unavailable.indexOf(type) !== -1) {
      controls.hidden = true;
      setStatus("Movie and TV lookup needs a free TMDB API key in the server’s .env file — you can still enter the details yourself.", "warning");
      return;
    }
    controls.hidden = false;
    setStatus("");
  }

  form.querySelectorAll('input[name="media_type"]').forEach(function (radio) {
    radio.addEventListener("change", function () {
      refreshForType();
      if (queryInput.value.trim().length >= 2 && canSearch(currentType())) { runSearch(true); }
      var cover = form.querySelector("#image-preview .cover");
      if (cover) { cover.setAttribute("data-type", currentType()); }
    });
  });

  /* --- Results */
  function resultMeta(result) {
    return [result.creator, result.release_year].filter(Boolean).join(" · ") || "Details available";
  }

  function buildResult(result) {
    var button = document.createElement("button");
    button.type = "button";
    button.className = "lookup-result";
    button.setAttribute("aria-pressed", "false");
    button.appendChild(Curio.cover(result));
    var title = document.createElement("span");
    title.className = "lookup-result-title";
    title.textContent = result.title;
    var meta = document.createElement("span");
    meta.className = "lookup-result-meta";
    meta.textContent = resultMeta(result);
    button.appendChild(title);
    button.appendChild(meta);
    button.addEventListener("click", function () { chooseResult(result, button); });
    return button;
  }

  async function runSearch(auto) {
    clearTimeout(searchTimer);
    var type = currentType();
    var query = queryInput.value.trim();
    if (!canSearch(type)) { return; }
    if (query.length < 2) {
      latestSearch++;
      resultsBox.replaceChildren();
      setStatus(auto ? "" : "Type at least two characters to search.", auto ? null : "warning");
      return;
    }
    var mine = ++latestSearch;
    setStatus("Searching " + Curio.MEDIA[type].source + "…");
    Curio.showSkeletons(resultsBox, 6);
    try {
      var data = await Curio.getJSON("/api/metadata/search?type=" + encodeURIComponent(type) + "&q=" + encodeURIComponent(query) + "&limit=12");
      if (mine !== latestSearch) { return; } // the user kept typing or changed the type
      if (!data.results.length) {
        resultsBox.replaceChildren();
        setStatus("No matches found. Try different words, or enter the details yourself.", "warning");
        return;
      }
      resultsBox.replaceChildren.apply(resultsBox, data.results.map(buildResult));
      setStatus(data.results.length + " result" + (data.results.length === 1 ? "" : "s") + " from " + Curio.MEDIA[type].source + ". Pick one to fill in the details.");
    } catch (error) {
      if (mine !== latestSearch) { return; }
      resultsBox.replaceChildren();
      setStatus(error.message, "error");
    }
  }

  queryInput.addEventListener("input", function () {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(function () { runSearch(true); }, SEARCH_DELAY);
  });
  queryInput.addEventListener("keydown", function (event) {
    if (event.key === "Enter") { event.preventDefault(); runSearch(false); } // never submit the item form from here
  });

  /* --- Filling the form */
  function setField(id, value, overwriteWithEmpty) {
    var field = document.getElementById(id);
    if (!field) { return; }
    if (value === null || value === undefined) { value = ""; }
    if (Array.isArray(value)) { value = value.join(", "); }
    if (String(value).trim() === "" && !overwriteWithEmpty) { return; }
    field.value = value;
    field.dispatchEvent(new Event("input", { bubbles: true }));
  }

  /* Replace fields on selection, otherwise fill blanks. */
  function fillForm(result, replace) {
    Object.keys(LOOKUP_FIELDS).forEach(function (fieldId) {
      setField(fieldId, result[LOOKUP_FIELDS[fieldId]], replace);
    });
    if (replace && !result.source) { setField("external_source", "manual", true); }
  }

  function showPreview(result) {
    if (!preview) { return; }
    var coverBox = document.getElementById("preview-cover");
    coverBox.replaceChildren(Curio.cover(result));
    var type = Curio.MEDIA[result.media_type] || Curio.MEDIA.other;
    document.getElementById("preview-type").innerHTML = '<i class="bi ' + type.icon + '" aria-hidden="true"></i>';
    document.getElementById("preview-type").appendChild(document.createTextNode(type.label + " · " + (type.source || "")));
    document.getElementById("preview-title").textContent = result.title;
    document.getElementById("preview-meta").textContent = [result.creator, result.release_year].filter(Boolean).join(" · ");
    document.getElementById("preview-desc").textContent = result.description || "";
    preview.hidden = false;
  }

  async function chooseResult(result, button) {
    var selection = ++latestSelection;
    fillForm(result, true);
    resultsBox.querySelectorAll(".lookup-result").forEach(function (el) {
      el.classList.remove("is-selected");
      el.setAttribute("aria-pressed", "false");
    });
    button.classList.add("is-selected");
    button.setAttribute("aria-pressed", "true");
    showPreview(result);
    reveal();
    scrollTo(document.getElementById("details-step"));
    setStatus("Filled in from " + Curio.MEDIA[result.media_type].source + ". Fetching extra details…");
    try {
      var url = "/api/metadata/details?type=" + encodeURIComponent(result.media_type) +
        "&source=" + encodeURIComponent(result.source) + "&id=" + encodeURIComponent(result.external_id);
      var detailed = await Curio.getJSON(url);
      if (selection !== latestSelection) { return; } // another result was picked meanwhile
      fillForm(detailed, false);
      showPreview(Object.assign({}, result, detailed, { image_url: detailed.image_url || result.image_url }));
      setStatus("Details filled in — add your rating, tags and notes below.", "success");
    } catch (error) {
      if (selection !== latestSelection) { return; }
      setStatus("Basic details filled in. Extra details were unavailable: " + error.message, "warning");
    }
  }

  if (manualButton) {
    manualButton.addEventListener("click", function () {
      reveal();
      if (preview) { preview.hidden = true; }
      var title = document.getElementById("title");
      if (title && !title.value && queryInput.value.trim()) { title.value = queryInput.value.trim(); }
      scrollTo(document.getElementById("details-step"));
      if (title) { title.focus({ preventScroll: true }); }
    });
  }

  form.querySelectorAll("[data-change-selection]").forEach(function (button) {
    button.addEventListener("click", function () {
      scrollTo(panel);
      queryInput.focus({ preventScroll: true });
    });
  });

  // Reveal hidden fields before submitting.
  form.addEventListener("submit", function (event) {
    if (form.getAttribute("data-stage") !== "details") {
      event.preventDefault();
      reveal();
    }
  });

  /* --- Start */
  refreshForType();
  var titleInput = document.getElementById("title");
  var prefill = new URLSearchParams(window.location.search).get("q");
  if (!editing && prefill) {
    // Arriving from Discover ("Add with details"): search straight away.
    queryInput.value = prefill;
    runSearch(true);
  } else if (titleInput && !queryInput.value) {
    queryInput.value = titleInput.value;
  }
})(window.Curio);

/* ============================================================
   Discover: online search and wishlist buttons
   ============================================================ */
(function (Curio) {
  "use strict";

  var section = document.querySelector("[data-discover]");
  if (!section) { return; }

  var unavailable = (section.getAttribute("data-unavailable") || "").split(",").filter(Boolean);
  var input = section.querySelector("#discover-q");
  var searchForm = section.querySelector("[data-discover-form]");
  var results = section.querySelector("#discover-results");
  var statusBox = section.querySelector("#discover-status");
  var latest = 0;

  function currentType() {
    var checked = section.querySelector('input[name="discover-type"]:checked');
    return checked ? checked.value : "book";
  }

  function setStatus(message, tone) {
    statusBox.textContent = message || "";
    statusBox.className = "lookup-status" + (tone ? " is-" + tone : "");
  }

  function normalise(text) {
    return (text || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  }

  function syncUrl(query, type) {
    var params = new URLSearchParams(window.location.search);
    if (query) { params.set("q", query); params.set("type", type); } else { params.delete("q"); params.delete("type"); }
    var search = params.toString();
    history.replaceState(null, "", window.location.pathname + (search ? "?" + search : "") + window.location.hash);
  }

  function hidden(name, value) {
    var field = document.createElement("input");
    field.type = "hidden";
    field.name = name;
    field.value = value == null ? "" : String(value);
    return field;
  }

  function saveForm(result, query) {
    var form = document.createElement("form");
    form.method = "post";
    form.action = "/recommendations/save";
    form.setAttribute("data-ajax-save", "");
    var fields = {
      csrf_token: Curio.csrfToken(),
      next: "/discover?type=" + encodeURIComponent(result.media_type) + "&q=" + encodeURIComponent(query),
      media_type: result.media_type,
      title: result.title,
      creator: result.creator,
      release_year: result.release_year,
      description: (result.description || "").slice(0, 5000),
      genres: (result.genres || []).join(","),
      keywords: (result.keywords || []).join(","),
      image_url: result.image_url,
      external_source: result.source,
      external_id: result.external_id,
      external_url: result.external_url,
    };
    Object.keys(fields).forEach(function (name) { form.appendChild(hidden(name, fields[name])); });
    var button = document.createElement("button");
    button.type = "submit";
    button.className = "btn btn-sm btn-outline-primary rec-save-btn";
    button.innerHTML = '<i class="bi bi-bookmark-plus" aria-hidden="true"></i><span>Add to wishlist</span>';
    form.appendChild(button);
    return form;
  }

  function card(result, owned, query) {
    var article = document.createElement("article");
    article.className = "rec-card";
    var art = document.createElement("div");
    art.className = "item-card-art";
    art.appendChild(Curio.cover(result));
    article.appendChild(art);

    var body = document.createElement("div");
    body.className = "min-w-0";
    var type = Curio.MEDIA[result.media_type] || Curio.MEDIA.other;
    var label = document.createElement("span");
    label.className = "type-label";
    label.innerHTML = '<i class="bi ' + type.icon + '" aria-hidden="true"></i>';
    label.appendChild(document.createTextNode(type.label));
    var title = document.createElement("h3");
    title.className = "item-card-title mt-1";
    title.textContent = result.title;
    var creator = document.createElement("p");
    creator.className = "item-card-creator";
    creator.textContent = [result.creator, result.release_year].filter(Boolean).join(" · ") || " ";
    var source = document.createElement("p");
    source.className = "rec-source";
    source.innerHTML = '<i class="bi bi-cloud" aria-hidden="true"></i>';
    source.appendChild(document.createTextNode("From " + (type.source || result.source)));
    body.appendChild(label);
    body.appendChild(title);
    body.appendChild(creator);
    body.appendChild(source);
    article.appendChild(body);

    var actions = document.createElement("div");
    actions.className = "rec-actions";
    if (owned) {
      var pill = document.createElement("span");
      pill.className = "pill pill-owned align-self-start";
      pill.innerHTML = '<i class="bi bi-check2-circle" aria-hidden="true"></i>In your library';
      var view = document.createElement("a");
      view.className = "btn btn-sm btn-secondary";
      view.href = "/items/" + owned.id;
      view.textContent = "Open item";
      actions.appendChild(pill);
      actions.appendChild(view);
    } else {
      actions.appendChild(saveForm(result, query));
      var add = document.createElement("a");
      add.className = "btn btn-sm btn-ghost";
      add.href = "/items/new?type=" + encodeURIComponent(result.media_type) + "&q=" + encodeURIComponent(result.title);
      add.innerHTML = '<i class="bi bi-plus-lg" aria-hidden="true"></i>Add with details';
      actions.appendChild(add);
    }
    article.appendChild(actions);
    return article;
  }

  async function search() {
    var type = currentType();
    var query = input.value.trim();
    var mine = ++latest;
    syncUrl(query, type);
    if (unavailable.indexOf(type) !== -1) {
      results.replaceChildren();
      setStatus("Movie and TV search needs a TMDB API key in the server’s .env file.", "warning");
      return;
    }
    if (query.length < 2) {
      results.replaceChildren();
      setStatus(query ? "Type at least two characters." : "");
      return;
    }
    setStatus("Searching " + Curio.MEDIA[type].source + "…");
    Curio.showSkeletons(results, 6);
    try {
      var params = "type=" + encodeURIComponent(type) + "&q=" + encodeURIComponent(query);
      var found = await Promise.all([
        Curio.getJSON("/api/metadata/search?" + params + "&limit=12"),
        // The user's own matching items, to mark results that are already saved.
        Curio.getJSON("/api/items?" + params).catch(function () { return []; }),
      ]);
      if (mine !== latest) { return; }
      var data = found[0];
      var owned = {};
      found[1].forEach(function (item) { owned[normalise(item.title)] = item; });
      if (!data.results.length) {
        results.replaceChildren();
        setStatus("No matches for “" + query + "”. Try different words or another type.", "warning");
        return;
      }
      results.replaceChildren.apply(results, data.results.map(function (result) {
        var mineItem = owned[normalise(result.title)];
        var isOwned = mineItem && (mineItem.external_id === result.external_id || mineItem.media_type === result.media_type) ? mineItem : null;
        return card(result, isOwned, query);
      }));
      setStatus(data.results.length + " result" + (data.results.length === 1 ? "" : "s") + " from " + Curio.MEDIA[type].source + ".");
    } catch (error) {
      if (mine !== latest) { return; }
      results.replaceChildren();
      setStatus(error.message, "error");
    }
  }

  var searchSoon = Curio.debounce(search, 400);

  function updatePlaceholder() {
    input.placeholder = "Search " + Curio.MEDIA[currentType()].noun + " by title…";
  }

  input.addEventListener("input", searchSoon);
  searchForm.addEventListener("submit", function (event) { event.preventDefault(); search(); });
  section.querySelectorAll('input[name="discover-type"]').forEach(function (radio) {
    radio.addEventListener("change", function () { updatePlaceholder(); if (input.value.trim()) { search(); } });
  });

  // Start from the URL (?q=…&type=…), e.g. "Search online" from the global search.
  var params = new URLSearchParams(window.location.search);
  var startType = params.get("type");
  if (startType && Curio.MEDIA[startType]) {
    var radio = section.querySelector('input[name="discover-type"][value="' + startType + '"]');
    if (radio) { radio.checked = true; }
  }
  updatePlaceholder();
  if (params.get("q")) {
    input.value = params.get("q");
    search();
  }
})(window.Curio);

/* ============================================================
   Recommendations: saving and background results
   ============================================================ */
(function (Curio) {
  "use strict";

  /* Save to wishlist */
  document.addEventListener("submit", async function (event) {
    var form = event.target;
    if (!form.matches || !form.matches("form[data-ajax-save]")) { return; }
    event.preventDefault();
    var button = form.querySelector('[type="submit"]');
    if (button) { button.disabled = true; }
    try {
      var result = await Curio.submitForm(form);
      if (result.url.pathname === "/login") { window.location.href = result.url.href; return; }
      if (!result.response.ok) { throw new Error("Couldn't save that right now. Please try again."); }
      var flashes = Curio.flashesFrom(result.doc);
      flashes.forEach(function (flash) { Curio.showToast(flash.message, flash.variant); });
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
      Curio.showToast(error.message, "danger");
      if (button) { button.disabled = false; }
    }
  });

  /* Load background page fragments. */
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
        slot.classList.add("is-arriving");
        Curio.observeCovers(slot);
        Curio.initScrollers(slot);
        var note = slot.querySelector("[data-fragment-message]");
        if (note) { Curio.showToast(note.getAttribute("data-fragment-message"), note.getAttribute("data-variant") || "success"); }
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
})(window.Curio);

/* ============================================================
   Accounts: show or hide passwords
   ============================================================ */
(function () {
  "use strict";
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
})();
