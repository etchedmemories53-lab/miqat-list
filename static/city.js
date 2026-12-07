(function () {
  "use strict";

  var input = document.getElementById("city-search");
  var results = document.getElementById("city-results");
  var locate = document.getElementById("city-locate");
  if (!input || !results) return;

  var hidden = document.getElementById("city-id");
  var clearBtn = document.getElementById("city-clear");

  // Inside the filter form: fill the hidden field and submit (keeps year +
  // priority). Elsewhere: reload the current page with ?city_id=.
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
})();
