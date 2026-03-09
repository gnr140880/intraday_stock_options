/**
 * India Intraday Screener - Frontend Application
 * Real-time stock screener with pre-market intelligence and news
 */

// ==================== GLOBALS ====================
let currentTab = "premarket";
let newsFilter = "";
let autoRefreshTimer = null;
let cachedNewsArticles = [];
let cachedStockList = [];
let lastScreenerStocks = [];
let tableSortCol = "score";
let tableSortAsc = false;
const REFRESH_INTERVAL = 60000; // 60 seconds

// ==================== INIT ====================
document.addEventListener("DOMContentLoaded", () => {
  setupTabs();
  setupClock();
  setupFilters();
  setupRefreshButton();
  setupNewsSentimentFilter();
  setupThemeSwitcher();
  setupTableSort();
  checkStatus();
});

// ==================== CLOCK ====================
function setupClock() {
  function updateClock() {
    const now = new Date();
    const h = String(now.getHours()).padStart(2, "0");
    const m = String(now.getMinutes()).padStart(2, "0");
    const s = String(now.getSeconds()).padStart(2, "0");
    document.getElementById("clock").textContent = `${h}:${m}:${s}`;
  }
  updateClock();
  setInterval(updateClock, 1000);
}

// ==================== TABS ====================
function setupTabs() {
  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      const tabId = tab.dataset.tab;
      switchTab(tabId);
    });
  });
}

function switchTab(tabId) {
  currentTab = tabId;
  // Update tab buttons
  document
    .querySelectorAll(".tab")
    .forEach((t) => t.classList.remove("active"));
  document.querySelector(`.tab[data-tab="${tabId}"]`).classList.add("active");
  // Update content
  document
    .querySelectorAll(".tab-content")
    .forEach((c) => c.classList.remove("active"));
  document.getElementById(`tab-${tabId}`).classList.add("active");
  // Load data for active tab
  loadTabData(tabId);
}

function loadTabData(tabId) {
  switch (tabId) {
    case "premarket":
      fetchMarketIntel();
      break;
    case "screener":
      fetchScreener();
      break;
    case "news":
      fetchNews();
      break;
    case "trading":
      fetchTradingStatus();
      fetchTradingConfig();
      break;
  }
}

// ==================== STATUS CHECK ====================
function checkStatus() {
  fetch("/api/status")
    .then((r) => r.json())
    .then((data) => {
      updateMarketStatus(data.market_open);
      const overlay = document.getElementById("loading-overlay");
      const msg = document.getElementById("loading-message");

      if (data.status === "ready") {
        overlay.classList.add("hidden");
        loadAllData();
        startAutoRefresh();
      } else if (data.status === "error") {
        msg.textContent = "Error: " + data.message;
        // Still hide overlay and try to show whatever we have
        setTimeout(() => {
          overlay.classList.add("hidden");
          loadAllData();
        }, 2000);
      } else {
        msg.textContent = data.message || "Loading data...";
        setTimeout(checkStatus, 2000);
      }
    })
    .catch(() => {
      // Server might not be ready yet
      setTimeout(checkStatus, 3000);
    });
}

function updateMarketStatus(isOpen) {
  const el = document.getElementById("market-status");
  if (isOpen) {
    el.textContent = "Open";
    el.className = "market-status open";
  } else {
    el.textContent = "Closed";
    el.className = "market-status closed";
  }
}

// ==================== AUTO REFRESH ====================
function startAutoRefresh() {
  if (autoRefreshTimer) clearInterval(autoRefreshTimer);
  autoRefreshTimer = setInterval(() => {
    loadTabData(currentTab);
  }, REFRESH_INTERVAL);
}

function setupRefreshButton() {
  document.getElementById("btn-refresh").addEventListener("click", () => {
    const btn = document.getElementById("btn-refresh");
    btn.textContent = "↻ Refreshing...";
    btn.disabled = true;

    fetch("/api/refresh", { method: "POST" })
      .then((r) => r.json())
      .then(() => {
        // Poll for completion
        let attempts = 0;
        const poll = setInterval(() => {
          attempts++;
          fetch("/api/status")
            .then((r) => r.json())
            .then((data) => {
              if (data.status === "ready" || attempts > 120) {
                clearInterval(poll);
                btn.textContent = "↻ Refresh";
                btn.disabled = false;
                loadAllData();
              }
            });
        }, 3000);
      })
      .catch(() => {
        btn.textContent = "↻ Refresh";
        btn.disabled = false;
      });
  });
}

// ==================== LOAD ALL DATA ====================
function loadAllData() {
  fetchMarketIntel();
  fetchScreener();
  fetchNews();
}

// ==================== FILTERS ====================
function setupFilters() {
  ["filter-bias", "filter-minscore", "filter-search", "filter-sort"].forEach(
    (id) => {
      const el = document.getElementById(id);
      if (el) {
        el.addEventListener("change", fetchScreener);
        if (el.type === "text" || el.type === "number") {
          el.addEventListener("input", debounce(fetchScreener, 400));
        }
      }
    },
  );
}

function debounce(fn, ms) {
  let timer;
  return function (...args) {
    clearTimeout(timer);
    timer = setTimeout(() => fn.apply(this, args), ms);
  };
}

// ==================== FETCH: MARKET INTEL ====================
function fetchMarketIntel() {
  fetch("/api/market-intel")
    .then((r) => r.json())
    .then((data) => {
      if (!data || !data.bias) return;
      renderBias(data.bias);
      renderFiiDii(data.fii_dii);
      renderBiasFactors(data.bias.factors);
      renderAdrs(data.adrs);
      renderVix(data.india_vix);
      renderDollar(data.dollar_index);
      renderGlobalIndices(data.global_indices);
      // Also fetch top headlines
      fetchTopHeadlines();
    })
    .catch((err) => console.error("Market intel error:", err));
}

