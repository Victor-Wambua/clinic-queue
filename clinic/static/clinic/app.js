// Small progressive enhancements. Every screen works without JavaScript; HTMX only avoids full reloads.
(function () {
  "use strict";

  // Show a banner when background refreshes fail (clinic wifi is not always reliable).
  var banner = document.getElementById("conn-banner");
  if (banner) {
    document.body.addEventListener("htmx:sendError", function () { banner.hidden = false; });
    document.body.addEventListener("htmx:responseError", function () { banner.hidden = false; });
    document.body.addEventListener("htmx:afterRequest", function (event) {
      if (event.detail.successful) { banner.hidden = true; }
    });
  }

  // Print button on the ticket slip.
  document.addEventListener("click", function (event) {
    if (event.target.closest("[data-print]")) { window.print(); }
  });
})();
