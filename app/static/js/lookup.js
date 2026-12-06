/* ==========================================================================
   Curio - "Find it online" metadata lookup on the add/edit item form.
   Calls /api/metadata/* (server-side proxy) and fills in the form fields.
   ========================================================================== */
(function () {
  "use strict";

  var panel = document.getElementById("lookup-panel");
  if (!panel || !window.Curio) { return; }

  var SOURCES = { book: "Google Books", movie: "TMDB", tv: "TMDB", song: "iTunes", album: "iTunes" };
  var SOURCE_KEYS = { book: "google_books", movie: "tmdb", tv: "tmdb", song: "itunes", album: "itunes" };
  var NOUNS = { book: "books", movie: "movies", tv: "TV shows", song: "songs", album: "albums" };
  var SEARCH_DELAY = 400;  // ms after the last keystroke before searching
  var unavailable = (panel.getAttribute("data-unavailable") || "").split(",").filter(Boolean);

  var typeSelect = document.getElementById("media_type");
  var queryInput = document.getElementById("lookup-query");
  var searchButton = document.getElementById("lookup-button");
  var resultsBox = document.getElementById("lookup-results");
  var statusBox = document.getElementById("lookup-status");
  var sourceLabel = document.getElementById("lookup-source");
  var controls = document.getElementById("lookup-controls");

  function currentType() { return typeSelect ? typeSelect.value : "book"; }

  function setStatus(message, variant) {
    statusBox.textContent = message || "";
    statusBox.className = "small mb-2 " + (variant ? "text-" + variant : "text-muted");
  }

  function refreshForType() {
    var type = currentType();
    latestSearch++;  // drop any search still running for the previous type
    clearTimeout(searchTimer);
    resultsBox.innerHTML = "";
    searchButton.disabled = false;
    queryInput.placeholder = NOUNS[type] ? "Search " + NOUNS[type] + " by title…" : "Search by title…";
    if (!SOURCES[type]) {
      sourceLabel.textContent = "Not available";
      controls.classList.add("d-none");
      setStatus("Online lookup isn't available for “Other” items — just fill in the form below.");
      return;
    }
    sourceLabel.textContent = SOURCES[type];
    if (unavailable.indexOf(type) !== -1) {
      controls.classList.add("d-none");
      setStatus("Movie and TV lookup needs a free TMDB API key. Add it to your .env file (see README), or enter the details manually.", "warning");
      return;
    }
    controls.classList.remove("d-none");
    setStatus("");
  }

  // Fields that a search result fills in (the user's rating, tags and notes are never touched).
  var LOOKUP_FIELDS = {
    title: "title", creator: "creator", release_year: "release_year", description: "description",
    genres: "genres", image_url: "image_url", external_source: "source", external_id: "external_id",
    external_url: "external_url", keywords: "keywords",
  };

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

  function buildResult(result) {
    var button = document.createElement("button");
    button.type = "button";
    button.className = "lookup-result";

    var cover = document.createElement("div");
    cover.className = "cover" + (result.media_type === "song" || result.media_type === "album" ? " cover--square" : "");
    cover.setAttribute("data-type", result.media_type);
    var placeholder = document.createElement("div");
    placeholder.className = "cover-placeholder";
    placeholder.innerHTML = '<i class="bi bi-image"></i>';
    cover.appendChild(placeholder);
    if (result.image_url) {
      var img = document.createElement("img");
      img.className = "cover-img";
      img.src = result.image_url;
      img.alt = "";
      img.loading = "lazy";
      img.referrerPolicy = "no-referrer";
      cover.appendChild(img);
    }

    var text = document.createElement("div");
    text.className = "min-w-0";
    var title = document.createElement("div");
    title.className = "fw-semibold text-truncate";
    title.textContent = result.title;
    var meta = document.createElement("div");
    meta.className = "small text-muted text-truncate";
    meta.textContent = [result.creator, result.release_year].filter(Boolean).join(" · ") || "Details available";
    var genres = document.createElement("div");
    genres.className = "small text-muted text-truncate";
    genres.textContent = (result.genres || []).slice(0, 3).join(", ");
    text.appendChild(title);
    text.appendChild(meta);
    if (genres.textContent) { text.appendChild(genres); }

    button.appendChild(cover);
    button.appendChild(text);
    button.addEventListener("click", function () { chooseResult(result, button); });
    return button;
  }

  var latestSelection = 0;

  async function chooseResult(result, button) {
    var selection = ++latestSelection;
    fillForm(result, true);
    resultsBox.querySelectorAll(".lookup-result").forEach(function (el) {
      el.classList.remove("is-selected");
      el.setAttribute("aria-pressed", "false");
    });
    button.classList.add("is-selected");
    button.setAttribute("aria-pressed", "true");
    setStatus("Filled in from " + SOURCES[result.media_type] + ". Fetching extra details…");
    try {
      var url = "/api/metadata/details?type=" + encodeURIComponent(result.media_type) +
        "&source=" + encodeURIComponent(result.source) + "&id=" + encodeURIComponent(result.external_id);
      var detailed = await window.Curio.getJSON(url);
      if (selection !== latestSelection) { return; }  // another result was picked meanwhile
      fillForm(detailed, false);
      setStatus("Details filled in. Review them, then add your rating, tags and notes.", "success");
    } catch (error) {
      if (selection !== latestSelection) { return; }
      setStatus("Basic details filled in. Extra details were unavailable: " + error.message, "warning");
    }
  }

  var latestSearch = 0;
  var searchTimer = null;

  function canSearch(type) {
    return SOURCE_KEYS[type] !== undefined && unavailable.indexOf(type) === -1;
  }

  /** auto=true when triggered by typing: short queries quietly clear the results instead of warning. */
  async function runSearch(auto) {
    clearTimeout(searchTimer);
    var type = currentType();
    var query = queryInput.value.trim();
    if (!canSearch(type)) { return; }
    if (query.length < 2) {
      latestSearch++;
      resultsBox.innerHTML = "";
      searchButton.disabled = false;
      setStatus(auto === true ? "" : "Type at least two characters to search.", auto === true ? null : "warning");
      return;
    }
    var mine = ++latestSearch;
    searchButton.disabled = true;
    setStatus("Searching " + SOURCES[type] + "…");
    try {
      var data = await window.Curio.getJSON("/api/metadata/search?type=" + encodeURIComponent(type) + "&q=" + encodeURIComponent(query));
      if (mine !== latestSearch) { return; }  // the user kept typing or changed the type
      resultsBox.innerHTML = "";
      if (!data.results.length) {
        setStatus("No matches found. Try different words, or enter the details manually.", "warning");
        return;
      }
      data.results.forEach(function (result) { resultsBox.appendChild(buildResult(result)); });
      setStatus(data.results.length + " result" + (data.results.length === 1 ? "" : "s") + " from " + SOURCES[type] + ". Choose one to fill in the form.");
    } catch (error) {
      if (mine !== latestSearch) { return; }
      resultsBox.innerHTML = "";
      setStatus(error.message, "danger");
    } finally {
      if (mine === latestSearch) { searchButton.disabled = false; }
    }
  }

  searchButton.addEventListener("click", function () { runSearch(false); });
  queryInput.addEventListener("keydown", function (event) {
    if (event.key === "Enter") { event.preventDefault(); runSearch(false); }  // don't submit the item form
  });
  // Search automatically once the user pauses typing.
  queryInput.addEventListener("input", function () {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(function () { runSearch(true); }, SEARCH_DELAY);
  });
  if (typeSelect) {
    typeSelect.addEventListener("change", function () {
      refreshForType();
      if (queryInput.value.trim().length >= 2) { runSearch(true); }  // re-run the same title for the new type
    });
  }

  var titleInput = document.getElementById("title");
  if (titleInput && !queryInput.value) { queryInput.value = titleInput.value; }
  refreshForType();
})();
