/* Curio interface script.

   1. Helpers            6. Navigation          11. Recommendations
   2. Messages & forms   7. Dashboard charts    12. Start
   3. Covers             8. Collections & passwords
   4. Controls           9. Items
   5. Motion            10. Discover

   Each start function returns early on pages without its elements. */
(function () {
  "use strict";

  /* ============================================================
     1. Helpers
     ============================================================ */
  const root = document.documentElement;
  const motion = root.classList.contains("motion"); // set in base.html
  const MEDIA = {
    book: { label: "Book", icon: "bi-book", noun: "books", source: "Google Books" },
    movie: { label: "Movie", icon: "bi-film", noun: "movies", source: "TMDB" },
    tv: { label: "TV Show", icon: "bi-tv", noun: "TV shows", source: "TMDB" },
    song: { label: "Song", icon: "bi-music-note-beamed", noun: "songs", source: "iTunes" },
    album: { label: "Album", icon: "bi-vinyl", noun: "albums", source: "iTunes" },
    other: { label: "Other", icon: "bi-stars" },
  };

  const find = (selector, scope = document) => scope.querySelector(selector);
  const findAll = (selector, scope = document) => [...scope.querySelectorAll(selector)];
  const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const byline = (item) => [item.creator, item.release_year].filter(Boolean).join(" · ");
  const plural = (count, noun) => `${count} ${noun}${count === 1 ? "" : "s"}`;

  /** Create an element. Text children are never parsed as HTML. */
  function el(tag, attributes = {}, ...children) {
    const node = document.createElement(tag);
    Object.entries(attributes).forEach(([name, value]) => {
      if (value !== undefined && value !== null && value !== false) { node.setAttribute(name, value === true ? "" : value); }
    });
    node.append(...children.filter(Boolean));
    return node;
  }

  const icon = (name) => el("i", { class: "bi " + name, "aria-hidden": "true" });

  /** Handle an event on any present or future element matching selector. */
  function on(type, selector, handler) {
    document.addEventListener(type, (event) => {
      const target = event.target.closest && event.target.closest(selector);
      if (target) { handler(event, target); }
    });
  }

  function debounce(fn, wait) {
    let timer = null;
    const later = (...args) => {
      clearTimeout(timer);
      timer = setTimeout(() => fn(...args), wait);
    };
    later.cancel = () => clearTimeout(timer);
    return later;
  }

  /* Storage can be full or switched off, so failures are ignored. */
  function load(storage, key, fallback) {
    try { return JSON.parse(window[storage].getItem(key)) || fallback; } catch (e) { return fallback; }
  }
  function save(storage, key, value) {
    try { window[storage].setItem(key, typeof value === "string" ? value : JSON.stringify(value)); } catch (e) { /* ignored */ }
  }
  function loadText(key) {
    try { return localStorage.getItem(key); } catch (e) { return null; }
  }

  /** Fetch JSON or throw an Error with the server's message. */
  async function fetchJSON(url, options, fallbackMessage) {
    const response = await fetch(url, options);
    const data = await response.json().catch(() => ({}));
    if (response.ok) { return data; }
    const detail = Array.isArray(data.detail) ? data.detail[0] && data.detail[0].msg : data.detail;
    throw new Error(typeof detail === "string" ? detail : fallbackMessage || `Request failed (${response.status}).`);
  }

  const getJSON = (url, signal) => fetchJSON(url, { headers: { Accept: "application/json" }, signal });
  const csrfToken = () => find('meta[name="csrf-token"]').content;
  const postJSON = (url) => fetchJSON(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRF-Token": csrfToken() },
    body: "{}",
  }, "Something went wrong. Please try again.");

  /** Submit a form in the background. Resolves with null when the session has ended. */
  async function submitForm(form) {
    const response = await fetch(form.action, {
      method: "POST",
      headers: { Accept: "text/html,application/xhtml+xml" },
      body: new URLSearchParams(new FormData(form)),
    });
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    if (redirectedToLogin(response)) { return null; }
    return { ok: response.ok, path: new URL(response.url).pathname, page };
  }

  function redirectedToLogin(response) {
    const expired = new URL(response.url, window.location.href).pathname === "/login";
    if (expired) { window.location.href = response.url; }
    return expired;
  }

  /* ============================================================
     2. Messages and forms: toasts, confirmations, double clicks
     ============================================================ */
  const TOAST_ICONS = {
    success: "bi-check-circle-fill",
    danger: "bi-exclamation-octagon-fill",
    warning: "bi-exclamation-triangle-fill",
    info: "bi-info-circle-fill",
  };

  function dismissToast(toast) {
    toast.classList.add("is-leaving");
    setTimeout(() => toast.remove(), reducedMotion() ? 0 : 220);
  }

  function showToast(message, variant = "success") {
    const stack = find("#toast-stack");
    if (!message) { return; }
    if (!TOAST_ICONS[variant]) { variant = "success"; }
    const toast = el("div", { class: "toast-card", "data-variant": variant, role: variant === "danger" ? "alert" : "status" },
      el("i", { class: `bi ${TOAST_ICONS[variant]} toast-icon`, "aria-hidden": "true" }),
      el("div", { class: "toast-message" }, message),
      el("button", { type: "button", class: "toast-close", "aria-label": "Dismiss", "data-toast-close": true }, icon("bi-x-lg")));
    stack.append(toast);
    while (stack.children.length > 4) { stack.firstElementChild.remove(); }

    if (variant === "danger" || variant === "warning") { return; } // problems stay until dismissed
    let timer = setTimeout(() => dismissToast(toast), 5000);
    ["mouseenter", "focusin"].forEach((type) => toast.addEventListener(type, () => clearTimeout(timer)));
    toast.addEventListener("mouseleave", () => {
      clearTimeout(timer);
      timer = setTimeout(() => dismissToast(toast), 2500);
    });
  }

  /** Messages the server wrote into a page. */
  const flashesIn = (page) => findAll("[data-flash]", page).map((flash) => ({
    message: find(".toast-message", flash).textContent.trim(),
    variant: flash.dataset.variant,
  }));

  function startMessages() {
    on("click", "[data-toast-close]", (event, button) => dismissToast(button.closest(".toast-card")));
    // Replace server messages with toasts so that screen readers announce them.
    const flashes = flashesIn(document);
    findAll("[data-flash]").forEach((flash) => flash.remove());
    flashes.forEach((flash) => showToast(flash.message, flash.variant));

    // Keep Bootstrap dialogs above their backdrop.
    findAll(".modal").forEach((modal) => document.body.append(modal));
    // Re-open a dialog whose form came back with errors.
    findAll(".modal[data-open-on-load]").forEach((modal) => window.bootstrap.Modal.getOrCreateInstance(modal).show());
  }

  function confirmDialog(message, title, label) {
    if (!window.bootstrap) { return Promise.resolve(window.confirm(message)); }
    const dialog = find("#confirm-modal");
    const ok = find("#confirm-ok");
    find("#confirm-title").textContent = title || "Are you sure?";
    find("#confirm-message").textContent = message;
    ok.textContent = label || "Confirm";
    const modal = window.bootstrap.Modal.getOrCreateInstance(dialog);
    return new Promise((resolve) => {
      let confirmed = false;
      ok.onclick = () => { confirmed = true; modal.hide(); };
      dialog.addEventListener("shown.bs.modal", () => find("#confirm-cancel").focus(), { once: true });
      dialog.addEventListener("hidden.bs.modal", () => resolve(confirmed), { once: true });
      modal.show();
    });
  }

  function startForms() {
    // <form data-confirm="Message" data-confirm-title="…" data-confirm-label="Delete">
    document.addEventListener("submit", async (event) => {
      const form = event.target;
      const { confirm, confirmTitle, confirmLabel } = form.dataset;
      if (!confirm) { return; }
      if (form.dataset.confirmed) { delete form.dataset.confirmed; return; }
      event.preventDefault();
      event.stopImmediatePropagation();
      const submitter = event.submitter;
      if (await confirmDialog(confirm, confirmTitle, confirmLabel)) {
        form.dataset.confirmed = "1";
        form.requestSubmit(submitter);
      }
    }, true);

    // Ignore double clicks.
    document.addEventListener("submit", (event) => {
      const form = event.target;
      if (event.defaultPrevented || form.method !== "post" || form.matches("[data-ajax-save]")) { return; }
      if (form.dataset.submitting) { event.preventDefault(); return; }
      form.dataset.submitting = "true";
      const submitter = event.submitter;
      // Disable buttons after the browser collects their values.
      setTimeout(() => {
        const buttons = findAll('button[type="submit"]:not(:disabled)', form);
        buttons.forEach((button) => { button.disabled = true; button.dataset.disabledWhileSending = ""; });
        const busy = form.contains(submitter) ? submitter : buttons[buttons.length - 1];
        if (busy) { busy.setAttribute("aria-busy", "true"); }
      }, 0);
    });
    // Restore buttons after back navigation.
    window.addEventListener("pageshow", (event) => {
      if (!event.persisted) { return; }
      findAll("form[data-submitting]").forEach((form) => delete form.dataset.submitting);
      findAll("[data-disabled-while-sending]").forEach((button) => {
        button.disabled = false;
        delete button.dataset.disabledWhileSending;
        button.removeAttribute("aria-busy");
      });
    });

    // Submit filter forms when a choice changes.
    on("change", "form[data-autosubmit]", (event, form) => {
      if (event.target.matches('select, [type="checkbox"], [type="radio"]')) { form.requestSubmit(); }
    });
  }

  /* ============================================================
     3. Covers: placeholders and lazy lookups
     ============================================================ */
  const coverImage = (url) => el("img", { class: "cover-img", alt: "", loading: "lazy", referrerpolicy: "no-referrer", src: url });

  /** The same markup as the cover macro in components.html. */
  function cover(item, mini = false) {
    const type = MEDIA[item.media_type] ? item.media_type : "other";
    const square = type === "song" || type === "album";
    return el("div", { class: "cover" + (square ? " cover--square" : ""), "data-type": type },
      el("div", { class: "cover-placeholder" + (mini ? " is-mini" : ""), "aria-hidden": "true" },
        icon(MEDIA[type].icon), !mini && el("span", {}, item.title || "")),
      item.image_url && coverImage(item.image_url));
  }

  function addCoverImage(box, url) {
    if (!url || find(".cover-img", box)) { return; }
    box.append(coverImage(url));
    // Forms that save this item must keep the cover that was found.
    const card = box.closest(".rec-card");
    const forms = [card, box.dataset.itemId && find("form[data-quick-update]")].filter(Boolean);
    forms.forEach((form) => {
      const field = find('input[name="image_url"]', form);
      if (field && !field.value) { field.value = url; }
    });
  }

  async function fetchCover(box) {
    const { coverAuto, itemId, type, coverTitle, coverCreator, coverYear } = box.dataset;
    const found = coverAuto === "item"
      ? await postJSON(`/api/items/${itemId}/cover`)
      : await getJSON("/api/metadata/cover?" + new URLSearchParams({ type, title: coverTitle, creator: coverCreator, year: coverYear }));
    return found.image_url;
  }

  // Results are remembered for the session, and at most three lookups run at once.
  const COVERS_KEY = "curio:covers";
  const knownCovers = load("sessionStorage", COVERS_KEY, {});
  const coverQueue = [];
  let coversInFlight = 0;

  function coverKey({ dataset }) {
    if (dataset.coverAuto === "item") { return "item:" + dataset.itemId; }
    return [dataset.type, dataset.coverTitle, dataset.coverCreator, dataset.coverYear].join("|").toLowerCase();
  }

  async function nextCover() {
    if (coversInFlight >= 3 || !coverQueue.length) { return; }
    const box = coverQueue.shift();
    coversInFlight += 1;
    nextCover();
    try {
      const url = await fetchCover(box);
      // The server keeps covers found for saved items, so only remember their misses.
      if (!url || box.dataset.coverAuto !== "item") {
        knownCovers[coverKey(box)] = url || "";
        save("sessionStorage", COVERS_KEY, knownCovers);
      }
      addCoverImage(box, url);
    } catch (error) {
      /* keep the styled placeholder */
    }
    coversInFlight -= 1;
    nextCover();
  }

  const coverObserver = new IntersectionObserver((entries) => {
    entries.filter((entry) => entry.isIntersecting).forEach((entry) => {
      coverObserver.unobserve(entry.target);
      coverQueue.push(entry.target);
      nextCover();
    });
  }, { rootMargin: "320px 320px" });

  function watchCovers(scope = document) {
    findAll(".cover[data-cover-auto]", scope).forEach((box) => {
      const key = coverKey(box);
      if (key in knownCovers) { addCoverImage(box, knownCovers[key]); } else { coverObserver.observe(box); }
    });
  }

  function startCovers() {
    // Error events do not bubble, so broken artwork is caught while capturing.
    document.addEventListener("error", (event) => {
      const image = event.target;
      if (!(image instanceof HTMLImageElement)) { return; }
      if (image.matches("[data-mosaic-img]")) { image.style.visibility = "hidden"; }
      else if (image.matches(".cover-img:not([data-preview-img])")) { image.remove(); }
    }, true);
    watchCovers();
  }

  /* ============================================================
     4. Controls: favourites, copying, ratings, layouts, galleries, tabs
     ============================================================ */
  function startFavourites() {
    on("click", "[data-favourite-toggle]", async (event, button) => {
      event.preventDefault();
      if (button.getAttribute("aria-busy") === "true") { return; }
      button.setAttribute("aria-busy", "true");
      try {
        const { id, is_favourite: active } = await postJSON(`/api/items/${button.dataset.itemId}/favourite`);
        findAll(`[data-favourite-toggle][data-item-id="${id}"]`).forEach((toggle) => {
          toggle.classList.toggle("is-active", active);
          toggle.setAttribute("aria-pressed", active);
          if (toggle.title) { toggle.title = active ? "Remove from favourites" : "Add to favourites"; }
          find("i", toggle).className = active ? "bi bi-heart-fill" : "bi bi-heart";
          const label = find("[data-favourite-label]", toggle);
          if (label) { label.textContent = active ? toggle.dataset.labelOn : toggle.dataset.labelOff; }
        });
        // The item page's quick form must not undo this change.
        const field = find("[data-quick-favourite]");
        if (field) { field.value = active ? "1" : ""; }
        if (active && !reducedMotion()) { celebrate(button); }
        showToast(active ? "Added to favourites" : "Removed from favourites");
      } catch (error) {
        showToast(error.message, "danger");
      } finally {
        button.removeAttribute("aria-busy");
      }
    });
  }

  /** A small ring of sparks around a new favourite. */
  function celebrate(button) {
    button.classList.remove("is-popping");
    void button.offsetWidth; // restart the animation
    button.classList.add("is-popping");
    const sparks = el("span", { class: "fav-burst", "aria-hidden": "true" });
    for (let angle = 0; angle < 360; angle += 45) { sparks.append(el("i", { style: `--a: ${angle}deg` })); }
    button.append(sparks);
    setTimeout(() => sparks.remove(), 800);
  }

  function startControls() {
    // <button data-copy="#input-id">
    on("click", "[data-copy]", async (event, button) => {
      const field = find(button.dataset.copy);
      try {
        await navigator.clipboard.writeText(field.value);
        showToast("Link copied to clipboard");
      } catch (error) {
        field.select();
        showToast("Press Ctrl+C to copy the link", "info");
      }
    });

    // <input data-filter-list="#list"> hides rows that do not match.
    on("input", "[data-filter-list]", (event, input) => {
      const term = input.value.trim().toLowerCase();
      findAll("[data-filter-text]", find(input.dataset.filterList)).forEach((row) => {
        row.classList.toggle("d-none", !row.dataset.filterText.includes(term));
      });
    });

    // Ratings are cleared by choosing the hidden empty radio.
    on("click", "[data-clear-rating]", (event, button) => {
      const none = find('input[name="rating"][value=""]', find(button.dataset.clearRating));
      none.checked = true;
      none.dispatchEvent(new Event("change", { bubbles: true }));
    });
    on("change", '.star-input-wrap input[name="rating"]', (event, radio) => {
      find("[data-clear-rating]", radio.closest(".star-input-wrap")).hidden = radio.value === "";
    });

    // Sticky headers get a hairline once the page scrolls.
    findAll("[data-scroll-header]").forEach((header) => {
      const update = () => header.classList.toggle("is-scrolled", window.scrollY > 4);
      window.addEventListener("scroll", update, { passive: true });
      update();
    });
  }

  /** Animate cards from their old positions to their new ones. */
  function flip(container, change) {
    const cards = [...container.children].slice(0, 48);
    const before = cards.map((card) => card.getBoundingClientRect());
    change();
    if (reducedMotion()) { return; }
    cards.forEach((card, i) => {
      const after = card.getBoundingClientRect();
      const x = before[i].left - after.left;
      const y = before[i].top - after.top;
      const offScreen = after.bottom < 0 || after.top > window.innerHeight;
      if (offScreen || (Math.abs(x) < 1 && Math.abs(y) < 1)) { return; }
      card.animate(
        [{ transform: `translate(${x}px, ${y}px)`, opacity: 0.6 }, { transform: "none", opacity: 1 }],
        { duration: 420, easing: "cubic-bezier(0.16, 1, 0.3, 1)", delay: Math.min(i, 12) * 12 }
      );
    });
  }

  /* The grid or list choice is remembered. */
  function startLayoutSwitch() {
    const group = find("[data-layout-switch]");
    if (!group) { return; }
    const key = "curio:layout:" + group.dataset.layoutSwitch;
    const target = find(group.dataset.layoutTarget); // missing when no items match

    function show(layout) {
      if (target) { target.classList.toggle("is-list", layout === "list"); }
      findAll("[data-layout]", group).forEach((button) => button.setAttribute("aria-pressed", button.dataset.layout === layout));
    }

    show(loadText(key) || "grid");
    group.addEventListener("click", (event) => {
      const button = event.target.closest("[data-layout]");
      if (!button) { return; }
      const { layout } = button.dataset;
      if (target) { flip(target, () => show(layout)); } else { show(layout); }
      save("localStorage", key, layout);
    });
  }

  function startScrollers(scope = document) {
    findAll("[data-scroller]", scope).forEach((scroller) => {
      const track = find("[data-scroller-track]", scroller);
      const [previous, next] = findAll("[data-scroll]", scroller);
      function update() {
        previous.disabled = track.scrollLeft <= 2;
        next.disabled = track.scrollLeft >= track.scrollWidth - track.clientWidth - 2;
      }
      [previous, next].forEach((button) => button.addEventListener("click", () => {
        track.scrollBy({ left: Number(button.dataset.scroll) * track.clientWidth * 0.85, behavior: reducedMotion() ? "auto" : "smooth" });
      }));
      track.addEventListener("scroll", debounce(update, 60), { passive: true });
      new ResizeObserver(update).observe(track);
      update();
    });
  }

  /* The profile tabs follow the URL hash. */
  function startTabs() {
    const list = find("[data-tabs]");
    if (!list) { return; }
    const tabs = findAll("[data-tab]", list);

    function select(name) {
      if (!tabs.some((tab) => tab.dataset.tab === name)) { return; }
      tabs.forEach((tab) => {
        const active = tab.dataset.tab === name;
        tab.setAttribute("aria-selected", active);
        tab.tabIndex = active ? 0 : -1;
        document.getElementById(tab.getAttribute("aria-controls")).toggleAttribute("data-tab-inactive", !active);
      });
      document.dispatchEvent(new CustomEvent("curio:tab", { detail: name }));
    }

    function choose(tab) {
      select(tab.dataset.tab);
      history.replaceState(null, "", "#" + tab.dataset.tab);
    }

    list.addEventListener("click", (event) => {
      const tab = event.target.closest("[data-tab]");
      if (!tab) { return; }
      event.preventDefault();
      choose(tab);
    });
    list.addEventListener("keydown", (event) => {
      const step = { ArrowRight: 1, ArrowLeft: tabs.length - 1 }[event.key];
      const index = tabs.indexOf(document.activeElement);
      if (!step || index === -1) { return; }
      const next = tabs[(index + step) % tabs.length];
      choose(next);
      next.focus();
    });
    const followHash = () => select(window.location.hash.slice(1));
    window.addEventListener("hashchange", followHash);
    tabs.forEach((tab) => { tab.tabIndex = tab.getAttribute("aria-selected") === "true" ? 0 : -1; });
    followHash();
  }

  /* ============================================================
     5. Motion: counters, reveals, sidebar marker, page transitions, tilt
     ============================================================ */
  function countUp(number) {
    if (number.dataset.counted) { return; }
    number.dataset.counted = "true";
    const text = number.dataset.countUp;
    const decimals = (text.split(".")[1] || "").length;
    const final = number.textContent;
    let start = null;
    function frame(now) {
      if (start === null) { start = now; }
      const progress = Math.min(1, (now - start) / 1100);
      const eased = 1 - Math.pow(1 - progress, 4);
      number.textContent = progress < 1 ? (Number(text) * eased).toFixed(decimals) : final;
      if (progress < 1) { requestAnimationFrame(frame); }
    }
    number.textContent = (0).toFixed(decimals);
    requestAnimationFrame(frame);
  }

  function reveal(element) {
    // Number the marks of a chart so that they grow one after another.
    if (element.matches("[data-chart]")) {
      findAll(".hbars, .colchart-plot, .thinbar, .donut", element).forEach((group) => {
        findAll(".hbar-fill, .colchart-bar, .thinbar > span, .donut-seg", group).forEach((mark, i) => mark.style.setProperty("--i", Math.min(i, 12)));
      });
    }
    element.classList.add("is-in");
    if (!motion) { return; } // numbers simply stay as written
    if (element.matches("[data-count-up]")) { countUp(element); }
    findAll("[data-count-up]", element).forEach(countUp);
  }

  /** Sections marked data-animate appear on scroll; children of data-stagger follow in reading order. */
  function startReveals() {
    const TARGETS = "[data-animate], [data-stagger], [data-chart], [data-count-up]";

    if (!motion) {
      findAll(TARGETS).forEach(reveal);
      findAll("[data-stagger] > *").forEach((child) => child.classList.add("is-in"));
      return;
    }

    const arrivals = (entries, observer) => entries.filter((entry) => entry.isIntersecting).map((entry) => {
      observer.unobserve(entry.target);
      return entry.target;
    });
    const sections = new IntersectionObserver((entries) => arrivals(entries, sections).forEach(reveal), { rootMargin: "0px 0px -6% 0px" });
    const cards = new IntersectionObserver((entries) => {
      const position = (card) => card.getBoundingClientRect();
      arrivals(entries, cards)
        .sort((a, b) => (position(a).top - position(b).top) || (position(a).left - position(b).left))
        .forEach((card, i) => {
          card.style.setProperty("--i", Math.min(i, 10));
          card.classList.add("is-in");
          findAll("[data-count-up]", card).forEach(countUp);
        });
    }, { rootMargin: "0px 0px -4% 0px" });

    const watchCard = (card) => { if (!card.classList.contains("is-in")) { cards.observe(card); } };
    function watch(element) {
      if (!element.matches("[data-stagger]")) { sections.observe(element); return; }
      [...element.children].forEach(watchCard);
      element.classList.add("is-in");
    }

    findAll(TARGETS).forEach(watch);
    // Watch search results and suggestions that arrive later.
    new MutationObserver((mutations) => {
      mutations.flatMap((mutation) => [...mutation.addedNodes]).filter((node) => node instanceof Element).forEach((node) => {
        if (node.parentElement && node.parentElement.matches("[data-stagger]")) { watchCard(node); }
        if (node.matches(TARGETS)) { watch(node); }
        findAll(TARGETS, node).forEach(watch);
      });
    }).observe(document.body, { childList: true, subtree: true });
    window.curioReady = true; // base.html shows everything at once if this is never set
  }

  /* The marker glides from the previous page's sidebar link to the current one. */
  function startSidebarMarker() {
    const sidebar = find(".sidebar");
    if (!sidebar) { return; }
    const marker = find(".nav-marker", sidebar);
    const KEY = "curio:nav-marker";

    function position() {
      const link = find('.nav-item-link[aria-current="page"]', sidebar);
      if (!link || !link.getClientRects().length) { return null; }
      const box = sidebar.getBoundingClientRect();
      const rect = link.getBoundingClientRect();
      return { x: rect.left - box.left, y: rect.top - box.top + sidebar.scrollTop, w: rect.width, h: rect.height };
    }

    function place(target, animate) {
      sidebar.classList.toggle("has-marker", Boolean(target));
      if (!target) { return; }
      marker.classList.toggle("is-instant", !animate);
      Object.assign(marker.style, { transform: `translate(${target.x}px, ${target.y}px)`, width: target.w + "px", height: target.h + "px" });
    }

    const current = position();
    const previous = load("sessionStorage", KEY, null);
    if (motion && current && previous && Math.abs(previous.y - current.y) > 2 && Math.abs(previous.w - current.w) < 4) {
      place(previous, false);
      void marker.offsetWidth; // commit the starting point before gliding
      requestAnimationFrame(() => place(current, true));
    } else {
      place(current, false);
    }

    window.addEventListener("pagehide", () => {
      const last = position();
      if (last) { save("sessionStorage", KEY, last); }
    });
    window.addEventListener("resize", debounce(() => place(position(), false), 120));
    document.addEventListener("curio:tab", () => place(position(), true));
    // Collapsing the sidebar changes the size of every link.
    new MutationObserver(() => setTimeout(() => place(position(), false), 340)).observe(root, { attributes: true, attributeFilter: ["class"] });
  }

  function startPageTransitions() {
    let timer = null;
    on("click", "a[href]", (event, link) => {
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) { return; }
      const url = new URL(link.getAttribute("href"), window.location.href);
      if (link.hasAttribute("target") || url.origin !== window.location.origin || url.pathname.endsWith(".pdf")) { return; }
      if (url.pathname === window.location.pathname && url.search === window.location.search) { return; } // same page or #anchor
      root.classList.add("is-leaving");
      clearTimeout(timer);
      // Never leave the current page looking stuck when the next one is slow.
      timer = setTimeout(() => root.classList.remove("is-leaving"), 4000);
    });
    window.addEventListener("pageshow", () => root.classList.remove("is-leaving"));
  }

  /* Artwork tilts towards a mouse pointer. */
  function startTilt() {
    if (!motion || !window.matchMedia("(hover: hover) and (pointer: fine)").matches) { return; }
    let tilted = null;
    let frame = null;

    function release() {
      if (!tilted) { return; }
      tilted.style.removeProperty("--rx");
      tilted.style.removeProperty("--ry");
      tilted.classList.remove("is-tilting");
      tilted = null;
    }

    document.addEventListener("pointermove", (event) => {
      const art = event.target.closest && event.target.closest("[data-tilt]");
      if (art !== tilted) { release(); }
      tilted = art;
      if (!art || frame) { return; }
      frame = requestAnimationFrame(() => {
        frame = null;
        if (!tilted) { return; }
        const rect = tilted.getBoundingClientRect();
        const x = (event.clientX - rect.left) / rect.width;
        const y = (event.clientY - rect.top) / rect.height;
        tilted.style.setProperty("--rx", ((0.5 - y) * 7).toFixed(2) + "deg");
        tilted.style.setProperty("--ry", ((x - 0.5) * 9).toFixed(2) + "deg");
        tilted.style.setProperty("--gx", (x * 100).toFixed(1) + "%");
        tilted.style.setProperty("--gy", (y * 100).toFixed(1) + "%");
        tilted.classList.add("is-tilting");
      });
    }, { passive: true });
    document.addEventListener("pointerleave", release);
  }

  /* ============================================================
     6. Navigation: sidebar and global search
     ============================================================ */
  function startSidebar() {
    const toggle = find("[data-sidebar-toggle]");
    if (!toggle) { return; }

    function update() {
      const collapsed = root.classList.contains("sidebar-collapsed");
      toggle.setAttribute("aria-expanded", !collapsed);
      find("[data-sidebar-toggle-label]", toggle).textContent = collapsed ? "Expand sidebar" : "Collapse sidebar";
      if (!window.bootstrap) { return; }
      // Labels are hidden while collapsed, so the links get tooltips.
      findAll(".sidebar [data-tooltip]").forEach((link) => {
        const tooltip = window.bootstrap.Tooltip.getInstance(link);
        if (collapsed && !tooltip) {
          new window.bootstrap.Tooltip(link, { title: link.dataset.tooltip, placement: "right", trigger: "hover focus" });
        } else if (!collapsed && tooltip) {
          tooltip.dispose();
        }
      });
    }

    toggle.addEventListener("click", () => {
      const collapsed = root.classList.toggle("sidebar-collapsed");
      save("localStorage", "curio:sidebar", collapsed ? "collapsed" : "expanded");
      update();
    });
    update();

    // Profile and Settings are tabs of one page.
    document.addEventListener("curio:tab", (event) => {
      ["profile", "settings"].forEach((name) => {
        const link = find(`.sidebar [data-nav="${name}"]`);
        if (event.detail === name) { link.setAttribute("aria-current", "page"); } else { link.removeAttribute("aria-current"); }
      });
    });
  }

  function startGlobalSearch() {
    const form = find("[data-global-search]");
    if (!form) { return; }
    const input = find('input[type="search"]', form);
    const panel = find(".search-panel", form);
    const topbar = form.closest(".topbar");
    const toggle = find("[data-search-toggle]");
    const RECENT_KEY = "curio:recent-searches";
    let options = [];
    let active = -1;
    let request = null;

    const recentSearches = () => load("localStorage", RECENT_KEY, []);
    function remember() {
      const query = input.value.trim();
      if (!query) { return; }
      const others = recentSearches().filter((recent) => recent.toLowerCase() !== query.toLowerCase());
      save("localStorage", RECENT_KEY, [query, ...others].slice(0, 5));
    }

    function openPanel() {
      panel.hidden = false;
      input.setAttribute("aria-expanded", "true");
    }
    function closePanel() {
      panel.hidden = true;
      input.setAttribute("aria-expanded", "false");
      setActive(-1);
    }
    function setActive(index) {
      active = index;
      options.forEach((option, i) => {
        option.classList.toggle("is-active", i === index);
        option.setAttribute("aria-selected", i === index);
      });
      if (index === -1) { input.removeAttribute("aria-activedescendant"); return; }
      input.setAttribute("aria-activedescendant", options[index].id);
      options[index].scrollIntoView({ block: "nearest" });
    }

    /* Pieces of the panel */
    const heading = (text) => el("div", { class: "search-group-label", role: "presentation" }, text);
    const note = (text) => el("div", { class: "search-message", role: "presentation" }, text);
    const divider = () => el("div", { class: "search-divider", role: "presentation" });
    const iconBox = (name) => el("span", { class: "search-option-icon" }, icon(name));
    function option(href, title, meta, visual, extra) {
      const link = el("a", { class: "search-option", href, role: "option", "aria-selected": "false", tabindex: "-1" },
        visual,
        el("span", { class: "search-option-text" },
          el("span", { class: "search-option-title" }, title),
          meta && el("span", { class: "search-option-meta" }, meta)),
        extra);
      link.addEventListener("mousedown", (event) => event.preventDefault()); // keep focus in the input
      link.addEventListener("click", remember);
      return link;
    }

    function render(...nodes) {
      panel.replaceChildren(...nodes);
      options = findAll(".search-option", panel);
      options.forEach((link, i) => { link.id = "global-option-" + i; });
      setActive(-1);
      openPanel();
    }

    function renderIdle() {
      const recent = recentSearches().map((query) => option("/items?q=" + encodeURIComponent(query), query, null, iconBox("bi-clock-history")));
      render(
        ...(recent.length ? [heading("Recent searches"), ...recent, divider()] : []),
        heading("Jump to"),
        option("/items?favourites=1", "Favourites", "Everything you’ve hearted", iconBox("bi-heart")),
        option("/items?status=in_progress", "In progress", "What you’re reading, watching and listening to", iconBox("bi-hourglass-split")),
        option("/items?status=wishlist", "Wishlist", "Saved for later", iconBox("bi-bookmark")));
    }

    function renderResults(query, items) {
      const matches = items.slice(0, 6).map((item) => option("/items/" + item.id, item.title,
        [(MEDIA[item.media_type] || {}).label, byline(item)].filter(Boolean).join(" · "),
        el("span", { class: "search-option-thumb" }, cover(item, true))));
      const search = "?q=" + encodeURIComponent(query);
      render(
        heading("In your library"),
        ...(matches.length ? matches : [note("No matches in your library.")]),
        divider(),
        option("/items" + search, `See all results for “${query}”`, null, iconBox("bi-search"), el("kbd", { "aria-hidden": "true" }, "Enter")),
        option("/discover" + search, `Search online for “${query}”`, "Books, films, shows and music", iconBox("bi-globe2")));
    }

    const search = debounce(async () => {
      const query = input.value.trim();
      if (request) { request.abort(); }
      if (!query) { renderIdle(); return; }
      const mine = request = new AbortController();
      try {
        const items = await getJSON("/api/items?q=" + encodeURIComponent(query), mine.signal);
        if (mine === request && !mine.signal.aborted && document.activeElement === input) { renderResults(query, items); }
      } catch (error) {
        if (!mine.signal.aborted) { render(note("Search is unavailable right now.")); }
      }
    }, 180);

    input.addEventListener("input", () => {
      const query = input.value.trim();
      form.classList.toggle("has-value", input.value !== "");
      if (query) { render(heading("In your library"), note(`Searching for “${query}”…`)); }
      search();
    });
    input.addEventListener("focus", () => { if (input.value.trim()) { search(); } else { renderIdle(); } });
    // Let clicks on options land before closing.
    input.addEventListener("blur", () => setTimeout(() => { if (!form.contains(document.activeElement)) { closePanel(); } }, 120));

    input.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        openPanel();
        if (!options.length) { return; }
        // Moving past either end returns to the text field (index -1).
        let next = active + (event.key === "ArrowDown" ? 1 : -1);
        if (next >= options.length) { next = -1; } else if (next < -1) { next = options.length - 1; }
        setActive(next);
      } else if (event.key === "Enter" && active >= 0) {
        event.preventDefault();
        remember();
        window.location.href = options[active].href;
      } else if (event.key === "Escape") {
        if (!panel.hidden) { closePanel(); }
        else if (input.value) { input.value = ""; form.classList.remove("has-value"); }
        else { input.blur(); topbar.classList.remove("search-open"); }
      }
    });
    form.addEventListener("submit", (event) => { if (input.value.trim()) { remember(); } else { event.preventDefault(); } });
    document.addEventListener("click", (event) => {
      if (!form.contains(event.target) && !toggle.contains(event.target)) { closePanel(); }
    });

    // On phones the search field drops down below the compact top bar.
    function openOnPhone(open) {
      topbar.classList.toggle("search-open", open);
      toggle.setAttribute("aria-expanded", open);
    }
    toggle.addEventListener("click", () => {
      const open = !topbar.classList.contains("search-open");
      openOnPhone(open);
      if (open) { input.focus(); } else { closePanel(); }
    });

    // "/" or Ctrl/⌘+K focuses the search from anywhere.
    document.addEventListener("keydown", (event) => {
      const typing = event.target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName);
      const shortcut = (event.key === "/" && !typing) || ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k");
      if (!shortcut) { return; }
      event.preventDefault();
      if (window.matchMedia("(max-width: 991.98px)").matches) { openOnPhone(true); }
      input.focus();
      input.select();
    });

    // Keep the library's current search visible in the top bar.
    const current = new URLSearchParams(window.location.search).get("q");
    if (current && window.location.pathname === "/items") {
      input.value = current;
      form.classList.add("has-value");
    }
  }

  /* ============================================================
     7. Dashboard: chart tooltips and table views
     ============================================================ */
  function startCharts() {
    if (!find("[data-chart]")) { return; }
    const tip = el("div", { class: "viz-tip", role: "presentation" },
      el("span", { class: "viz-tip-value" }),
      el("span", { class: "viz-tip-label" }, el("span", { class: "viz-tip-key" }), el("span")));
    const [value, , key, label] = findAll("span", tip);
    document.body.append(tip);

    function showTip(mark) {
      value.textContent = mark.dataset.tipValue;
      label.textContent = mark.dataset.tipLabel;
      key.style.background = getComputedStyle(mark).getPropertyValue("--series").trim();
      const rect = mark.getBoundingClientRect();
      let x = rect.left + rect.width / 2;
      let y = rect.top;
      if (mark.dataset.tipAngle) {
        // Point at the middle of a donut segment, measured clockwise from the top.
        const donut = mark.closest("svg").getBoundingClientRect();
        const angle = Number(mark.dataset.tipAngle) * Math.PI / 180;
        const radius = donut.width * 46 / 120;
        x = donut.left + donut.width / 2 + radius * Math.sin(angle);
        y = donut.top + donut.height / 2 - radius * Math.cos(angle) - 8;
      }
      tip.style.left = Math.min(Math.max(x, 70), window.innerWidth - 70) + "px";
      tip.style.top = Math.max(y, 56) + "px";
      tip.classList.add("is-visible");
    }
    const hideTip = () => tip.classList.remove("is-visible");

    on("pointerover", "[data-tip-value]", (event, mark) => showTip(mark));
    on("pointerout", "[data-tip-value]", (event, mark) => { if (!mark.contains(event.relatedTarget)) { hideTip(); } });
    on("focusin", "[data-tip-value]", (event, mark) => showTip(mark));
    document.addEventListener("focusout", hideTip);
    window.addEventListener("scroll", hideTip, { passive: true });

    // Switch a card between its chart and its table.
    on("click", "[data-view-toggle]", (event, button) => {
      const showTable = button.getAttribute("aria-pressed") !== "true";
      findAll("[data-view]", button.closest("[data-chart]")).forEach((view) => { view.hidden = (view.dataset.view === "table") !== showTable; });
      button.setAttribute("aria-pressed", showTable);
      button.replaceChildren(icon(showTable ? "bi-bar-chart" : "bi-table"), el("span", {}, showTable ? "Chart" : "Table"));
      hideTip();
    });
  }

  /* ============================================================
     8. Collections and passwords
     ============================================================ */
  /** The same rule as the server: case and extra spaces do not matter. */
  const nameKey = (name) => name.normalize("NFKC").trim().split(/\s+/).join(" ").toUpperCase().toLowerCase();

  /* Warn about a duplicate collection name before the form is sent. */
  function startCollectionNames() {
    const input = find("input[data-unique-name]");
    if (!input) { return; }
    const feedback = find(input.dataset.uniqueName);
    const { takenNames, takenNamesUrl } = input.parentElement.dataset;
    const current = nameKey(input.dataset.currentName || "");
    let taken = null;

    async function loadNames() {
      if (taken) { return; }
      const names = takenNames ? JSON.parse(takenNames) : (await getJSON(takenNamesUrl).catch(() => [])).map((collection) => collection.name);
      taken = new Map(names.map((name) => [nameKey(name), name]));
    }

    /** Show the warning and return the name that is already used, if any. */
    function check() {
      const key = nameKey(input.value);
      const clash = taken && key !== current && taken.get(key);
      input.classList.toggle("is-invalid", Boolean(clash));
      if (clash) { input.setAttribute("aria-invalid", "true"); } else { input.removeAttribute("aria-invalid"); }
      feedback.textContent = clash ? `You already have a collection called “${clash}”. Choose a different name.` : "";
      return clash;
    }

    input.addEventListener("focus", loadNames);
    input.addEventListener("input", debounce(async () => {
      // A message from the server described the previous value.
      const stale = find(".invalid-feedback.d-block", input.parentElement);
      if (stale) { stale.remove(); }
      await loadNames();
      check();
    }, 120));
    input.form.addEventListener("submit", (event) => {
      if (!check()) { return; }
      event.preventDefault();
      input.focus();
    });
  }

  function startPasswordToggles() {
    on("click", "[data-password-toggle]", (event, button) => {
      const input = find(button.dataset.passwordToggle);
      const show = input.type === "password";
      const label = show ? "Hide password" : "Show password";
      input.type = show ? "text" : "password";
      button.setAttribute("aria-pressed", show);
      button.setAttribute("aria-label", label);
      button.title = label;
      button.replaceChildren(icon(show ? "bi-eye-slash" : "bi-eye"));
      input.focus();
    });
  }

  /* ============================================================
     9. Items: quick updates and the online lookup form
     ============================================================ */
  /* Save the rating and status on the item page as soon as they change. */
  function startQuickUpdates() {
    const form = find("form[data-quick-update]");
    if (!form) { return; }
    const STATUS_LABELS = { wishlist: "Wishlist", in_progress: "In progress", completed: "Completed" };
    const controls = findAll(`input[form="${form.id}"]`);
    const snapshot = () => Object.fromEntries(controls.filter((input) => input.checked).map((input) => [input.name, input.value]));
    let saved = snapshot();
    let busy = false;
    let queued = null;

    function restore() {
      controls.forEach((input) => { input.checked = input.value === saved[input.name]; });
      find("[data-clear-rating]").hidden = !saved.rating;
    }

    // The page repeats the rating and status in its header and details.
    function updatePage() {
      const label = STATUS_LABELS[saved.status];
      const pill = find("[data-hero-status] .status-pill");
      pill.dataset.status = saved.status;
      pill.textContent = label;
      find("[data-status-text]").textContent = label;
      const stars = [1, 2, 3, 4, 5].map((n) => icon(n <= saved.rating ? "bi-star-fill" : "bi-star"));
      find("[data-hero-rating]").replaceChildren(...(saved.rating
        ? [el("span", { class: "stars", role: "img", "aria-label": `Rated ${saved.rating} out of 5` }, ...stars)] : []));
    }

    async function saveChange(field) {
      if (busy) { queued = field; return; }
      busy = true;
      try {
        const sent = snapshot();
        const result = await submitForm(form);
        if (!result) { return; }
        // Validation errors return the edit form.
        if (!result.ok || result.path.endsWith("/edit")) { throw new Error("Couldn’t save that change. Please try again."); }
        saved = sent;
        updatePage();
        showToast(field === "status" ? "Marked as " + STATUS_LABELS[saved.status]
          : saved.rating ? `Rated ${saved.rating} out of 5` : "Rating cleared");
      } catch (error) {
        restore();
        showToast(error.message, "danger");
      } finally {
        busy = false;
        if (queued) { const next = queued; queued = null; saveChange(next); }
      }
    }

    controls.forEach((input) => input.addEventListener("change", () => saveChange(input.name)));
  }

  /* Loading placeholders while a search runs. */
  function showSkeletons(box) {
    const line = (style) => el("div", { class: "skeleton skeleton-line", style });
    box.replaceChildren(...Array.from({ length: 6 }, () =>
      el("div", { "aria-hidden": "true" }, el("div", { class: "skeleton skeleton-cover" }), line(), line("width:60%"))));
  }

  function setLookupStatus(box, message = "", tone = "") {
    box.textContent = message;
    box.className = "lookup-status" + (tone ? " is-" + tone : "");
  }

  function startLookupForm() {
    const form = find("form[data-lookup]");
    if (!form) { return; }
    const query = find("#lookup-query");
    const results = find("#lookup-results");
    const preview = find("#lookup-preview");
    const title = find("#title");
    const unavailable = form.dataset.unavailable.split(",");
    // Form field -> field in a search result. Ratings, status, tags and notes are never replaced.
    const FIELDS = {
      title: "title", creator: "creator", release_year: "release_year", description: "description",
      genres: "genres", image_url: "image_url", external_source: "source", external_id: "external_id",
      external_url: "external_url", keywords: "keywords",
    };
    let latestSearch = 0;
    let latestSelection = 0;

    const selectedType = () => find('input[name="media_type"]:checked', form);
    const searchSoon = debounce(() => search(true), 400);
    const setStatus = (message, tone) => setLookupStatus(find("#lookup-status"), message, tone);
    const showDetails = () => { form.dataset.stage = "details"; };
    const scrollTo = (element) => element.scrollIntoView({ behavior: reducedMotion() ? "auto" : "smooth", block: "start" });

    /* --- Type */
    function refreshForType() {
      const { value: type, dataset } = selectedType();
      const media = MEDIA[type];
      searchSoon.cancel();
      latestSearch += 1; // drop any search still running for the previous type
      results.replaceChildren();
      find('label[for="creator"]', form).textContent = dataset.creatorLabel;
      query.placeholder = `Search ${media.noun ? media.noun + " " : ""}by title…`;
      find("#lookup-panel").hidden = !media.source;
      if (!media.source) { showDetails(); return; } // "Other" has no online source
      find("#lookup-source").textContent = media.source;
      const missingKey = unavailable.includes(type);
      find("#lookup-controls").hidden = missingKey;
      if (missingKey) {
        setStatus("Movie and TV lookup needs a free TMDB API key in the server’s .env file — you can still enter the details yourself.", "warning");
      } else {
        setStatus();
      }
    }

    /* --- Search */
    async function search(auto) {
      const type = selectedType().value;
      const { source } = MEDIA[type];
      const text = query.value.trim();
      searchSoon.cancel();
      if (!source || unavailable.includes(type)) { return; }
      latestSearch += 1;
      const mine = latestSearch;
      if (text.length < 2) {
        results.replaceChildren();
        if (auto) { setStatus(); } else { setStatus("Type at least two characters to search.", "warning"); }
        return;
      }
      setStatus(`Searching ${source}…`);
      showSkeletons(results);
      try {
        const data = await getJSON("/api/metadata/search?" + new URLSearchParams({ type, q: text, limit: 12 }));
        if (mine !== latestSearch) { return; } // the user kept typing or changed the type
        results.replaceChildren(...data.results.map(resultButton));
        if (data.results.length) {
          setStatus(`${plural(data.results.length, "result")} from ${source}. Pick one to fill in the details.`);
        } else {
          setStatus("No matches found. Try different words, or enter the details yourself.", "warning");
        }
      } catch (error) {
        if (mine !== latestSearch) { return; }
        results.replaceChildren();
        setStatus(error.message, "error");
      }
    }

    function resultButton(result) {
      const button = el("button", { type: "button", class: "lookup-result", "aria-pressed": "false" },
        cover(result),
        el("span", { class: "lookup-result-title" }, result.title),
        el("span", { class: "lookup-result-meta" }, byline(result) || "Details available"));
      button.addEventListener("click", () => choose(result, button));
      return button;
    }

    /* --- Filling the form */
    function fillForm(result, replace) {
      Object.entries(FIELDS).forEach(([id, name]) => {
        const value = [result[name] ?? ""].flat().join(", ");
        if (!value.trim() && !replace) { return; }
        const field = document.getElementById(id);
        field.value = value;
        field.dispatchEvent(new Event("input", { bubbles: true }));
      });
    }

    function showPreview(result) {
      const media = MEDIA[result.media_type];
      find("#preview-cover").replaceChildren(cover(result));
      find("#preview-type").replaceChildren(icon(media.icon), `${media.label} · ${media.source}`);
      find("#preview-title").textContent = result.title;
      find("#preview-meta").textContent = byline(result);
      find("#preview-desc").textContent = result.description || "";
      preview.hidden = false;
    }

    async function choose(result, button) {
      latestSelection += 1;
      const mine = latestSelection;
      fillForm(result, true);
      findAll(".lookup-result", results).forEach((other) => {
        other.classList.toggle("is-selected", other === button);
        other.setAttribute("aria-pressed", other === button);
      });
      showPreview(result);
      showDetails();
      scrollTo(find("#details-step"));
      setStatus(`Filled in from ${MEDIA[result.media_type].source}. Fetching extra details…`);
      try {
        const details = await getJSON("/api/metadata/details?" + new URLSearchParams({ type: result.media_type, source: result.source, id: result.external_id }));
        if (mine !== latestSelection) { return; } // another result was picked meanwhile
        fillForm(details, false);
        showPreview({ ...result, ...details, image_url: details.image_url || result.image_url });
        setStatus("Details filled in — add your rating, tags and notes below.", "success");
      } catch (error) {
        if (mine === latestSelection) { setStatus("Basic details filled in. Extra details were unavailable: " + error.message, "warning"); }
      }
    }

    /* --- Events */
    query.addEventListener("input", searchSoon);
    query.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); search(false); } // never submit the item form from here
    });
    findAll('input[name="media_type"]', form).forEach((radio) => radio.addEventListener("change", () => {
      refreshForType();
      if (query.value.trim().length >= 2) { search(true); }
      find("#image-preview .cover").dataset.type = radio.value;
    }));
    on("click", "[data-manual-entry]", () => {
      showDetails();
      preview.hidden = true;
      title.value = title.value || query.value.trim();
      scrollTo(find("#details-step"));
      title.focus({ preventScroll: true });
    });
    on("click", "[data-change-selection]", () => {
      scrollTo(find("#lookup-panel"));
      query.focus({ preventScroll: true });
    });
    // Reveal hidden fields before submitting.
    form.addEventListener("submit", (event) => {
      if (form.dataset.stage !== "details") { event.preventDefault(); showDetails(); }
    });

    /* --- Start */
    refreshForType();
    const prefill = new URLSearchParams(window.location.search).get("q");
    if (form.dataset.editing !== "true" && prefill) {
      // Arriving from Discover ("Add with details"): search straight away.
      query.value = prefill;
      search(true);
    } else if (!query.value) {
      query.value = title.value;
    }
  }

  /* Show the cover while its URL is edited. */
  function startImagePreview() {
    const input = find("[data-image-preview]");
    if (!input) { return; }
    const box = find(input.dataset.imagePreview);
    const image = find("img", box);
    image.dataset.previewImg = "";
    image.addEventListener("error", () => image.classList.add("d-none"));
    image.addEventListener("load", () => image.classList.remove("d-none"));
    function update() {
      const url = input.value.trim();
      const valid = /^https?:\/\//i.test(url);
      box.classList.toggle("d-none", !valid);
      if (valid && image.getAttribute("src") !== url) { image.src = url; }
    }
    input.addEventListener("input", update);
    update();
  }

  /* ============================================================
     10. Discover: online search
     ============================================================ */
  function startDiscover() {
    const section = find("[data-discover]");
    if (!section) { return; }
    const input = find("#discover-q");
    const results = find("#discover-results");
    const unavailable = section.dataset.unavailable.split(",");
    let latest = 0;

    const selectedType = () => find('input[name="discover-type"]:checked', section).value;
    const setStatus = (message, tone) => setLookupStatus(find("#discover-status"), message, tone);
    const normalise = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
    const updatePlaceholder = () => { input.placeholder = `Search ${MEDIA[selectedType()].noun} by title…`; };

    /* Keep the search in the URL so that it survives a reload. */
    function updateUrl(query, type) {
      const url = new URL(window.location.href);
      if (query) { url.searchParams.set("q", query); url.searchParams.set("type", type); }
      else { url.searchParams.delete("q"); url.searchParams.delete("type"); }
      history.replaceState(null, "", url);
    }

    function wishlistForm(result, query) {
      const fields = {
        csrf_token: csrfToken(),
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
      return el("form", { method: "post", action: "/recommendations/save", "data-ajax-save": true },
        ...Object.entries(fields).map(([name, value]) => el("input", { type: "hidden", name, value: value ?? "" })),
        el("button", { type: "submit", class: "btn btn-sm btn-outline-primary rec-save-btn" }, icon("bi-bookmark-plus"), el("span", {}, "Add to wishlist")));
    }

    function resultCard(result, owned, query) {
      const media = MEDIA[result.media_type];
      const actions = owned
        ? [
          el("span", { class: "pill pill-owned align-self-start" }, icon("bi-check2-circle"), "In your library"),
          el("a", { class: "btn btn-sm btn-secondary", href: "/items/" + owned.id }, "Open item"),
        ]
        : [
          wishlistForm(result, query),
          el("a", { class: "btn btn-sm btn-ghost", href: "/items/new?" + new URLSearchParams({ type: result.media_type, q: result.title }) }, icon("bi-plus-lg"), "Add with details"),
        ];
      return el("article", { class: "rec-card" },
        el("div", { class: "item-card-art" }, cover(result)),
        el("div", { class: "min-w-0" },
          el("span", { class: "type-label" }, icon(media.icon), media.label),
          el("h3", { class: "item-card-title mt-1" }, result.title),
          el("p", { class: "item-card-creator" }, byline(result) || "\u00a0"),
          el("p", { class: "rec-source" }, icon("bi-cloud"), "From " + media.source)),
        el("div", { class: "rec-actions" }, ...actions));
    }

    async function search() {
      const type = selectedType();
      const { source } = MEDIA[type];
      const query = input.value.trim();
      latest += 1;
      const mine = latest;
      updateUrl(query, type);
      if (unavailable.includes(type) || query.length < 2) {
        results.replaceChildren();
        if (unavailable.includes(type)) { setStatus("Movie and TV search needs a TMDB API key in the server’s .env file.", "warning"); }
        else { setStatus(query ? "Type at least two characters." : ""); }
        return;
      }
      setStatus(`Searching ${source}…`);
      showSkeletons(results);
      try {
        const [data, items] = await Promise.all([
          getJSON("/api/metadata/search?" + new URLSearchParams({ type, q: query, limit: 12 })),
          // Matching items mark results that are already saved.
          getJSON("/api/items?" + new URLSearchParams({ type, q: query })).catch(() => []),
        ]);
        if (mine !== latest) { return; }
        const owned = new Map(items.map((item) => [normalise(item.title), item]));
        results.replaceChildren(...data.results.map((result) => resultCard(result, owned.get(normalise(result.title)), query)));
        if (data.results.length) { setStatus(`${plural(data.results.length, "result")} from ${source}.`); }
        else { setStatus(`No matches for “${query}”. Try different words or another type.`, "warning"); }
      } catch (error) {
        if (mine !== latest) { return; }
        results.replaceChildren();
        setStatus(error.message, "error");
      }
    }

    input.addEventListener("input", debounce(search, 400));
    find("[data-discover-form]").addEventListener("submit", (event) => { event.preventDefault(); search(); });
    findAll('input[name="discover-type"]', section).forEach((radio) => radio.addEventListener("change", () => {
      updatePlaceholder();
      if (input.value.trim()) { search(); }
    }));

    // Start from the URL (?q=…&type=…), such as "Search online" in the global search.
    const params = new URLSearchParams(window.location.search);
    const radio = MEDIA[params.get("type")] && document.getElementById("discover-" + params.get("type"));
    if (radio) { radio.checked = true; }
    updatePlaceholder();
    if (params.get("q")) {
      input.value = params.get("q");
      search();
    }
  }

  /* ============================================================
     11. Recommendations: saving and background results
     ============================================================ */
  function startWishlist() {
    document.addEventListener("submit", async (event) => {
      const form = event.target;
      if (!form.matches("form[data-ajax-save]")) { return; }
      event.preventDefault();
      const button = find('[type="submit"]', form);
      button.disabled = true;
      try {
        const result = await submitForm(form);
        if (!result) { return; }
        if (!result.ok) { throw new Error("Couldn't save that right now. Please try again."); }
        const flashes = flashesIn(result.page);
        flashes.forEach((flash) => showToast(flash.message, flash.variant));
        if (flashes.some((flash) => flash.variant === "danger")) { button.disabled = false; return; }
        const owned = flashes.some((flash) => flash.variant === "info");
        form.closest(".rec-card").classList.add("is-saved");
        button.replaceChildren(icon("bi-bookmark-check-fill"), el("span", {}, owned ? "In your library" : "In your wishlist"));
      } catch (error) {
        showToast(error.message, "danger");
        button.disabled = false;
      }
    });
  }

  /* Replace local suggestions with online ones: <div data-fragment-src="/url">. */
  function startSuggestions() {
    findAll("[data-fragment-src]").forEach(async (slot) => {
      const url = slot.dataset.fragmentSrc;
      delete slot.dataset.fragmentSrc;
      try {
        const response = await fetch(url, { headers: { Accept: "text/html" } });
        if (redirectedToLogin(response)) { return; }
        if (!response.ok) { throw new Error("HTTP " + response.status); }
        slot.innerHTML = await response.text(); // rendered and escaped by the server
        slot.classList.add("is-arriving");
        watchCovers(slot);
        startScrollers(slot);
        const note = find("[data-fragment-message]", slot);
        if (note) { showToast(note.dataset.fragmentMessage); }
      } catch (error) {
        const status = find("[data-fragment-status]", slot);
        if (status) {
          status.classList.add("is-error");
          status.lastElementChild.textContent = "Online suggestions couldn’t be loaded right now. The suggestions below are still up to date.";
        }
      }
      slot.setAttribute("aria-busy", "false");
    });
  }

  /* ============================================================
     12. Start
     ============================================================ */
  [
    startMessages, startForms, startCovers,
    startFavourites, startControls, startLayoutSwitch, startScrollers, startTabs,
    startReveals, startSidebarMarker, startPageTransitions, startTilt,
    startSidebar, startGlobalSearch, startCharts,
    startCollectionNames, startPasswordToggles,
    startQuickUpdates, startImagePreview, startLookupForm,
    startDiscover, startWishlist, startSuggestions,
  ].forEach((start) => {
    // A problem in one feature must not stop the others.
    try { start(); } catch (error) { console.error(error); }
  });
})();
