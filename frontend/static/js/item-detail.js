/* ==========================================================================
   Curio — item page: change the rating or status with one click.
   The hidden #quick-form holds every current value of the item and is
   re-submitted to the normal edit route in the background, so nothing else
   changes. On failure the controls snap back and an error toast appears.
   ========================================================================== */
(function () {
  "use strict";

  var form = document.querySelector("form[data-quick-update]");
  var Curio = window.Curio;
  if (!form || !Curio) { return; }

  var STATUS_LABELS = { wishlist: "Wishlist", in_progress: "In progress", completed: "Completed" };
  var busy = false;
  var queued = null;

  function checked(name) {
    var input = document.querySelector('input[form="' + form.id + '"][name="' + name + '"]:checked');
    return input ? input.value : "";
  }

  function snapshot() {
    return { rating: checked("rating"), status: checked("status") };
  }

  function restore(state) {
    ["rating", "status"].forEach(function (name) {
      document.querySelectorAll('input[form="' + form.id + '"][name="' + name + '"]').forEach(function (input) {
        input.checked = input.value === state[name];
      });
    });
    var clear = document.querySelector("#quick-rating [data-clear-rating]");
    if (clear) { clear.hidden = state.rating === ""; }
  }

  var saved = snapshot();

  // The header repeats the rating and status; keep it in step with the controls.
  function updateHero(state) {
    document.querySelectorAll("[data-hero-status] .status-pill").forEach(function (pill) {
      pill.setAttribute("data-status", state.status);
      pill.textContent = STATUS_LABELS[state.status] || state.status;
    });
    document.querySelectorAll("[data-hero-rating]").forEach(function (slot) {
      slot.textContent = "";
      var rating = parseInt(state.rating, 10);
      if (!rating) { return; }
      var stars = document.createElement("span");
      stars.className = "stars";
      stars.setAttribute("role", "img");
      stars.setAttribute("aria-label", "Rated " + rating + " out of 5");
      for (var i = 1; i <= 5; i++) {
        var icon = document.createElement("i");
        icon.className = "bi " + (i <= rating ? "bi-star-fill" : "bi-star");
        icon.setAttribute("aria-hidden", "true");
        stars.appendChild(icon);
      }
      slot.appendChild(stars);
    });
  }

  function messageFor(field, state) {
    if (field === "status") { return "Marked as " + (STATUS_LABELS[state.status] || state.status); }
    return state.rating ? "Rated " + state.rating + " out of 5" : "Rating cleared";
  }

  async function save(field) {
    if (busy) { queued = field; return; }
    busy = true;
    form.setAttribute("aria-busy", "true");
    try {
      var result = await Curio.submitForm(form);
      if (result.url.pathname === "/login") { window.location.href = result.url.href; return; }
      // Success redirects back to the item page; a validation error re-renders the edit form.
      if (!result.response.ok || /\/edit$/.test(result.url.pathname)) {
        throw new Error("Couldn’t save that change. Please try again.");
      }
      saved = snapshot();
      Curio.showToast(messageFor(field, saved), "success");
      document.querySelectorAll("[data-status-text]").forEach(function (el) { el.textContent = STATUS_LABELS[saved.status] || saved.status; });
      updateHero(saved);
    } catch (error) {
      restore(saved);
      Curio.showToast(error.message, "danger");
    } finally {
      busy = false;
      form.removeAttribute("aria-busy");
      if (queued) { var next = queued; queued = null; save(next); }
    }
  }

  document.addEventListener("change", function (event) {
    var input = event.target;
    if (input.getAttribute("form") !== form.id) { return; }
    if (input.name === "rating" || input.name === "status") { save(input.name); }
  });
})();
