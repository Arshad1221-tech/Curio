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