function renderBias(bias) {
  const scoreEl = document.getElementById("bias-score");
  const labelEl = document.getElementById("bias-label");
  const barEl = document.getElementById("bias-bar");

  scoreEl.textContent = bias.score > 0 ? `+${bias.score}` : bias.score;
  labelEl.textContent = bias.label;

  // Color
  scoreEl.className = "bias-score " + bias.label.toLowerCase();
  labelEl.style.color =
    bias.label === "BULLISH"
      ? "var(--green)"
      : bias.label === "BEARISH"
        ? "var(--red)"
        : "var(--yellow)";

  // Bar position: -100 to +100 mapped to 0% to 100%
  const pct = ((bias.score + 100) / 200) * 100;
  barEl.style.left = `${Math.max(0, Math.min(100, pct))}%`;
}

function renderFiiDii(fii_dii) {
  if (!fii_dii) return;

  const fii = fii_dii.fii || {};
  const dii = fii_dii.dii || {};

  document.getElementById("fii-signal").textContent = fii.signal || "--";
  document.getElementById("fii-signal").className =
    `badge badge-${(fii.signal || "").toLowerCase()}`;
  document.getElementById("fii-buy").textContent = `₹${formatCr(fii.buy)} Cr`;
  document.getElementById("fii-sell").textContent = `₹${formatCr(fii.sell)} Cr`;
  document.getElementById("fii-net").textContent = `₹${formatCr(fii.net)} Cr`;
  document.getElementById("fii-net").className =
    fii.net >= 0 ? "text-green" : "text-red";

  document.getElementById("dii-signal").textContent = dii.signal || "--";
  document.getElementById("dii-signal").className =
    `badge badge-${(dii.signal || "").toLowerCase()}`;
  document.getElementById("dii-buy").textContent = `₹${formatCr(dii.buy)} Cr`;
  document.getElementById("dii-sell").textContent = `₹${formatCr(dii.sell)} Cr`;
  document.getElementById("dii-net").textContent = `₹${formatCr(dii.net)} Cr`;
  document.getElementById("dii-net").className =
    dii.net >= 0 ? "text-green" : "text-red";

  document.getElementById("fii-date").textContent =
    `Data: ${fii_dii.date || "--"} (${fii_dii.source || ""})`;
}

function formatCr(val) {
  if (val == null) return "0";
  return Number(val).toLocaleString("en-IN");
}

function renderBiasFactors(factors) {
  const el = document.getElementById("bias-factors");
  if (!factors || factors.length === 0) {
    el.innerHTML = '<p class="text-muted">No data available</p>';
    return;
  }

  el.innerHTML = factors
    .map(
      (f) => `
        <div class="factor-item">
            <div>
                <div class="factor-name">${f.name}</div>
                <div class="factor-detail">${f.detail || ""}</div>
            </div>
            <div class="factor-right">
                <span class="badge badge-${f.signal.toLowerCase()}">${f.signal}</span>
                <span class="factor-score" style="color: ${f.score >= 0 ? "var(--green)" : "var(--red)"}">
                    ${f.score >= 0 ? "+" : ""}${f.score}
                </span>
            </div>
        </div>
    `,
    )
    .join("");
}

function renderAdrs(adrs) {
  const tbody = document.getElementById("adr-tbody");
  const avgEl = document.getElementById("adr-avg");

  if (!adrs || adrs.length === 0) {
    tbody.innerHTML =
      '<tr><td colspan="5" class="text-muted">No ADR data</td></tr>';
    return;
  }

  tbody.innerHTML = adrs
    .map(
      (a) => `
        <tr>
            <td style="color: var(--yellow); font-weight: 700;">${a.adr}</td>
            <td>${a.nse}</td>
            <td>$${a.price}</td>
            <td class="${a.chg_pct >= 0 ? "text-green" : "text-red"}">
                ${a.chg_pct >= 0 ? "▲" : "▼"} ${Math.abs(a.chg_pct)}%
            </td>
            <td><span class="badge badge-${a.signal.toLowerCase()}">${a.signal}</span></td>
        </tr>
    `,
    )
    .join("");

  const avg = adrs.reduce((sum, a) => sum + a.chg_pct, 0) / adrs.length;
  avgEl.textContent = `Avg: ${avg >= 0 ? "▲" : "▼"} ${Math.abs(avg).toFixed(2)}%`;
  avgEl.className = `adr-avg ${avg >= 0 ? "text-green" : "text-red"}`;
}

function renderVix(vix) {
  if (!vix) return;
  const valEl = document.getElementById("vix-value");
  const chgEl = document.getElementById("vix-chg");
  const statusEl = document.getElementById("vix-status");

  valEl.textContent = vix.value || "--";

  if (vix.chg_pct != null) {
    chgEl.textContent = `${vix.chg_pct >= 0 ? "▲" : "▼"} ${Math.abs(vix.chg_pct)}%`;
    chgEl.className = `vix-chg ${vix.chg_pct >= 0 ? "text-red" : "text-green"}`;
  }

  statusEl.textContent = vix.status;
  const statusClass =
    vix.status === "CALM"
      ? "bullish"
      : vix.status === "CAUTION"
        ? "neutral"
        : "bearish";
  statusEl.className = `badge badge-${statusClass}`;

  const detailEl = document.getElementById("vix-detail");
  detailEl.textContent = `Close: ${vix.close_date || "--"} | <14 Calm | 14-20 Caution | >20 Fear`;
}

function renderDollar(dollar) {
  if (!dollar) return;
  if (dollar.dxy) {
    document.getElementById("dxy-value").textContent = dollar.dxy.value || "--";
    const dxyChg = document.getElementById("dxy-chg");
    if (dollar.dxy.chg_pct != null) {
      dxyChg.textContent = `${dollar.dxy.chg_pct >= 0 ? "▲" : "▼"} ${Math.abs(dollar.dxy.chg_pct)}%`;
      dxyChg.className = `dollar-chg ${dollar.dxy.chg_pct >= 0 ? "text-red" : "text-green"}`;
    }
  }
  if (dollar.usdinr) {
    document.getElementById("usdinr-value").textContent = dollar.usdinr.value
      ? `₹${dollar.usdinr.value}`
      : "--";
    const inrChg = document.getElementById("usdinr-chg");
    if (dollar.usdinr.chg_pct != null) {
      inrChg.textContent = `${dollar.usdinr.chg_pct >= 0 ? "▲" : "▼"} ${Math.abs(dollar.usdinr.chg_pct)}%`;
      inrChg.className = `dollar-chg ${dollar.usdinr.chg_pct >= 0 ? "text-red" : "text-green"}`;
    }
  }
}

