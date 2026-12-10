function showScoreFallback(img) {
  var card = img.closest(".score-card");
  if (card) {
    card.classList.add("score-logo-unavailable");
    var fallback = card.querySelector(".score-card-fallback");
    if (fallback) fallback.classList.remove("is-hidden");
  }
}

document.querySelectorAll(".score-card-visual img").forEach(function (img) {
  img.addEventListener("error", function () {
    showScoreFallback(img);
  });
  if (img.complete && img.naturalWidth === 0) {
    showScoreFallback(img);
  }
});

var sportsFilter = document.getElementById("sports-filter");
if (sportsFilter) {
  sportsFilter.addEventListener("change", function () {
    var visibleCount = 0;
    document.querySelectorAll(".score-card").forEach(function (card) {
      var visible =
        sportsFilter.value === "all" ||
        card.dataset.sport === sportsFilter.value;
      card.hidden = !visible;
      if (visible) visibleCount += 1;
    });
    var emptyMessage = document.getElementById("score-no-results");
    if (emptyMessage) emptyMessage.hidden = visibleCount > 0;
  });
}
