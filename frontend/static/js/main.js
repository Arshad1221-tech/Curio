/* Shared interface helpers. */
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
  };
})();