function renderGlobalIndices(indices) {
  const container = document.getElementById("global-indices");
  if (!indices || Object.keys(indices).length === 0) {
    container.innerHTML = '<p class="text-muted">No index data available</p>';
    return;
  }

  // Group by region
  const regions = {};
  Object.values(indices).forEach((idx) => {
    const region = idx.region || "OTHER";
    if (!regions[region]) regions[region] = [];
    regions[region].push(idx);
  });

  const order = ["INDIA", "US", "ASIA", "EUROPE"];
  let html = "";

  order.forEach((region) => {
    const items = regions[region];
    if (!items) return;

    html += `<div class="index-region-label">${region}</div>`;
    items.forEach((idx) => {
      const statusBadge = idx.is_live
        ? '<span class="index-live-badge">LIVE</span>'
        : '<span class="index-prev-badge">PREV CLOSE</span>';

      html += `
                <div class="index-card">
                    <div class="index-name">
                        ${idx.name} ${statusBadge}
                    </div>
                    <div class="index-value">${Number(idx.value).toLocaleString("en-IN", { maximumFractionDigits: 2 })}</div>
                    <div class="index-chg ${idx.chg_pct >= 0 ? "text-green" : "text-red"}">
                        ${idx.chg_pct >= 0 ? "▲" : "▼"} ${Math.abs(idx.chg_pct)}%
                    </div>
                </div>
            `;
    });
  });

  container.innerHTML = html;
}

// ==================== FETCH: SCREENER ====================
function fetchScreener() {
  const bias = document.getElementById("filter-bias").value;
  const minScore = document.getElementById("filter-minscore").value;
  const search = document.getElementById("filter-search").value;
  const sort = document.getElementById("filter-sort").value;

  const params = new URLSearchParams({
    bias,
    min_score: minScore,
    search,
    sort,
  });

  fetch(`/api/screener?${params}`)
    .then((r) => r.json())
    .then((data) => {
      lastScreenerStocks = data.stocks || [];
      renderSummary(data.summary, data.last_updated);
      renderStockTable(data.stocks);
      updateMarketStatus(data.market_open);
    })
    .catch((err) => console.error("Screener error:", err));
}

function renderSummary(summary, lastUpdated) {
  if (!summary) return;
  document.getElementById("sum-scanned").textContent = summary.scanned || 0;
  document.getElementById("sum-bullish").textContent = summary.bullish || 0;
  document.getElementById("sum-bearish").textContent = summary.bearish || 0;
  document.getElementById("sum-neutral").textContent = summary.neutral || 0;
  document.getElementById("sum-avgscore").textContent = summary.avg_score || 0;
  document.getElementById("sum-updated").textContent = lastUpdated || "--";
}

// ==================== TABLE COLUMN SORTING ====================
function setupTableSort() {
  document.querySelectorAll(".screener-table th.sortable").forEach((th) => {
    th.addEventListener("click", () => {
      const col = th.dataset.sort;
      if (tableSortCol === col) {
        tableSortAsc = !tableSortAsc;
      } else {
        tableSortCol = col;
        // Default descending for numeric columns, ascending for text
        tableSortAsc = col === "ticker" || col === "bias";
      }
      // Update header indicators
      document.querySelectorAll(".screener-table th.sortable").forEach((h) => {
        h.classList.remove("sort-active", "sort-asc", "sort-desc");
      });
      th.classList.add("sort-active", tableSortAsc ? "sort-asc" : "sort-desc");
      // Re-sort and render
      sortAndRenderStocks();
    });
  });
}

function sortAndRenderStocks() {
  if (!lastScreenerStocks || lastScreenerStocks.length === 0) return;
  const sorted = [...lastScreenerStocks];
  const col = tableSortCol;
  const asc = tableSortAsc;

  sorted.sort((a, b) => {
    let va = a[col];
    let vb = b[col];
    // Handle nulls
    if (va == null && vb == null) return 0;
    if (va == null) return 1;
    if (vb == null) return -1;
    // String comparison for text fields
    if (col === "ticker" || col === "bias") {
      return asc
        ? String(va).localeCompare(String(vb))
        : String(vb).localeCompare(String(va));
    }
    // Numeric comparison
    va = parseFloat(va) || 0;
    vb = parseFloat(vb) || 0;
    return asc ? va - vb : vb - va;
  });

  renderStockTable(sorted);
}

