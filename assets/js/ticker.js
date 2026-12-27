// assets/js/ticker.js — renders the topbar live ticker
(function () {
  // `key` is the matching entry in _data/marks.yml, baked into the page by
  // _includes/ticker.html as the last close to show when the live feed fails.
  var TICKER = [
    { symbol: "BZUSD",  key: "brent",  label: "Brent" },
    { symbol: "GCUSD",  key: "gold",   label: "Gold" },
    { symbol: "SIUSD",  key: "silver", label: "Silver" },
    { symbol: "^GSPC",  key: "sp500",  label: "S&P 500" },
    { symbol: "^VIX",   key: "vix",    label: "VIX" },
    { symbol: "EURUSD", key: "eurusd", label: "EUR/USD" }
  ];
  var el = document.getElementById("rmTicker");
  if (!el) return;
  var last = {};
  try { last = JSON.parse(document.getElementById("rmTickerLast").textContent) || {}; } catch (e) {}

  function render(quotes) {
    var html = TICKER.map(function (t, i) {
      var q = quotes[i] || {}, px = null, chg = null, title = "";
      if (q.price != null) {
        px = Number(q.price);
        var c = q.changePercentage != null ? q.changePercentage : q.changesPercentage;
        chg = c != null ? Number(c) : null;
      } else if (last[t.key]) {
        // Last close from _data/marks.yml: `close` is numeric; older entries
        // only carry the display string in `price` (e.g. "$3,677.90").
        var L = last[t.key];
        var v = L.close !== "" && L.close != null ? Number(L.close)
              : parseFloat(String(L.price || "").replace(/[^0-9.\-]/g, ""));
        if (!isNaN(v)) {
          px = v;
          chg = L.chg !== "" && L.chg != null ? Number(L.chg) : null;
          title = ' title="Last close · ' + (L.asof || "") + '"';
        }
      }
      var price = px != null ? px.toLocaleString("en-US", { maximumFractionDigits: t.key === "eurusd" ? 4 : 2 }) : "—";
      var chgHtml = "";
      if (chg != null && !isNaN(chg)) {
        chgHtml = ' <span class="tick-chg ' + (chg >= 0 ? "up" : "down") + '">' +
                  (chg >= 0 ? "+" : "") + chg.toFixed(2) + '%</span>';
      }
      return '<span class="tick"' + title + '><b>' + t.label + '</b> <span class="tick-px">' + price + '</span>' + chgHtml + '</span>';
    }).join("");
    // Two identical groups inside a max-content track: translating the track by
    // exactly -50% lands the second group where the first began, so the loop is
    // seamless. The duplicate is hidden from assistive tech.
    el.innerHTML = '<div class="ticker-group">' + html + '</div>'
                 + '<div class="ticker-group" aria-hidden="true">' + html + '</div>';
    el.classList.add("is-live");
  }

  var fetchQuotes = window.RM ? RM.getQuotes(TICKER.map(function (t) { return t.symbol; })) : Promise.resolve([]);
  fetchQuotes.then(render, function () { render([]); });
})();
