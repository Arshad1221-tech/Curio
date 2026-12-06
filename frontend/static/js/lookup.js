/* ==========================================================================
   Curio — add / edit item flow
   1. choose a type  2. search online as you type  3. pick a result to fill the
   details (or enter them by hand)  4. make it yours. Steps 3–4 appear once a
   result is chosen; editing and server errors show everything straight away.
   Searches go through the server (/api/metadata/*) so API keys stay private.
   ========================================================================== */
(function () {
  "use strict";

  var form = document.querySelector("form[data-lookup]");
  var Curio = window.Curio;
  if (!form || !Curio) { return; }

  var SOURCES = { book: "Google Books", movie: "TMDB", tv: "TMDB", song: "iTunes", album: "iTunes" };
  var NOUNS = { book: "books", movie: "movies", tv: "TV shows", song: "songs", album: "albums" };
  var SEARCH_DELAY = 400; // ms after the last keystroke
  var editing = form.getAttribute("data-editing") === "true";
  var unavailable = (form.getAttribute("data-unavailable") || "").split(",").filter(Boolean);

  var panel = document.getElementById("lookup-panel");
  var controls = document.getElementById("lookup-controls");
  var queryInput = document.getElementById("lookup-query");
  var resultsBox = document.getElementById("lookup-results");
  var statusBox = document.getElementById("lookup-status");
  var sourceLabel = document.getElementById("lookup-source");
  var creatorLabel = document.getElementById("creator-label");
  var preview = document.getElementById("lookup-preview");
  var manualButton = form.querySelector("[data-manual-entry]");

  // Fields a search result fills in (rating, status, tags and notes are never touched).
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
    return Object.prototype.hasOwnProperty.call(SOURCES, type) && unavailable.indexOf(type) === -1;
  }

  /** Show steps 3–4 (details and personal fields). */
  function reveal() {
    form.setAttribute("data-stage", "details");
  }

  function scrollTo(el) {
    if (el) { el.scrollIntoView({ behavior: Curio.reducedMotion() ? "auto" : "smooth", block: "start" }); }
  }

  /* --- Type ----------------------------------------------------------------- */
  function refreshForType() {
    var type = currentType();
    latestSearch++; // drop any search still running for the previous type
    clearTimeout(searchTimer);
    resultsBox.replaceChildren();

    var radio = form.querySelector('input[name="media_type"]:checked');
    if (creatorLabel && radio) { creatorLabel.textContent = radio.getAttribute("data-creator-label") || "Creator"; }
    queryInput.placeholder = NOUNS[type] ? "Search " + NOUNS[type] + " by title…" : "Search by title…";

    if (!SOURCES[type]) {
      // "Other" has no online source: go straight to the details.
      panel.hidden = true;
      reveal();
      return;
    }
    panel.hidden = false;
    sourceLabel.textContent = SOURCES[type];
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

  /* --- Results --------------------------------------------------------------- */
  function skeleton(count) {
    var nodes = [];
    for (var i = 0; i < count; i++) {
      var card = document.createElement("div");
      card.setAttribute("aria-hidden", "true");
      card.innerHTML = '<div class="skeleton skeleton-cover"></div><div class="skeleton skeleton-line"></div><div class="skeleton skeleton-line" style="width:60%"></div>';
      nodes.push(card);
    }
    resultsBox.replaceChildren.apply(resultsBox, nodes);
  }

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
    setStatus("Searching " + SOURCES[type] + "…");
    skeleton(6);
    try {
      var data = await Curio.getJSON("/api/metadata/search?type=" + encodeURIComponent(type) + "&q=" + encodeURIComponent(query) + "&limit=12");
      if (mine !== latestSearch) { return; } // the user kept typing or changed the type
      if (!data.results.length) {
        resultsBox.replaceChildren();
        setStatus("No matches found. Try different words, or enter the details yourself.", "warning");
        return;
      }
      resultsBox.replaceChildren.apply(resultsBox, data.results.map(buildResult));
      setStatus(data.results.length + " result" + (data.results.length === 1 ? "" : "s") + " from " + SOURCES[type] + ". Pick one to fill in the details.");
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

  /* --- Filling the form ---------------------------------------------------------- */
  function setField(id, value, overwriteWithEmpty) {
    var field = document.getElementById(id);
    if (!field) { return; }
    if (value === null || value === undefined) { value = ""; }
    if (Array.isArray(value)) { value = value.join(", "); }
    if (String(value).trim() === "" && !overwriteWithEmpty) { return; }
    field.value = value;
    field.dispatchEvent(new Event("input", { bubbles: true }));
  }

  /**
   * replace=true  (a result was picked): every lookup field is replaced, so nothing
   *               from a previously picked result is left behind.
   * replace=false (extra details arrived): only fill in values the details provide.
   */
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
    document.getElementById("preview-type").appendChild(document.createTextNode(type.label + " · " + (SOURCES[result.media_type] || "")));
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
    setStatus("Filled in from " + SOURCES[result.media_type] + ". Fetching extra details…");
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

  // Never send a half-hidden form: if steps 3–4 are still hidden, reveal them instead.
  form.addEventListener("submit", function (event) {
    if (form.getAttribute("data-stage") !== "details") {
      event.preventDefault();
      reveal();
    }
  });

  /* --- Start ------------------------------------------------------------------------ */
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
})();