function renderStockTable(stocks) {
  const tbody = document.getElementById("screener-tbody");
  if (!stocks || stocks.length === 0) {
    tbody.innerHTML =
      '<tr><td colspan="18" class="text-muted" style="text-align:center; padding:40px;">No stocks found. Data may still be loading...</td></tr>';
    return;
  }

  tbody.innerHTML = stocks
    .map((s, i) => {
      const rowClass = `row-${s.bias.toLowerCase()}`;
      const chgClass = s.chg_pct >= 0 ? "text-green" : "text-red";
      const chgArrow = s.chg_pct >= 0 ? "▲" : "▼";
      const biasClass =
        s.bias === "BULLISH"
          ? "badge-bullish"
          : s.bias === "BEARISH"
            ? "badge-bearish"
            : "badge-neutral";

      // RSI coloring
      let rsiClass = "";
      if (s.rsi) {
        if (s.rsi > 70) rsiClass = "text-red";
        else if (s.rsi < 30) rsiClass = "text-green";
        else rsiClass = "text-yellow";
      }

      // MACD coloring
      const macdClass = s.macd ? (s.macd > 0 ? "text-green" : "text-red") : "";

      // Score color gradient
      let scoreColor = "var(--yellow)";
      if (s.score >= 65) scoreColor = "var(--green)";
      else if (s.score >= 55) scoreColor = "#7ee787";
      else if (s.score <= 35) scoreColor = "var(--red)";
      else if (s.score <= 45) scoreColor = "#ffa198";

      // Signals
      const signals = (s.signals || [])
        .map((sig) => {
          const sigClass =
            sig.type === "bullish"
              ? "bullish"
              : sig.type === "bearish"
                ? "bearish"
                : "neutral";
          return `<span class="signal-tag ${sigClass}">${sig.name}</span>`;
        })
        .join("");

      return `
            <tr class="${rowClass}">
                <td>${i + 1}</td>
                <td>
                    <span class="ticker-icon">
                        <a href="https://www.tradingview.com/chart/?symbol=NSE%3A${s.ticker}" target="_blank" class="ticker-link" title="Open ${s.ticker} on TradingView">${s.ticker}</a>
                        <a href="https://kite.zerodha.com/chart/ext/ciq/NSE/${s.ticker}" target="_blank" class="nse-link" title="Open in Kite">↗</a>
                    </span>
                </td>
                <td>₹${s.price}</td>
                <td class="${chgClass}">${chgArrow} ${Math.abs(s.chg_pct)}%</td>
                <td>${s.vol}</td>
                <td>${s.rvol}x</td>
                <td>${s.vwap ? "₹" + s.vwap : "--"}</td>
                <td>${s.pdh ? "₹" + s.pdh : "--"}</td>
                <td>${s.pdl ? "₹" + s.pdl : "--"}</td>
                <td>${s.orb_h ? "₹" + s.orb_h : "--"}</td>
                <td>${s.orb_l ? "₹" + s.orb_l : "--"}</td>
                <td class="${rsiClass}">${s.rsi || "--"}</td>
                <td class="${macdClass}">${s.macd != null ? s.macd.toFixed(4) : "--"}</td>
                <td>${s.atr_pct ? s.atr_pct + "%" : "--"}</td>
                <td>${s.adx || "--"}</td>
                <td class="score-cell" style="color: ${scoreColor}">${s.score}</td>
                <td><span class="badge ${biasClass}">${s.bias}</span></td>
                <td><div class="signals-cell">${signals || '<span class="text-muted">--</span>'}</div></td>
            </tr>
        `;
    })
    .join("");
}

// ==================== FETCH: NEWS ====================
function fetchNews() {
  const params = newsFilter ? `?sentiment=${newsFilter}` : "";
  fetch(`/api/news${params}`)
    .then((r) => r.json())
    .then((data) => {
      renderNewsList(data.news);
      renderSentimentSummary(data.sentiment_summary);
      renderSources(data.sources);
    })
    .catch((err) => console.error("News error:", err));
}

function fetchTopHeadlines() {
  fetch("/api/news")
    .then((r) => r.json())
    .then((data) => {
      renderHeadlines(data.news ? data.news.slice(0, 8) : []);
      // Update news count in summary
      const newsVal = document.getElementById("sum-news-val");
      if (newsVal && data.sentiment_summary) {
        newsVal.textContent = data.sentiment_summary.total || 0;
      }
    })
    .catch(() => {});
}

function renderHeadlines(news) {
  const el = document.getElementById("key-headlines");
  if (!news || news.length === 0) {
    el.innerHTML = '<p class="text-muted">No headlines available</p>';
    return;
  }

  el.innerHTML = news
    .map((n) => {
      const sentClass =
        n.sentiment === "BULLISH"
          ? "badge-bullish"
          : n.sentiment === "BEARISH"
            ? "badge-bearish"
            : "badge-neutral";
      return `
            <div class="headline-item">
                <div>
                    <div class="headline-text">${n.title}</div>
                    <div class="headline-source">${n.source} — ${n.published || ""}</div>
                </div>
                <span class="badge ${sentClass}">${n.sentiment}</span>
            </div>
        `;
    })
    .join("");
}

function renderNewsList(news) {
  const el = document.getElementById("news-list");
  if (!news || news.length === 0) {
    el.innerHTML = '<p class="text-muted">No news articles found</p>';
    return;
  }

  el.innerHTML = news
    .map((n) => {
      const sentClass =
        n.sentiment === "BULLISH"
          ? "badge-bullish"
          : n.sentiment === "BEARISH"
            ? "badge-bearish"
            : "badge-neutral";
      return `
            <div class="news-item" onclick="window.open('${n.link}', '_blank')">
                <div class="news-content">
                    <div class="news-title">${n.title}</div>
                    <div class="news-meta">${n.source} — ${n.published || ""}</div>
                </div>
                <div class="news-sentiment">
                    <span class="badge ${sentClass}">${n.sentiment}</span>
                </div>
            </div>
        `;
    })
    .join("");
}

function renderSentimentSummary(summary) {
  if (!summary) return;
  document.getElementById("sent-bullish").textContent = summary.bullish || 0;
  document.getElementById("sent-neutral").textContent = summary.neutral || 0;
  document.getElementById("sent-bearish").textContent = summary.bearish || 0;
  document.getElementById("sent-total").textContent = summary.total || 0;
}

function renderSources(sources) {
  const el = document.getElementById("sources-list");
  if (!sources || sources.length === 0) return;
  el.innerHTML = sources.map((s) => `<li>${s}</li>`).join("");
}

function setupNewsSentimentFilter() {
  document.querySelectorAll(".sentiment-card").forEach((card) => {
    card.addEventListener("click", () => {
      document
        .querySelectorAll(".sentiment-card")
        .forEach((c) => c.classList.remove("active"));
      card.classList.add("active");
      newsFilter = card.dataset.sentiment || "";
      fetchNews();
    });
  });
}

