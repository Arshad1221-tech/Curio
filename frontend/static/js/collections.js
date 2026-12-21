(function (Curio) {
  "use strict";
  /* Check collection names before submitting. */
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
          ? Curio.getJSON(url).then(function (list) { return list.map(function (c) { return c.name; }); })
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
