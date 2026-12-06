/* ==========================================================================
   Curio — Discover: search TMDB, Google Books and iTunes as you type.
   Results already in the library are marked and linked; anything else can be
   saved to the wishlist in one click or opened in the add-item flow.
   The query and type are kept in the URL so a reload shows the same results.
   ========================================================================== */
(function () {
  "use strict";

  var section = document.querySelector("[data-discover]");
  var Curio = window.Curio;
  if (!section || !Curio) { return; }

  var SOURCES = { book: "Google Books", movie: "TMDB", tv: "TMDB", song: "iTunes", album: "iTunes" };
  var SOURCE_KEYS = { book: "google_books", movie: "tmdb", tv: "tmdb", song: "itunes", album: "itunes" };
  var NOUNS = { book: "books", movie: "movies", tv: "TV shows", song: "songs", album: "albums" };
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
    source.appendChild(document.createTextNode("From " + (SOURCES[result.media_type] || result.source)));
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

  function skeleton() {
    var nodes = [];
    for (var i = 0; i < 6; i++) {
      var el = document.createElement("div");
      el.setAttribute("aria-hidden", "true");
      el.innerHTML = '<div class="skeleton skeleton-cover"></div><div class="skeleton skeleton-line"></div><div class="skeleton skeleton-line" style="width:55%"></div>';
      nodes.push(el);
    }
    results.replaceChildren.apply(results, nodes);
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
    setStatus("Searching " + SOURCES[type] + "…");
    skeleton();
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
      setStatus(data.results.length + " result" + (data.results.length === 1 ? "" : "s") + " from " + SOURCES[type] + ".");
    } catch (error) {
      if (mine !== latest) { return; }
      results.replaceChildren();
      setStatus(error.message, "error");
    }
  }

  var searchSoon = Curio.debounce(search, 400);

  function updatePlaceholder() {
    input.placeholder = "Search " + (NOUNS[currentType()] || "everything") + " by title…";
  }

  input.addEventListener("input", searchSoon);
  searchForm.addEventListener("submit", function (event) { event.preventDefault(); search(); });
  section.querySelectorAll('input[name="discover-type"]').forEach(function (radio) {
    radio.addEventListener("change", function () { updatePlaceholder(); if (input.value.trim()) { search(); } });
  });

  // Start from the URL (?q=…&type=…), e.g. "Search online" from the global search.
  var params = new URLSearchParams(window.location.search);
  var startType = params.get("type");
  if (startType && SOURCE_KEYS[startType]) {
    var radio = section.querySelector('input[name="discover-type"][value="' + startType + '"]');
    if (radio) { radio.checked = true; }
  }
  updatePlaceholder();
  if (params.get("q")) {
    input.value = params.get("q");
    search();
  }
})();
