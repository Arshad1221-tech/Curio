/* ==========================================================================
   Curio - shared front-end behaviour
   ========================================================================== */
(function () {
  "use strict";

  function csrfToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") : "";
  }

  /** POST JSON with the CSRF header; resolves with parsed JSON or throws. */
  async function postJSON(url, body) {
    var response = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
        "X-CSRF-Token": csrfToken(),
      },
      body: JSON.stringify(body || {}),
    });
    var data = await response.json().catch(function () { return {}; });
    if (!response.ok) {
      throw new Error(typeof data.detail === "string" ? data.detail : "Something went wrong. Please try again.");
    }
    return data;
  }

  /** GET JSON; resolves with parsed JSON or throws. */
  async function getJSON(url) {
    var response = await fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } });
    var data = await response.json().catch(function () { return {}; });
    if (!response.ok) {
      throw new Error(typeof data.detail === "string" ? data.detail : "Request failed (" + response.status + ").");
    }
    return data;
  }

  /** Small Bootstrap toast for asynchronous feedback. */
  function showToast(message, variant) {
    var container = document.getElementById("toast-container");
    if (!container || !window.bootstrap) { return; }
    var toast = document.createElement("div");
    toast.className = "toast align-items-center border-0 text-bg-" + (variant || "dark");
    toast.setAttribute("role", "status");
    toast.setAttribute("aria-live", "polite");
    var wrapper = document.createElement("div");
    wrapper.className = "d-flex";
    var body = document.createElement("div");
    body.className = "toast-body";
    body.textContent = message;
    var close = document.createElement("button");
    close.type = "button";
    close.className = "btn-close btn-close-white me-2 m-auto";
    close.setAttribute("data-bs-dismiss", "toast");
    close.setAttribute("aria-label", "Close");
    wrapper.appendChild(body);
    wrapper.appendChild(close);
    toast.appendChild(wrapper);
    container.appendChild(toast);
    var instance = new window.bootstrap.Toast(toast, { delay: 3200 });
    toast.addEventListener("hidden.bs.toast", function () { toast.remove(); });
    instance.show();
  }

  window.Curio = { csrfToken: csrfToken, postJSON: postJSON, getJSON: getJSON, showToast: showToast };

  // Confirmation prompt for destructive forms: <form data-confirm="Are you sure?">
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (form.matches && form.matches("form[data-confirm]")) {
      if (!window.confirm(form.getAttribute("data-confirm"))) { event.preventDefault(); }
    }
  });

  // Broken cover images fall back to the styled placeholder underneath.
  document.addEventListener("error", function (event) {
    var img = event.target;
    if (img && img.tagName === "IMG" && img.classList.contains("cover-img")) { img.remove(); }
  }, true);

  // Favourite toggles: <button data-favourite-toggle data-item-id="1">
  document.addEventListener("click", async function (event) {
    var button = event.target.closest("[data-favourite-toggle]");
    if (!button) { return; }
    event.preventDefault();
    button.disabled = true;
    try {
      var data = await postJSON("/api/items/" + button.getAttribute("data-item-id") + "/favourite");
      document.querySelectorAll('[data-favourite-toggle][data-item-id="' + data.id + '"]').forEach(function (btn) {
        btn.classList.toggle("is-active", data.is_favourite);
        btn.setAttribute("aria-pressed", data.is_favourite ? "true" : "false");
        btn.setAttribute("title", data.is_favourite ? "Remove from favourites" : "Add to favourites");
        var icon = btn.querySelector("i");
        if (icon) {
          icon.classList.toggle("bi-heart-fill", data.is_favourite);
          icon.classList.toggle("bi-heart", !data.is_favourite);
        }
        var label = btn.querySelector("[data-favourite-label]");
        if (label) { label.textContent = data.is_favourite ? "Favourited" : "Add to favourites"; }
      });
      showToast(data.is_favourite ? "Added to favourites" : "Removed from favourites", "dark");
    } catch (error) {
      showToast(error.message, "danger");
    } finally {
      button.disabled = false;
    }
  });

  // Copy-to-clipboard buttons: <button data-copy="#input-id">
  document.addEventListener("click", async function (event) {
    var button = event.target.closest("[data-copy]");
    if (!button) { return; }
    var target = document.querySelector(button.getAttribute("data-copy"));
    if (!target) { return; }
    var text = target.value || target.textContent;
    try {
      await navigator.clipboard.writeText(text);
      showToast("Link copied to clipboard", "dark");
    } catch (error) {
      if (target.select) { target.select(); }
      showToast("Press Ctrl+C to copy the link", "dark");
    }
  });

  // Auto-submit filter forms when a select or checkbox changes.
  document.addEventListener("change", function (event) {
    var field = event.target;
    var form = field.closest && field.closest("form[data-autosubmit]");
    if (form && (field.tagName === "SELECT" || field.type === "checkbox")) {
      if (form.requestSubmit) { form.requestSubmit(); } else { form.submit(); }
    }
  });

  // Live preview for image URL inputs: <input data-image-preview="#preview">
  function updatePreview(input) {
    var target = document.querySelector(input.getAttribute("data-image-preview"));
    if (!target) { return; }
    var url = input.value.trim();
    var valid = /^https?:\/\//i.test(url);
    target.classList.toggle("d-none", !valid);
    var img = target.querySelector("img");
    if (img && valid) {
      img.classList.remove("d-none");
      img.src = url;
    }
  }
  document.querySelectorAll("[data-image-preview]").forEach(function (input) {
    var target = document.querySelector(input.getAttribute("data-image-preview"));
    var img = target && target.querySelector("img");
    if (img) {
      // A URL that doesn't load shows the placeholder instead of a broken-image icon.
      img.addEventListener("error", function () { img.classList.add("d-none"); });
    }
    input.addEventListener("input", function () { updatePreview(input); });
    updatePreview(input);
  });

  // Re-open a modal after a failed submission so validation errors are visible.
  document.querySelectorAll(".modal[data-open-on-load]").forEach(function (modal) {
    if (window.bootstrap) { window.bootstrap.Modal.getOrCreateInstance(modal).show(); }
  });

  // Instant client-side filtering: <input data-filter-list="#list"> + children with data-filter-text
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

  // Client-side "clear rating" link for the star input.
  document.addEventListener("click", function (event) {
    var link = event.target.closest("[data-clear-rating]");
    if (!link) { return; }
    event.preventDefault();
    var group = document.querySelector(link.getAttribute("data-clear-rating"));
    if (!group) { return; }
    group.querySelectorAll("input[type=radio]").forEach(function (radio) { radio.checked = radio.value === ""; });
  });

  /* ------------------------------------------------------------------------
     Automatic cover art for items and recommendations without an image
     ------------------------------------------------------------------------ */
  function addCoverImage(cover, url) {
    if (!url || cover.querySelector(".cover-img")) { return; }
    var img = document.createElement("img");
    img.className = "cover-img";
    img.alt = "";
    img.loading = "lazy";
    img.referrerPolicy = "no-referrer";
    img.src = url;
    cover.appendChild(img);
    // A recommendation saved to the wishlist keeps the cover that was found.
    var card = cover.closest(".item-card");
    var field = card && card.querySelector('input[name="image_url"]');
    if (field && !field.value) { field.value = url; }
  }

  async function fetchCover(cover) {
    var url;
    if (cover.getAttribute("data-cover-auto") === "item") {
      url = "/api/items/" + cover.getAttribute("data-item-id") + "/cover";
      var saved = await postJSON(url);
      return saved.image_url;
    }
    var params = new URLSearchParams({
      type: cover.getAttribute("data-type"),
      title: cover.getAttribute("data-cover-title") || "",
      creator: cover.getAttribute("data-cover-creator") || "",
      year: cover.getAttribute("data-cover-year") || "",
    });
    var found = await getJSON("/api/metadata/cover?" + params.toString());
    return found.image_url;
  }

  (function loadMissingCovers() {
    var queue = Array.prototype.slice.call(document.querySelectorAll(".cover[data-cover-auto]"));
    if (!queue.length) { return; }
    // A few requests at a time keeps the metadata providers' rate limits happy.
    function next() {
      var cover = queue.shift();
      if (!cover) { return; }
      fetchCover(cover)
        .then(function (url) { addCoverImage(cover, url); })
        .catch(function () { /* keep the styled placeholder */ })
        .then(next);
    }
    for (var i = 0; i < 3; i++) { next(); }
  })();

  /* ------------------------------------------------------------------------
     Show / hide password: <button data-password-toggle="#password">
     ------------------------------------------------------------------------ */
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

  /* ------------------------------------------------------------------------
     Charts: tooltip layer, table-view toggle, in-segment label fitting
     ------------------------------------------------------------------------ */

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
    var left = Math.min(Math.max(rect.left + rect.width / 2, 70), window.innerWidth - 70);
    el.style.left = left + "px";
    el.style.top = Math.max(rect.top, 56) + "px";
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