// ==================== TRADINGVIEW CHART MODAL ====================
function openChartModal(ticker) {
  const modal = document.getElementById("chart-modal");
  const title = document.getElementById("chart-modal-title");
  const container = document.getElementById("chart-container");
  const kiteLink = document.getElementById("chart-link-kite");
  const tvLink = document.getElementById("chart-link-tv");

  title.textContent = ticker;
  kiteLink.href = `https://kite.zerodha.com/chart/ext/ciq/NSE/${ticker}`;
  tvLink.href = `https://www.tradingview.com/chart/?symbol=NSE%3A${ticker}`;

  // Clear previous widget
  container.innerHTML = "";

  // Use iframe approach for reliable symbol loading
  const currentTheme =
    document.documentElement.getAttribute("data-theme") || "dark";
  const tvTheme = currentTheme === "light" ? "light" : "dark";
  const widgetConfig = {
    autosize: true,
    symbol: `NSE:${ticker}`,
    interval: "1",
    timezone: "Asia/Kolkata",
    theme: tvTheme,
    style: "1",
    locale: "en",
    allow_symbol_change: true,
    calendar: false,
    hide_volume: false,
    support_host: "https://www.tradingview.com",
    studies: ["STD;VWAP", "STD;RSI", "STD;MACD"],
  };

  const iframe = document.createElement("iframe");
  iframe.style.width = "100%";
  iframe.style.height = "100%";
  iframe.style.border = "none";
  iframe.setAttribute("allowfullscreen", "true");
  iframe.src = `https://s.tradingview.com/widgetembed/?hideideas=1&overrides={}&enabled_features=[]&disabled_features=[]&locale=en#${encodeURIComponent(JSON.stringify(widgetConfig))}`;
  container.appendChild(iframe);

  modal.classList.remove("hidden");

  // Close on Escape key
  document.addEventListener("keydown", _chartEscHandler);
}

function _chartEscHandler(e) {
  if (e.key === "Escape") closeChartModal();
}

function closeChartModal() {
  const modal = document.getElementById("chart-modal");
  const container = document.getElementById("chart-container");
  modal.classList.add("hidden");
  container.innerHTML = "";
  document.removeEventListener("keydown", _chartEscHandler);
}

// ==================== THEME SWITCHER ====================
function setupThemeSwitcher() {
  // Load saved theme
  const saved = localStorage.getItem("screener-theme") || "dark";
  applyTheme(saved);

  document.querySelectorAll(".theme-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const theme = btn.dataset.theme;
      applyTheme(theme);
      localStorage.setItem("screener-theme", theme);
    });
  });
}

function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  document.querySelectorAll(".theme-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.theme === theme);
  });
}

// ==================== IN NEWS STOCKS ====================
function showNewsStocks() {
  const popup = document.getElementById("news-stocks-popup");
  const body = document.getElementById("news-stocks-body");

  popup.classList.remove("hidden");

  // Fetch news and screener data to cross-reference
  Promise.all([
    fetch("/api/news").then((r) => r.json()),
    fetch("/api/screener?bias=All&min_score=0&search=&sort=score").then((r) =>
      r.json(),
    ),
  ])
    .then(([newsData, screenerData]) => {
      const articles = newsData.news || [];
      const stocks = screenerData.stocks || [];
      const tickerSet = new Set(stocks.map((s) => s.ticker));

      // Find stocks mentioned in news titles
      const stockMentions = {};

      articles.forEach((article) => {
        const text = (article.title || "").toUpperCase();
        tickerSet.forEach((ticker) => {
          // Match ticker name in title (word boundary check)
          if (
            text.includes(ticker) ||
            text.includes(ticker.replace(/&/, " AND "))
          ) {
            if (!stockMentions[ticker]) {
              stockMentions[ticker] = { count: 0, articles: [] };
            }
            stockMentions[ticker].count++;
            stockMentions[ticker].articles.push(article.title);
          }
        });
      });

      // Also check common company name mappings
      const nameMap = {
        RELIANCE: ["RELIANCE", "RIL", "MUKESH AMBANI", "JIO"],
        TCS: ["TCS", "TATA CONSULTANCY"],
        INFY: ["INFOSYS", "INFY"],
        HDFCBANK: ["HDFC BANK", "HDFCBANK"],
        ICICIBANK: ["ICICI BANK", "ICICIBANK"],
        SBIN: ["SBI", "STATE BANK"],
        WIPRO: ["WIPRO"],
        HCLTECH: ["HCL TECH", "HCLTECH"],
        TATAMOTORS: ["TATA MOTORS", "TATAMOTORS"],
        TATASTEEL: ["TATA STEEL", "TATASTEEL"],
        BHARTIARTL: ["BHARTI AIRTEL", "AIRTEL", "BHARTIARTL"],
        BAJFINANCE: ["BAJAJ FINANCE", "BAJFINANCE"],
        MARUTI: ["MARUTI", "MARUTI SUZUKI"],
        SUNPHARMA: ["SUN PHARMA", "SUNPHARMA"],
        ITC: ["ITC"],
        LT: ["L&T", "LARSEN"],
        AXISBANK: ["AXIS BANK", "AXISBANK"],
        KOTAKBANK: ["KOTAK", "KOTAKBANK"],
        HINDUNILVR: ["HUL", "HINDUSTAN UNILEVER", "HINDUNILVR"],
        ADANIENT: ["ADANI ENT", "ADANIENT", "ADANI"],
        ADANIPORTS: ["ADANI PORT", "ADANIPORTS"],
        NESTLEIND: ["NESTLE", "NESTLEIND"],
        ASIANPAINT: ["ASIAN PAINT", "ASIANPAINT"],
        ULTRACEMCO: ["ULTRATECH", "ULTRACEMCO"],
        POWERGRID: ["POWER GRID", "POWERGRID"],
        NTPC: ["NTPC"],
        ONGC: ["ONGC"],
        COALINDIA: ["COAL INDIA", "COALINDIA"],
        JSWSTEEL: ["JSW STEEL", "JSWSTEEL"],
        TECHM: ["TECH MAHINDRA", "TECHM"],
      };

      articles.forEach((article) => {
        const text = (article.title || "").toUpperCase();
        Object.entries(nameMap).forEach(([ticker, names]) => {
          if (!tickerSet.has(ticker)) return;
          for (const name of names) {
            if (text.includes(name)) {
              if (!stockMentions[ticker]) {
                stockMentions[ticker] = { count: 0, articles: [] };
              }
              // Avoid double counting same article
              if (!stockMentions[ticker].articles.includes(article.title)) {
                stockMentions[ticker].count++;
                stockMentions[ticker].articles.push(article.title);
              }
              break;
            }
          }
        });
      });

      const sorted = Object.entries(stockMentions).sort(
        (a, b) => b[1].count - a[1].count,
      );

      if (sorted.length === 0) {
        body.innerHTML =
          '<p class="text-muted" style="text-align:center;padding:30px;">No stock tickers found in today\'s news headlines.</p>';
        return;
      }

      body.innerHTML = sorted
        .map(
          ([ticker, data]) => `
          <div class="news-stock-item" onclick="window.open('https://www.tradingview.com/chart/?symbol=NSE%3A${ticker}', '_blank')">
            <div>
              <span class="news-stock-ticker">${ticker}</span>
              <span class="news-stock-articles">${data.articles[0].substring(0, 70)}${data.articles[0].length > 70 ? "..." : ""}</span>
            </div>
            <div class="news-stock-right">
              <span class="news-stock-count">${data.count} article${data.count > 1 ? "s" : ""}</span>
            </div>
          </div>
        `,
        )
        .join("");
    })
    .catch(() => {
      body.innerHTML =
        '<p class="text-muted" style="text-align:center;padding:30px;">Error loading data.</p>';
    });

  document.addEventListener("keydown", _newsPopupEscHandler);
}

