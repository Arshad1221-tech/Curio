(function () {
  "use strict";
  // Show / hide password: <button data-password-toggle="#password">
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
})();
