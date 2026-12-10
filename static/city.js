(function () {
  "use strict";

  // Every [data-city-picker] on the page (the header's city box, the home filter, the calendar).
  // Inside the home filter form: fill the hidden field and submit (keeps year + priority).
  // Elsewhere: reload the current page with ?city_id= (the server remembers it in a cookie).
  function setup(box) {
    var input = box.querySelector("[data-city-search]");
    var results = box.querySelector("[data-city-results]");
    var locate = box.querySelector("[data-city-locate]");
    var hidden = box.querySelector("[data-city-hidden]");
    var clearBtn = box.querySelector("[data-city-clear]");
    if (!input || !results) return;

    function choose(id) {
      if (hidden && hidden.form) {
        hidden.value = id;
        hidden.form.submit();
        return;
      }
      var url = new URL(window.location.href);
      url.searchParams.set("city_id", id);
      window.location.href = url.toString();
    }

    if (clearBtn) clearBtn.addEventListener("click", function () { choose(""); });

    function clear() { results.innerHTML = ""; results.hidden = true; }

    var timer = null;
    input.addEventListener("input", function () {
      clearTimeout(timer);
      var q = input.value.trim();
      if (q.length < 2) { clear(); return; }
      timer = setTimeout(function () {
        fetch("/api/v1/cities?q=" + encodeURIComponent(q))
          .then(function (r) { return r.json(); })
          .then(function (list) {
            results.innerHTML = "";
            if (!list.length) { clear(); return; }
            list.forEach(function (c) {
              var opt = document.createElement("div");
              opt.className = "city-option";
              opt.tabIndex = 0;
              opt.textContent = c.name + ", " + c.country_name;
              opt.addEventListener("click", function () { choose(c.id); });
              opt.addEventListener("keydown", function (e) { if (e.key === "Enter") choose(c.id); });
              results.appendChild(opt);
            });
            results.hidden = false;
          });
      }, 200);
    });

    document.addEventListener("click", function (e) {
      if (e.target !== input && !results.contains(e.target)) clear();
    });

    input.addEventListener("keydown", function (e) {
      if (e.key !== "Enter") return;
      var first = results.querySelector(".city-option");
      if (first && !results.hidden) { e.preventDefault(); first.click(); }
    });

    if (locate) {
      if (!navigator.geolocation) { locate.hidden = true; return; }
      locate.addEventListener("click", function () {
        locate.disabled = true;
        locate.textContent = "Locating…";
        navigator.geolocation.getCurrentPosition(function (pos) {
          fetch("/api/v1/cities/nearest?lat=" + pos.coords.latitude + "&lon=" + pos.coords.longitude)
            .then(function (r) { return r.json(); })
            .then(function (c) { if (c && c.id) choose(c.id); });
        }, function () {
          locate.disabled = false;
          locate.innerHTML = "📍<span class=\"near-label\"> Near me</span>";
          alert("Couldn't get your location. Type your city instead.");
        }, { maximumAge: 3600000, timeout: 10000 });
      });
    }
  }

  document.querySelectorAll("[data-city-picker]").forEach(setup);

  // Header chip: open the city box.
  var dialog = document.getElementById("city-dialog");
  document.querySelectorAll("[data-open-city]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      if (!dialog || !dialog.showModal) return;
      dialog.showModal();
      var input = dialog.querySelector("[data-city-search]");
      if (input) { input.focus(); input.select(); }
    });
  });
  if (dialog) {
    dialog.addEventListener("click", function (e) { if (e.target === dialog) dialog.close(); });  // tap outside
  }
})();
