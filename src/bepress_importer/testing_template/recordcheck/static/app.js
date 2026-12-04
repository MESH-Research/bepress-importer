// The highlighter: pointing at a spreadsheet cell, or moving to it with the
// keyboard, marks the fields of the imported record that it fed; pointing at
// a field marks the cells it came from. Each part names its partners' ids in
// data-links. The page is complete without this.

(function () {
  "use strict";

  function partners(part) {
    return (part.getAttribute("data-links") || "")
      .split(/\s+/)
      .filter(Boolean)
      .map(function (id) {
        return document.getElementById(id);
      })
      .filter(Boolean);
  }

  function mark(part, on) {
    var found = partners(part);
    part.classList.toggle("lit-from", on && found.length > 0);
    found.forEach(function (partner) {
      partner.classList.toggle("lit", on);
    });
  }

  document.querySelectorAll("[data-links]").forEach(function (part) {
    part.addEventListener("mouseenter", function () {
      mark(part, true);
    });
    part.addEventListener("mouseleave", function () {
      mark(part, part.contains(document.activeElement));
    });
    part.addEventListener("focusin", function () {
      mark(part, true);
    });
    part.addEventListener("focusout", function () {
      mark(part, part.matches(":hover"));
    });
  });
})();