function _newsPopupEscHandler(e) {
  if (e.key === "Escape") closeNewsStocksPopup();
}

function closeNewsStocksPopup() {
  document.getElementById("news-stocks-popup").classList.add("hidden");
  document.removeEventListener("keydown", _newsPopupEscHandler);
}

// ==================== AUTO TRADING TAB ====================
let tradingRefreshTimer = null;

function fetchTradingStatus() {
  fetch("/api/trading/status")
    .then((r) => r.json())
    .then((data) => {
      renderTradingDashboard(data);
      // Auto-refresh trading tab every 10 seconds when active
      if (currentTab === "trading" && !tradingRefreshTimer) {
        tradingRefreshTimer = setInterval(() => {
          if (currentTab === "trading") {
            fetchTradingStatus();
          } else {
            clearInterval(tradingRefreshTimer);
            tradingRefreshTimer = null;
          }
        }, 10000);
      }
    })
    .catch((err) => console.error("Trading status error:", err));
}

function renderTradingDashboard(data) {
  if (!data) return;

  // Mode badge
  const modeBadge = document.getElementById("trading-mode-badge");
  const modeLabel = document.getElementById("trading-mode-label");
  if (modeBadge) {
    modeBadge.textContent = data.trading_mode === "live" ? "LIVE" : "PAPER";
    modeBadge.style.color =
      data.trading_mode === "live" ? "var(--red)" : "var(--orange)";
  }
  if (modeLabel) {
    modeLabel.textContent =
      data.trading_mode === "live" ? "LIVE MODE" : "PAPER MODE";
    modeLabel.className =
      "trading-mode-label" + (data.trading_mode === "live" ? " live" : "");
  }

  // Auto-trade toggle
  const toggle = document.getElementById("auto-trade-toggle");
  const toggleLabel = document.getElementById("auto-trade-label");
  if (toggle) {
    toggle.checked = data.auto_trade_enabled;
    toggle.onchange = () => toggleAutoTrading(toggle.checked);
  }
  if (toggleLabel) {
    toggleLabel.textContent = data.auto_trade_enabled
      ? "Auto-Trade: ON"
      : "Auto-Trade: OFF";
    toggleLabel.className =
      "auto-trade-label" + (data.auto_trade_enabled ? " on" : "");
  }

  // Risk cards
  const risk = data.risk || {};
  const dailyPnl = risk.daily_pnl || 0;
  const pnlEl = document.getElementById("t-daily-pnl");
  if (pnlEl) {
    pnlEl.textContent = `${dailyPnl >= 0 ? "+" : ""}${Number(dailyPnl).toLocaleString("en-IN")}`;
    pnlEl.className = `summary-value ${dailyPnl >= 0 ? "pnl-positive" : "pnl-negative"}`;
  }

  const realisedEl = document.getElementById("t-realised");
  if (realisedEl) {
    const r = risk.realised_pnl || 0;
    realisedEl.textContent = `${r >= 0 ? "+" : ""}${Number(r).toLocaleString("en-IN")}`;
    realisedEl.className = `summary-value ${r >= 0 ? "pnl-positive" : "pnl-negative"}`;
  }

  const unrealisedEl = document.getElementById("t-unrealised");
  if (unrealisedEl) {
    const u = risk.unrealised_pnl || 0;
    unrealisedEl.textContent = `${u >= 0 ? "+" : ""}${Number(u).toLocaleString("en-IN")}`;
    unrealisedEl.className = `summary-value ${u >= 0 ? "pnl-positive" : "pnl-negative"}`;
  }

  const posEl = document.getElementById("t-open-pos");
  if (posEl)
    posEl.textContent = `${risk.open_positions || 0}/${risk.max_concurrent || 3}`;

  const ordersEl = document.getElementById("t-orders");
  if (ordersEl)
    ordersEl.textContent = `${risk.orders_today || 0}/${risk.max_orders_day || 10}`;

  const winEl = document.getElementById("t-win-rate");
  if (winEl) winEl.textContent = `${risk.win_rate || 0}%`;

  const haltedEl = document.getElementById("t-halted");
  if (haltedEl) {
    haltedEl.textContent = risk.trading_halted ? "YES" : "No";
    haltedEl.className = `summary-value ${risk.trading_halted ? "text-red" : "text-green"}`;
  }

  // Active positions table
  renderActivePositions(data.active_positions || []);

  // Trade log
  renderTradeLog(data.trades || []);
}

