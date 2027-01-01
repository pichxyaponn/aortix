(function () {
  var root = document.documentElement;
  var saved = localStorage.getItem("aortix-theme");
  if (saved === "light" || saved === "dark") {
    root.setAttribute("data-theme", saved);
  }
  var themeBtn = document.querySelector("[data-theme-toggle]");
  if (themeBtn) {
    themeBtn.addEventListener("click", function () {
      var next = root.getAttribute("data-theme") === "light" ? "dark" : "light";
      root.setAttribute("data-theme", next);
      localStorage.setItem("aortix-theme", next);
    });
  }

  /* Mobile sidebar drawer */
  var menuBtn = document.querySelector("[data-menu-toggle]");
  var sidebar = document.querySelector(".sidebar");
  if (menuBtn && sidebar) {
    menuBtn.addEventListener("click", function () {
      sidebar.classList.toggle("open");
    });
  }

  /* Copy buttons (code blocks & install pill) */
  document.querySelectorAll("[data-copy]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var target = btn.getAttribute("data-copy-text");
      if (!target) {
        var scope = btn.closest(".code-block, .showcase-window, .install-pill");
        var active = scope ? (scope.querySelector(".tab-panel.active pre code") || scope.querySelector("pre code") || scope.querySelector("code")) : null;
        target = active ? active.textContent || "" : "";
      }
      if (!target) return;
      navigator.clipboard.writeText(target).then(function () {
        var orig = btn.textContent;
        btn.textContent = "Copied";
        btn.classList.add("copied");
        setTimeout(function () {
          btn.textContent = orig;
          btn.classList.remove("copied");
        }, 1400);
      });
    });
  });

  /* Hero code tabs */
  document.querySelectorAll("[data-tabs]").forEach(function (wrap) {
    var tabs = wrap.querySelectorAll("[data-tab]");
    var panels = wrap.querySelectorAll("[data-panel]");
    var footLabel = wrap.querySelector("[data-tab-note]");
    tabs.forEach(function (tab) {
      tab.addEventListener("click", function () {
        var id = tab.getAttribute("data-tab");
        tabs.forEach(function (t) { t.classList.toggle("active", t === tab); });
        panels.forEach(function (p) { p.classList.toggle("active", p.getAttribute("data-panel") === id); });
        if (footLabel) footLabel.textContent = tab.getAttribute("data-note") || "";
      });
    });
  });

  /* Cursor-tracking spotlight on Bento cards */
  document.querySelectorAll(".bento-card").forEach(function (card) {
    card.addEventListener("pointermove", function (e) {
      var r = card.getBoundingClientRect();
      card.style.setProperty("--mx", (e.clientX - r.left) + "px");
      card.style.setProperty("--my", (e.clientY - r.top) + "px");
    });
  });

  /* Interactive Wire & SSE Simulator */
  var simShell = document.querySelector("[data-simulator]");
  if (simShell) {
    var reqOut = simShell.querySelector("[data-sim-req]");
    var resOut = simShell.querySelector("[data-sim-res]");
    var statusEl = simShell.querySelector("[data-sim-status]");
    var metaEl = simShell.querySelector("[data-sim-meta]");
    var sseTimer = null;
    var SCENARIOS = {
      plaintext: {
        status: "200 OK",
        cls: "ok",
        meta: "126B wire · 0 heap allocs · 0 arm64 spills",
        req: "GET /plaintext HTTP/1.1\nHost: 127.0.0.1:8080\nConnection: keep-alive\n\n",
        res: "HTTP/1.1 200 OK\nServer: A\nDate: Fri, 01 Jan 2027 15:00:00 GMT\nContent-Length: 13\nContent-Type: text/plain\n\nHello, World!"
      },
      create_ok: {
        status: "201 Created + SSE",
        cls: "ok",
        meta: "Schema validated · published to SseHub topic 'items'",
        req: "POST /api/v1/items HTTP/1.1\nHost: 127.0.0.1:8080\nContent-Type: application/json\n\n{\n  \"title\": \"Ship aortix v0.6.0\"\n}",
        res: "HTTP/1.1 201 Created\nContent-Type: application/json\nX-Content-Type-Options: nosniff\n\n{\"id\":1,\"title\":\"Ship aortix v0.6.0\",\"format\":\"full\"}\n\n--- pushed to subscribers on GET /events ---\nevent: item.created\nid: 2\ndata: Ship aortix v0.6.0\n"
      },
      create_422: {
        status: "422 Unprocessable",
        cls: "warn",
        meta: "Automatic RouteDoc contract rejection · bounded 64 issues",
        req: "POST /api/v1/items HTTP/1.1\nHost: 127.0.0.1:8080\nContent-Type: application/json\n\n{\n  \"title\": \"\",\n  \"extra\": true\n}",
        res: "HTTP/1.1 422 Unprocessable Entity\nContent-Type: application/json\nX-Content-Type-Options: nosniff\n\n{\n  \"error\": \"validation_failed\",\n  \"issues\": [\n    {\"path\": \"title\", \"message\": \"length must be at least 1\"},\n    {\"path\": \"extra\", \"message\": \"unknown field not allowed\"}\n  ]\n}"
      },
      sse_replay: {
        status: "200 SSE Stream",
        cls: "ok",
        meta: "Transfer-Encoding: chunked · Last-Event-ID replay · clean SIGTERM",
        req: "GET /events HTTP/1.1\nHost: 127.0.0.1:8080\nAccept: text/event-stream\nLast-Event-ID: 1\n\n",
        frames: [
          "HTTP/1.1 200 OK\nContent-Type: text/event-stream\nCache-Control: no-cache, no-transform\nX-Accel-Buffering: no\nTransfer-Encoding: chunked\n\n",
          "retry: 3000\n\n",
          "event: connected\ndata: ready\n\n",
          "event: item.created\nid: 2\ndata: Ship aortix v0.6.0\n\n",
          ": keepalive\n\n"
        ]
      }
    };

    function runScenario(key) {
      if (sseTimer) { clearInterval(sseTimer); sseTimer = null; }
      var sc = SCENARIOS[key];
      if (!sc) return;
      simShell.querySelectorAll("[data-sim-key]").forEach(function (b) {
        b.classList.toggle("active", b.getAttribute("data-sim-key") === key);
      });
      reqOut.textContent = sc.req;
      statusEl.textContent = sc.status;
      statusEl.className = "sim-status " + sc.cls;
      metaEl.textContent = sc.meta;
      if (sc.frames) {
        resOut.textContent = sc.frames[0];
        var idx = 1;
        sseTimer = setInterval(function () {
          if (idx >= sc.frames.length) { clearInterval(sseTimer); sseTimer = null; return; }
          resOut.textContent += sc.frames[idx++];
        }, 280);
      } else {
        resOut.textContent = sc.res;
      }
    }

    simShell.querySelectorAll("[data-sim-key]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        runScenario(btn.getAttribute("data-sim-key"));
      });
    });
    runScenario("plaintext");
  }

  /* Interactive Benchmark Tabs + Animated Bar Reveal */
  document.querySelectorAll("[data-bench-panel]").forEach(function (panel) {
    var btns = panel.querySelectorAll("[data-bench-tab]");
    var views = panel.querySelectorAll("[data-bench-view]");
    function revealBars(container) {
      container.querySelectorAll(".bench-fill").forEach(function (bar) {
        bar.classList.remove("ready");
        void bar.offsetWidth;
        bar.classList.add("ready");
      });
    }
    btns.forEach(function (btn) {
      btn.addEventListener("click", function () {
        var key = btn.getAttribute("data-bench-tab");
        btns.forEach(function (b) { b.classList.toggle("active", b === btn); });
        views.forEach(function (v) {
          var on = v.getAttribute("data-bench-view") === key;
          v.classList.toggle("active", on);
          if (on) revealBars(v);
        });
      });
    });
    if ("IntersectionObserver" in window) {
      var obs = new IntersectionObserver(function (entries) {
        entries.forEach(function (en) {
          if (en.isIntersecting) {
            panel.querySelectorAll(".bench-scenario.active").forEach(revealBars);
            obs.disconnect();
          }
        });
      }, { threshold: 0.12 });
      obs.observe(panel);
    } else {
      panel.querySelectorAll(".bench-scenario.active").forEach(revealBars);
    }
  });

  /* Docs TOC scroll-spy */
  var tocLinks = Array.prototype.slice.call(document.querySelectorAll(".toc a[href^='#']"));
  if (tocLinks.length && "IntersectionObserver" in window) {
    var headings = tocLinks.map(function (a) { return document.getElementById(a.getAttribute("href").slice(1)); }).filter(Boolean);
    var spy = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (en.isIntersecting) {
          tocLinks.forEach(function (a) {
            a.classList.toggle("active", a.getAttribute("href") === "#" + en.target.id);
          });
        }
      });
    }, { rootMargin: "-76px 0px -70% 0px" });
    headings.forEach(function (h) { spy.observe(h); });
  }

  /* Command-K Spotlight Search */
  var backdrop = document.querySelector("[data-search-backdrop]");
  var input = document.querySelector("[data-search-input]");
  var list = document.querySelector("[data-search-results]");
  var indexData = null;
  var selIdx = 0;

  function loadIndex() {
    if (indexData) return Promise.resolve(indexData);
    var url = backdrop ? backdrop.getAttribute("data-index-url") : null;
    if (!url) return Promise.resolve([]);
    return fetch(url).then(function (r) { return r.json(); }).then(function (d) {
      indexData = d;
      return d;
    }).catch(function () { return []; });
  }

  function updateSel() {
    if (!list) return;
    var items = list.querySelectorAll(".search-item");
    items.forEach(function (el, idx) { el.classList.toggle("selected", idx === selIdx); });
  }

  function renderResults(q) {
    if (!list) return;
    var query = (q || "").trim().toLowerCase();
    loadIndex().then(function (items) {
      var matches = items.filter(function (it) {
        if (!query) return true;
        return (it.title + " " + it.description + " " + it.text).toLowerCase().indexOf(query) !== -1;
      }).slice(0, 10);
      selIdx = 0;
      if (!matches.length) {
        list.innerHTML = '<div class="search-empty">No matching docs found.</div>';
        return;
      }
      list.innerHTML = matches.map(function (it, idx) {
        return '<a class="search-item' + (idx === 0 ? ' selected' : '') + '" href="' + it.url + '">' +
          '<div class="search-item-title">' + it.title + '</div>' +
          '<div class="search-item-desc">' + it.description + '</div></a>';
      }).join("");
    });
  }

  function openSearch() {
    if (!backdrop) return;
    backdrop.classList.add("open");
    renderResults(input ? input.value : "");
    if (input) { input.focus(); input.select(); }
  }
  function closeSearch() {
    if (backdrop) backdrop.classList.remove("open");
  }

  document.querySelectorAll("[data-search-open]").forEach(function (b) {
    b.addEventListener("click", openSearch);
  });
  if (backdrop) {
    backdrop.addEventListener("click", function (e) {
      if (e.target === backdrop) closeSearch();
    });
  }
  if (input) {
    input.addEventListener("input", function () { renderResults(input.value); });
    input.addEventListener("keydown", function (e) {
      var items = list ? list.querySelectorAll(".search-item") : [];
      if (!items.length) return;
      if (e.key === "ArrowDown") { e.preventDefault(); selIdx = (selIdx + 1) % items.length; updateSel(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); selIdx = (selIdx - 1 + items.length) % items.length; updateSel(); }
      else if (e.key === "Enter" && items[selIdx]) { e.preventDefault(); window.location.href = items[selIdx].getAttribute("href"); }
    });
  }
  document.addEventListener("keydown", function (e) {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      openSearch();
    } else if (e.key === "/" && document.activeElement.tagName !== "INPUT" && document.activeElement.tagName !== "TEXTAREA") {
      e.preventDefault();
      openSearch();
    } else if (e.key === "Escape") {
      closeSearch();
    }
  });
})();
