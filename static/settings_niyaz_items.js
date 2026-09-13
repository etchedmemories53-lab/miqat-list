(function () {
  "use strict";

  function bindRow(row) {
    row.querySelector(".niyaz-remove-item").addEventListener("click", function () {
      row.remove();
    });
    var upBtn = row.querySelector(".reorder-up");
    var downBtn = row.querySelector(".reorder-down");
    if (upBtn) {
      upBtn.addEventListener("click", function () {
        var prev = row.previousElementSibling;
        if (prev) row.parentNode.insertBefore(row, prev);
      });
    }
    if (downBtn) {
      downBtn.addEventListener("click", function () {
        var next = row.nextElementSibling;
        if (next) row.parentNode.insertBefore(next, row);
      });
    }
  }

  document.querySelectorAll(".reorder-rows .niyaz-item-row").forEach(bindRow);

  document.querySelectorAll(".niyaz-add-btn[data-add-target]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var container = document.getElementById(btn.dataset.addTarget);
      if (!container) return;
      var row = document.createElement("div");
      row.className = "niyaz-item-row reorder-row";
      row.innerHTML =
        '<div class="reorder-controls">' +
        '<button type="button" class="reorder-btn reorder-up" aria-label="Move up">&uarr;</button>' +
        '<button type="button" class="reorder-btn reorder-down" aria-label="Move down">&darr;</button>' +
        "</div>" +
        '<input type="text" name="item_label" placeholder="Item name" required>' +
        '<button type="button" class="niyaz-remove-item" aria-label="Remove item">&times;</button>';
      container.appendChild(row);
      bindRow(row);
      row.querySelector("input").focus();
    });
  });

  var tabButtons = document.querySelectorAll(".form-tab");
  var panels = {
    finance: document.getElementById("tab-panel-finance"),
    menu: document.getElementById("tab-panel-menu"),
    caterers: document.getElementById("tab-panel-caterers"),
  };
  if (tabButtons.length) {
    var showTab = function (name) {
      Object.keys(panels).forEach(function (key) {
        if (panels[key]) panels[key].hidden = key !== name;
      });
      tabButtons.forEach(function (btn) {
        btn.setAttribute("aria-selected", btn.dataset.tab === name ? "true" : "false");
      });
    };
    tabButtons.forEach(function (btn) {
      btn.addEventListener("click", function () {
        showTab(btn.dataset.tab);
      });
    });
  }
})();
