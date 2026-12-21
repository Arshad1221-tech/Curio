(function (Curio) {
  "use strict";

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

  // Show placeholders for broken artwork.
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
