(function () {
  // Tabs, lazy panel loading and polling for the dashboard. The initial tab
  // is the server's saved one (body[data-active-tab]) unless the URL has a
  // #hash; clicking a tab sets the hash and tells the server.

  // A refresh mid-edit would discard whatever is half-typed. Only text-like
  // fields count: a checkbox or select keeps focus after a toggle and would
  // otherwise stall polling until the user clicks elsewhere.
  var TEXT_TYPES = ["text", "search", "number", "email", "url", "password"];
  window.isEditing = function () {
    // An open rename form counts even once focus has moved to its buttons.
    if (document.querySelector(".rename-form:not([hidden])")) return true;
    var el = document.activeElement;
    if (!el) return false;
    if (el.tagName === "TEXTAREA") return true;
    if (el.tagName !== "INPUT") return false;
    var type = (el.getAttribute("type") || "text").toLowerCase();
    return TEXT_TYPES.indexOf(type) !== -1;
  };

  // Lazy-load a panel the first time it becomes active, then keep it fresh.
  // Only the visible panel polls, never while the tab is hidden, a field is
  // being edited, or another request is in flight.
  function loadPanel(panel) {
    if (panel.dataset.loaded || !panel.dataset.src) return;
    panel.dataset.loaded = "1";
    var inner = panel.querySelector("div");
    inner.setAttribute("hx-get", panel.dataset.src);
    var trig = "load";
    if (panel.dataset.poll) {
      trig += ", every " + panel.dataset.poll +
        " [document.getElementById('" + panel.id + "').classList.contains('active')" +
        " && !document.hidden && !isEditing()" +
        " && !document.querySelector('.htmx-request')]";
    }
    inner.setAttribute("hx-trigger", trig);
    htmx.process(inner);
  }

  function show(name) {
    var btn = document.querySelector('.tab[data-tab="' + CSS.escape(name) + '"]');
    if (!btn) { btn = document.querySelector(".tab"); name = btn.dataset.tab; }
    document.querySelectorAll(".tab").forEach(function (t) {
      t.classList.toggle("active", t === btn);
    });
    var id = "panel-" + name;
    document.querySelectorAll(".panel").forEach(function (p) {
      var on = p.id === id;
      p.classList.toggle("active", on);
      if (on) { loadPanel(p); refreshPanel(p); }
    });
  }

  // Switching back to an already-loaded panel shows data from when it was
  // last polled; fetch fresh data now (unless the user is mid-edit).
  function refreshPanel(panel) {
    if (!panel.dataset.src) return;
    if (panel.dataset.shown && !isEditing()) {
      htmx.ajax("GET", panel.dataset.src, {target: panel.querySelector("div")});
    }
    panel.dataset.shown = "1";
  }

  function saveTab(name) {
    fetch("/ui/tab", {
      method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({tab: name}),
    }).catch(function () {});
  }

  function init() {
    var activeTab = document.body.dataset.activeTab || "";
    var hash = location.hash.slice(1);
    show(hash || activeTab);
    initViews();

    // htmx skips 4xx bodies; a command's inline error (X-Cmd-Failed) is
    // meant to be shown, so let it swap into the form's error target.
    document.body.addEventListener("htmx:beforeSwap", function (e) {
      var xhr = e.detail.xhr;
      if (xhr && xhr.getResponseHeader("X-Cmd-Failed")) e.detail.shouldSwap = true;
    });

    // A change made inside a panel (Save, Unblock, a toggle) reloads that
    // panel at once instead of waiting for its next poll.
    document.body.addEventListener("htmx:afterRequest", function (e) {
      var cfg = e.detail.requestConfig || {};
      if (!e.detail.successful || cfg.verb === "get") return;
      // A failed command (X-Cmd-Failed) shows its error in place; a reload
      // would discard the typed text.
      if (e.detail.xhr && e.detail.xhr.getResponseHeader("X-Cmd-Failed")) return;
      // A pin adds or removes a tab, so the whole page reloads.
      if (cfg.path === "/ui/pins") { location.reload(); return; }
      reloadPanel(e.detail.elt);
    });

    document.querySelectorAll(".tab").forEach(function (t) {
      t.addEventListener("click", function () {
        location.hash = t.dataset.tab;  // fires hashchange, which shows it
        saveTab(t.dataset.tab);
      });
    });

    // Back/forward and hand-typed #fragments both route here.
    window.addEventListener("hashchange", function () {
      show(location.hash.slice(1) || activeTab);
    });
  }

  // Click-to-copy (IP, MAC). navigator.clipboard needs a secure context, and
  // the dashboard is often plain http on the LAN, so fall back to execCommand.
  window.copyText = function (btn) {
    var text = btn.dataset.copy || "";
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).catch(function () {});
      return;
    }
    var ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); } catch (e) {}
    ta.remove();
  };

  // Inline rename: the pencil swaps the name for a form that stays open
  // (and keeps its text) until UniFi confirms.
  // Floating menu on narrow screens: ☰ opens it, picking a tab closes it.
  window.navToggle = function (open) {
    var on = typeof open === "boolean" ? open : !document.body.classList.contains("nav-open");
    document.body.classList.toggle("nav-open", on);
    var b = document.querySelector(".nav-toggle");
    if (b) b.setAttribute("aria-expanded", on ? "true" : "false");
  };
  window.addEventListener("hashchange", function () { window.navToggle(false); });

  window.renameOpen = function (btn) {
    var cell = btn.closest("td");
    cell.querySelector(".name-view").hidden = true;
    var form = cell.querySelector(".rename-form");
    form.hidden = false;
    form.querySelector("input[type=text]").focus();
  };
  window.renameClose = function (btn) {
    var cell = btn.closest("td");
    cell.querySelector(".rename-form").hidden = true;
    cell.querySelector(".rename-error").textContent = "";
    cell.querySelector(".name-view").hidden = false;
  };

  function reloadPanel(el) {
    var panel = el.closest(".panel");
    if (panel) htmx.ajax("GET", panel.dataset.src, {target: panel.querySelector("div")});
  }

  // Saved view changes whose values are lists (collapsed groups, columns)
  // go as JSON: a form body cannot tell a one-item list from a string.
  function putView(el, view, patch) {
    fetch("/ui/view/" + encodeURIComponent(view), {
      method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(patch),
    }).then(function (r) { if (r.ok) reloadPanel(el); }).catch(function () {});
  }

  function initViews() {
    document.body.addEventListener("click", function (e) {
      var el = e.target.closest("[data-patch]");
      if (el) putView(el, el.dataset.view, JSON.parse(el.dataset.patch));
      // Expand/collapse a table row's detail row (client-side only).
      var tog = e.target.closest("[data-toggle-row]");
      if (tog) {
        var row = document.getElementById(tog.dataset.toggleRow);
        if (row) {
          row.hidden = !row.hidden;
          tog.setAttribute("aria-expanded", row.hidden ? "false" : "true");
        }
      }
    });
    // Column picker: all ticked means "every column", including ones an
    // extension adds later (saved as null).
    document.body.addEventListener("change", function (e) {
      var picker = e.target.closest(".col-picker");
      if (!picker) return;
      var boxes = picker.querySelectorAll("input[type=checkbox]");
      var on = [];
      boxes.forEach(function (b) { if (b.checked) on.push(b.value); });
      putView(picker, picker.dataset.view, {columns: on.length === boxes.length ? null : on});
    });

    // A panel reload must not steal the search box or close the column
    // picker: keep focus, caret, typed-ahead text and open <details>.
    // Kept per swap target, so overlapping swaps never restore each other's.
    var keptBy = new WeakMap();
    document.body.addEventListener("htmx:beforeSwap", function (e) {
      var el = document.activeElement, target = e.detail.target;
      keptBy.set(target, {
        open: Array.prototype.map.call(target.querySelectorAll("details[open][id]"),
                                       function (d) { return d.id; }),
        rows: Array.prototype.map.call(target.querySelectorAll("tr[id^=detail-]:not([hidden])"),
                                       function (r) { return r.id; }),
        id: el && el.id && target.contains(el) ? el.id : null,
        value: el && el.value, start: el && el.selectionStart, end: el && el.selectionEnd,
      });
    });
    document.body.addEventListener("htmx:afterSwap", function (e) {
      var kept = keptBy.get(e.detail.target);
      if (!kept) return;
      keptBy.delete(e.detail.target);
      kept.open.forEach(function (id) {
        var d = document.getElementById(id);
        if (d) d.open = true;
      });
      kept.rows.forEach(function (id) {
        var r = document.getElementById(id);
        if (!r) return;
        r.hidden = false;
        var b = document.querySelector('[data-toggle-row="' + id + '"]');
        if (b) b.setAttribute("aria-expanded", "true");
      });
      var el = kept.id && document.getElementById(kept.id);
      if (el) {
        var typedAhead = el.value !== kept.value;
        el.value = kept.value;
        el.focus();
        try { el.setSelectionRange(kept.start, kept.end); } catch (err) {}
        if (typedAhead) htmx.trigger(el, "keyup");  // save what the reload missed
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