function renderActivePositions(positions) {
  const tbody = document.getElementById("positions-tbody");
  if (!tbody) return;

  if (!positions || positions.length === 0) {
    tbody.innerHTML =
      '<tr><td colspan="13" class="text-muted" style="text-align:center; padding:30px;">No active positions</td></tr>';
    return;
  }

  tbody.innerHTML = positions
    .map((p) => {
      const pnl =
        (p.exit_price || 0) > 0
          ? (p.exit_price - p.entry_price) * p.quantity
          : 0;
      const pnlClass = pnl >= 0 ? "pnl-positive" : "pnl-negative";
      const phaseClass = (p.trailing_phase || "initial")
        .toLowerCase()
        .replace("_", "-");

      return `
      <tr>
        <td><a href="https://kite.zerodha.com/markets/chart/web/tvc/NFO-OPT/${encodeURIComponent(p.tradingsymbol || "")}/${encodeURIComponent(p.instrument_token || "")}" target="_blank" rel="noopener" style="color:var(--cyan);font-weight:700;text-decoration:none;cursor:pointer;" title="Open ${p.tradingsymbol || p.ticker} chart on Kite">${p.ticker}</a></td>
        <td><span class="badge ${p.option_type === "CE" ? "badge-bullish" : "badge-bearish"}">${p.option_type}</span></td>
        <td>${p.strike}</td>
        <td>${p.entry_price}</td>
        <td>--</td>
        <td>${p.quantity}</td>
        <td class="${pnlClass}">${pnl >= 0 ? "+" : ""}${Number(pnl).toLocaleString("en-IN")}</td>
        <td>${p.sl}</td>
        <td style="color:var(--cyan);font-weight:700;">${p.trailing_sl}</td>
        <td>${p.target1}</td>
        <td>${p.target2}</td>
        <td><span class="phase-badge ${phaseClass}">${p.trailing_phase || "INITIAL"}</span></td>
        <td>${p.score}</td>
      </tr>
    `;
    })
    .join("");
}

function renderTradeLog(trades) {
  const tbody = document.getElementById("tradelog-tbody");
  if (!tbody) return;

  const closed = (trades || []).filter((t) => t.status === "CLOSED");
  if (closed.length === 0) {
    tbody.innerHTML =
      '<tr><td colspan="10" class="text-muted" style="text-align:center; padding:30px;">No trades today</td></tr>';
    return;
  }

  tbody.innerHTML = closed
    .map((t) => {
      const pnlClass = t.pnl >= 0 ? "pnl-positive" : "pnl-negative";
      const phaseClass = (t.trailing_phase || "initial")
        .toLowerCase()
        .replace("_", "-");
      return `
      <tr>
        <td style="font-size:0.7rem;">${t.trade_id || ""}</td>
        <td><a href="https://kite.zerodha.com/markets/chart/web/tvc/NFO-OPT/${encodeURIComponent(t.tradingsymbol || "")}/${encodeURIComponent(t.instrument_token || "")}" target="_blank" rel="noopener" style="color:var(--cyan);font-weight:700;text-decoration:none;cursor:pointer;" title="Open ${t.tradingsymbol || t.ticker} chart on Kite">${t.ticker}</a></td>
        <td><span class="badge ${t.option_type === "CE" ? "badge-bullish" : "badge-bearish"}">${t.option_type}</span></td>
        <td>${t.entry_price}</td>
        <td>${t.exit_price || "--"}</td>
        <td>${t.quantity}</td>
        <td class="${pnlClass}">${t.pnl >= 0 ? "+" : ""}${Number(t.pnl).toLocaleString("en-IN")}</td>
        <td>${t.exit_reason || "--"}</td>
        <td><span class="phase-badge ${phaseClass}">${t.trailing_phase || "--"}</span></td>
        <td>${t.score || "--"}</td>
      </tr>
    `;
    })
    .join("");
}

function fetchTradingConfig() {
  fetch("/api/trading/config")
    .then((r) => r.json())
    .then((data) => {
      const el = document.getElementById("trading-config");
      if (!el || !data) return;
      el.innerHTML = `
        <div class="config-item"><span class="config-label">Trading Mode</span><span class="config-value">${(data.trading_mode || "paper").toUpperCase()}</span></div>
        <div class="config-item"><span class="config-label">Capital</span><span class="config-value">Rs ${Number(data.capital || 0).toLocaleString("en-IN")}</span></div>
        <div class="config-item"><span class="config-label">Max Risk/Trade</span><span class="config-value">${data.max_risk_per_trade_pct || 2}%</span></div>
        <div class="config-item"><span class="config-label">Daily Loss Limit</span><span class="config-value">${data.max_portfolio_risk_pct || 10}%</span></div>
        <div class="config-item"><span class="config-label">Max Concurrent</span><span class="config-value">${data.max_concurrent || 3}</span></div>
        <div class="config-item"><span class="config-label">Entry Score</span><span class="config-value">>= ${data.entry_score_threshold || 70}</span></div>
        <div class="config-item"><span class="config-label">Min Signals</span><span class="config-value">>= ${data.min_strong_signals || 3}</span></div>
        <div class="config-item"><span class="config-label">Delta Range</span><span class="config-value">${(data.delta_range || [0.4, 0.6]).join(" - ")}</span></div>
        <div class="config-item"><span class="config-label">SL ATR Mult</span><span class="config-value">${data.sl_atr_multiplier || 1.5}x</span></div>
        <div class="config-item"><span class="config-label">T1 R:R</span><span class="config-value">1:${data.target1_rr || 1.5}</span></div>
        <div class="config-item"><span class="config-label">TSL Breakeven</span><span class="config-value">${data.tsl_breakeven_pct || 5}% gain</span></div>
        <div class="config-item"><span class="config-label">Monitor Interval</span><span class="config-value">${data.monitor_interval || 30}s</span></div>
      `;
    })
    .catch(() => {});
}

