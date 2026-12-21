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