function toggleAutoTrading(enabled) {
  fetch("/api/trading/toggle", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled }),
  })
    .then((r) => r.json())
    .then((data) => {
      const label = document.getElementById("auto-trade-label");
      if (label) {
        label.textContent = data.auto_trade_enabled
          ? "Auto-Trade: ON"
          : "Auto-Trade: OFF";
        label.className =
          "auto-trade-label" + (data.auto_trade_enabled ? " on" : "");
      }
    })
    .catch((err) => console.error("Toggle error:", err));
}

function manualSquareOff() {
  if (!confirm("Are you sure you want to square off ALL open positions?"))
    return;
  fetch("/api/trading/square-off", { method: "POST" })
    .then((r) => r.json())
    .then(() => {
      fetchTradingStatus();
    })
    .catch((err) => console.error("Square-off error:", err));
}

function testTelegram() {
  const btn = document.getElementById("btn-telegram-test");
  if (btn) {
    btn.textContent = "Sending...";
    btn.disabled = true;
  }
  fetch("/api/trading/telegram-test", { method: "POST" })
    .then((r) => r.json())
    .then((data) => {
      if (btn) {
        btn.textContent = data.success ? "Sent!" : "Failed";
        btn.disabled = false;
        setTimeout(() => {
          btn.textContent = "Test Telegram";
        }, 2000);
      }
    })
    .catch(() => {
      if (btn) {
        btn.textContent = "Test Telegram";
        btn.disabled = false;
      }
    });
}

function runSimulation() {
  const dateInput = document.getElementById("sim-date");
  const stocksInput = document.getElementById("sim-stocks");
  const telegramCheck = document.getElementById("sim-telegram");
  const btn = document.getElementById("btn-simulate");
  const status = document.getElementById("sim-status");
  const resultsDiv = document.getElementById("sim-results");
  const resultsContent = document.getElementById("sim-results-content");

  const simDate = dateInput ? dateInput.value : "";
  const stocksText = stocksInput ? stocksInput.value.trim() : "";

  if (!simDate) {
    alert("Please select a date");
    return;
  }
  if (!stocksText) {
    alert("Please enter stock tickers");
    return;
  }

  const stocks = stocksText
    .split(",")
    .map((s) => s.trim().toUpperCase())
    .filter((s) => s);

  btn.disabled = true;
  btn.textContent = "Running...";
  status.textContent =
    "Simulation in progress (this may take a few minutes)...";
  status.style.color = "#f0b90b";
  resultsDiv.style.display = "none";

  fetch("/api/trading/simulate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      date: simDate,
      stocks: stocks,
      send_telegram: telegramCheck ? telegramCheck.checked : true,
      delay: 0.5,
    }),
  })
    .then((r) => r.json())
    .then((data) => {
      btn.disabled = false;
      btn.textContent = "Run Simulation";

      if (data.error) {
        status.textContent = "Error: " + data.error;
        status.style.color = "#ef5350";
        return;
      }

      status.textContent = "Simulation complete!";
      status.style.color = "#26a69a";

      const pnlColor = data.total_pnl >= 0 ? "#26a69a" : "#ef5350";
      let html = `
        <div class="sim-summary">
          <span>Date: <b>${data.date}</b></span>
          <span>Stocks: <b>${data.stocks_scanned}</b></span>
          <span>Bars: <b>${data.bars_replayed}</b></span>
          <span>Trades: <b>${data.total_trades}</b></span>
          <span>W/L: <b>${data.winners}/${data.losers}</b></span>
          <span>Win Rate: <b>${data.win_rate}%</b></span>
          <span style="color:${pnlColor}">P&L: <b>Rs ${Number(data.total_pnl).toLocaleString("en-IN", { minimumFractionDigits: 2 })}</b></span>
        </div>`;

      if (data.trades && data.trades.length > 0) {
        html += `<table class="screener-table trading-table" style="margin-top:10px;">
          <thead><tr>
            <th>ID</th><th>TICKER</th><th>TYPE</th><th>STRIKE</th>
            <th>ENTRY</th><th>EXIT</th><th>QTY</th><th>P&L</th><th>REASON</th><th>PHASE</th>
          </tr></thead><tbody>`;
        data.trades.forEach((t) => {
          const tPnlColor = t.pnl >= 0 ? "pnl-positive" : "pnl-negative";
          html += `<tr>
            <td>${t.trade_id}</td>
            <td><a href="https://kite.zerodha.com/markets/chart/web/tvc/NFO-OPT/${encodeURIComponent(t.tradingsymbol || "")}/${encodeURIComponent(t.instrument_token || "")}" target="_blank" rel="noopener" style="color:var(--cyan);font-weight:700;text-decoration:none;cursor:pointer;" title="Open ${t.tradingsymbol || t.ticker} chart on Kite">${t.ticker}</a></td>
            <td>${t.option_type}</td>
            <td>${t.strike}</td>
            <td>${t.entry_premium}</td>
            <td>${t.exit_premium}</td>
            <td>${t.qty}</td>
            <td class="${tPnlColor}">${t.pnl >= 0 ? "+" : ""}${Number(t.pnl).toFixed(2)}</td>
            <td>${t.reason}</td>
            <td><span class="phase-badge phase-${(t.trailing_phase || "INITIAL").toLowerCase()}">${t.trailing_phase || "-"}</span></td>
          </tr>`;
        });
        html += "</tbody></table>";
      }

      resultsContent.innerHTML = html;
      resultsDiv.style.display = "block";
    })
    .catch((err) => {
      btn.disabled = false;
      btn.textContent = "Run Simulation";
      status.textContent = "Error: " + err.message;
      status.style.color = "#ef5350";
    });
}
