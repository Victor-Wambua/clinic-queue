// ClinicQueue browser demo. The page only draws and forwards clicks: every rule runs in Python
// (see worker.js and py/clinicdemo/api.py). Nothing here decides who is called next.
(function () {
  "use strict";

  var STORE_KEY = "clinic-queue-demo:v1";
  var VIEW_KEY = "clinic-queue-demo:view";
  var VIEWS = ["reception", "clinician", "board"];
  var TITLES = {
    reception: "Reception",
    clinician: "Clinician console",
    board: "Display board",
    all: "All three views",
  };
  var PRIORITY_LABEL = { routine: "Routine", urgent: "Urgent", emergency: "Emergency" };
  var ACTION_LABEL = {
    check_in: "Checked in",
    call: "Called",
    recall: "Recalled",
    start: "Consultation started",
    complete: "Completed",
    skip: "Skipped",
    rejoin: "Rejoined the queue",
    cancel: "Cancelled",
    transfer: "Transferred",
    priority: "Priority changed",
    auto_no_show: "No-show (grace period over)",
  };

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  var main = $("#main");
  var state = null;
  var ready = false;
  var currentView = "reception";
  var selectedRoom = "Room 1";
  var lastMessage = { text: "", ok: true };
  var seq = 0;
  var pending = {};
  var worker = null;

  function esc(value) {
    return String(value).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function store(key, value) {
    try { localStorage.setItem(key, value); } catch (e) { /* private mode or blocked storage */ }
  }
  function load(key) {
    try { return localStorage.getItem(key); } catch (e) { return null; }
  }

  // ---- worker plumbing ---------------------------------------------------------------------

  function call(action, data, saved) {
    return new Promise(function (resolve, reject) {
      var id = ++seq;
      pending[id] = { resolve: resolve, reject: reject };
      worker.postMessage({ id: id, action: action, data: data || {}, saved: saved || null });
    });
  }

  function start() {
    try {
      worker = new Worker("worker.js", { type: "module" });
    } catch (e) {
      fail("This browser could not start the page's background worker.");
      return;
    }
    worker.onmessage = function (event) {
      var m = event.data;
      if (m.type === "progress") {
        $("#loading").textContent = m.text + "...";
      } else if (m.type === "ready") {
        onReady();
      } else if (m.type === "fatal") {
        fail("The Python runtime did not start: " + m.error);
      } else if (m.type === "reply") {
        var p = pending[m.id];
        delete pending[m.id];
        if (!p) return;
        if (m.error) p.reject(new Error(m.error)); else p.resolve(JSON.parse(m.reply));
      }
    };
    worker.onerror = function () {
      fail("The Python runtime did not start. This demo needs WebAssembly and module workers.");
    };
  }

  function fail(text) {
    $("#loading").hidden = true;
    var box = $("#load-error");
    box.textContent = text;
    box.hidden = false;
  }

  function onReady() {
    var saved = null;
    var raw = load(STORE_KEY);
    if (raw) { try { saved = JSON.parse(raw); } catch (e) { saved = null; } }
    call("init", {}, saved).then(function (reply) {
      ready = true;
      $("#loading").hidden = true;
      apply(reply, false);
      $$("button[disabled]").forEach(function (b) { b.disabled = false; });
      setView(initialView(), false);
      main.setAttribute("data-ready", "true");
      document.documentElement.setAttribute("data-demo-ready", "true");
      registerOffline();
    }).catch(function (e) { fail("The queue rules did not load: " + e.message); });
  }

  function registerOffline() {
    var local = location.hostname === "localhost" || location.hostname === "127.0.0.1";
    if (!("serviceWorker" in navigator) || !(location.protocol === "https:" || local)) return;
    navigator.serviceWorker.register("sw.js").catch(function () { /* offline cache is optional */ });
  }

  // ---- actions -----------------------------------------------------------------------------

  function act(action, data) {
    if (!ready) return Promise.resolve();
    return call(action, data).then(function (reply) {
      apply(reply, true);
      return reply;
    }).catch(function (e) {
      lastMessage = { text: "Something went wrong: " + e.message, ok: false };
      renderMessages();
    });
  }

  function apply(reply, announce) {
    state = reply.state;
    if (reply.save) store(STORE_KEY, JSON.stringify(reply.save));
    lastMessage = { text: reply.message || "", ok: reply.ok };
    var focusKey = focusedKey();
    render();
    restoreFocus(focusKey);
    if (announce && reply.message) {
      var live = $("#announce");
      live.textContent = "";
      window.setTimeout(function () { live.textContent = reply.message; }, 30);
    }
  }

  // ---- focus: a re-render must not drop the keyboard user's place ---------------------------

  function focusedKey() {
    var el = document.activeElement;
    if (!el || !main.contains(el)) return null;
    var key = el.getAttribute("data-key") || el.id;
    var view = el.closest(".view");
    return { key: key, view: view ? view.id : null, tag: el.tagName };
  }

  function restoreFocus(info) {
    if (!info) return;
    var el = null;
    if (info.key) el = document.getElementById(info.key) || $('[data-key="' + info.key + '"]');
    if (!el && info.view) {
      var view = document.getElementById(info.view);
      el = view && $("[data-primary]", view);
    }
    if (el && el !== document.activeElement) el.focus({ preventScroll: true });
  }

  // ---- rendering ---------------------------------------------------------------------------

  function typicalText(t) {
    if (t.source === "recent") return t.minutes + " min, the median of " + t.samples + " recent consultations";
    if (t.source === "blended") return t.minutes + " min, blending " + t.samples + " recent with the " + t.default + " min default";
    return t.default + " min, the default until consultations are recorded";
  }

  function flags(p) {
    var out = [];
    if (p.is_return) out.push("Return visit");
    if (p.is_late) out.push("Late booking");
    return out.map(function (f) { return '<span class="flag">' + esc(f) + "</span>"; }).join("");
  }

  function priorityOptions(selected) {
    return state.priorities.map(function (p) {
      return '<option value="' + p[0] + '"' + (p[0] === selected ? " selected" : "") + ">" + esc(p[1]) + "</option>";
    }).join("");
  }

  function queueRow(r, withActions) {
    var actions = "";
    if (withActions) {
      actions =
        '<div class="q-actions">' +
        '<label class="sr-only" for="prio-' + r.pk + '">Priority for ' + r.code + "</label>" +
        '<select id="prio-' + r.pk + '">' + priorityOptions(r.priority) + "</select>" +
        '<button type="button" class="btn btn-small" data-act="set_priority" data-ticket="' + r.pk +
        '" data-select="prio-' + r.pk + '" data-key="set-' + r.pk + '" aria-label="Set priority for ' + r.code + '">Set</button>' +
        '<button type="button" class="btn btn-small btn-danger" data-act="cancel" data-ticket="' + r.pk +
        '" data-key="cancel-' + r.pk + '" aria-label="Cancel ticket ' + r.code + '">Cancel</button>' +
        "</div>";
    }
    return (
      '<li class="q-row prio-' + r.priority + '">' +
      '<span class="q-pos"><span class="sr-only">Position </span>' + r.position + "</span>" +
      '<span class="q-code">' + esc(r.code) + "</span>" +
      '<div class="q-who"><p class="q-name">' + esc(r.name) + "</p>" +
      '<p class="q-meta"><span class="prio-text prio-' + r.priority + '">' + PRIORITY_LABEL[r.priority] + "</span>" +
      flags(r) +
      (r.bumped ? '<span class="flag flag-bump">Waited long, treated as urgent</span>' : "") +
      "<span>Waited " + r.waited + " min</span>" +
      "<span>Estimated wait: " + esc(r.estimate) + "</span></p></div>" +
      actions +
      "</li>"
    );
  }

  function renderReception() {
    var html = state.lines.map(function (line) {
      var body = line.rows.length
        ? '<ol class="queue">' + line.rows.map(function (r) { return queueRow(r, true); }).join("") + "</ol>"
        : '<p class="empty">Nobody is waiting for ' + esc(line.name) + ".</p>";
      return (
        '<section class="line-block" aria-labelledby="rq-' + line.prefix + '">' +
        '<div class="line-head"><h4 id="rq-' + line.prefix + '">' + esc(line.name) + "</h4>" +
        '<p class="muted">' + line.rows.length + " waiting. A new arrival would wait: <strong>" + esc(line.estimate) + "</strong></p></div>" +
        '<p class="typical">Typical consultation: ' + esc(typicalText(line.typical)) + ".</p>" +
        body +
        "</section>"
      );
    }).join("");
    $("#reception-queue").innerHTML = html;

    // Appointments expected today.
    var exp = state.expected;
    $("#expected").innerHTML = exp.length
      ? '<ul class="expected">' + exp.map(function (e) {
          var when = e.late
            ? "Late: joins like a walk-in"
            : e.minutes_to > 0 ? "Due in " + e.minutes_to + " min" : "On time: keeps the slot time in line";
          return (
            '<li><div class="exp-who"><p><span class="mono">' + e.time + "</span> " + esc(e.name) + "</p>" +
            '<p class="q-meta"><span>' + esc(e.line_name) + "</span><span>" + when + "</span></p></div>" +
            '<div class="q-actions">' +
            '<label class="sr-only" for="ap-' + e.id + '">Priority for ' + esc(e.name) + "</label>" +
            '<select id="ap-' + e.id + '">' + priorityOptions("routine") + "</select>" +
            '<button type="button" class="btn btn-small" data-act="arrive" data-booking="' + e.id +
            '" data-select="ap-' + e.id + '" data-key="arrive-' + e.id + '" aria-label="Check in ' + esc(e.name) + '">Check in</button>' +
            '<button type="button" class="btn btn-small btn-danger" data-act="cancel_booking" data-booking="' + e.id +
            '" data-key="cb-' + e.id + '" aria-label="Cancel booking for ' + esc(e.name) + '">Cancel</button></div></li>'
          );
        }).join("") + "</ul>"
      : '<p class="empty">No bookings waiting today.</p>';
    if (state.no_shows) {
      $("#expected").insertAdjacentHTML("beforeend", '<p class="muted">' + state.no_shows + " booking" + (state.no_shows === 1 ? "" : "s") + " marked as no-show.</p>");
    }

    // Booking form selects keep their value across redraws.
    var lineSel = $("#bk-line");
    if (!lineSel.options.length) {
      lineSel.innerHTML = state.lines.map(function (l) { return '<option value="' + l.prefix + '">' + esc(l.name) + "</option>"; }).join("");
    }
    var slotSel = $("#bk-slot");
    var prev = slotSel.value;
    var slots = state.slots[lineSel.value] || [];
    slotSel.innerHTML = slots.length
      ? slots.map(function (s) {
          return '<option value="' + s.id + '"' + (s.free ? "" : " disabled") + ">" + s.time + ", " +
            (s.free ? s.free + " of " + s.capacity + " free" : "full") + "</option>";
        }).join("")
      : '<option value="">No slots left today</option>';
    if (prev && $('#bk-slot option[value="' + prev + '"]')) slotSel.value = prev;

    // Message log.
    $("#outbox-count").textContent = state.outbox_total ? "(" + state.outbox_total + " so far)" : "";
    $("#outbox").innerHTML = state.outbox.length
      ? state.outbox.map(function (m) {
          return '<li><span class="mono">' + m.at + "</span> to <span class=\"mono\">" + esc(m.to) + "</span>: " + esc(m.message) + "</li>";
        }).join("")
      : '<li class="muted">No messages yet. Give a patient a phone number to see one.</li>';
  }

  function roomByName(name) {
    return state.rooms.filter(function (r) { return r.name === name; })[0] || state.rooms[0];
  }

  function renderClinician() {
    // Room picker (built once, then only updated).
    var picker = $("#room-choices");
    if (!picker.children.length) {
      picker.innerHTML = state.rooms.map(function (r) {
        return '<div class="room-choice"><input type="radio" name="room" id="room-' + r.name.replace(/\W/g, "") +
          '" value="' + esc(r.name) + '"><label for="room-' + r.name.replace(/\W/g, "") + '"><span class="rc-name">' +
          esc(r.name) + '</span><span class="rc-line">' + esc(r.line_name) + '</span><span class="rc-state" data-room-state="' + esc(r.name) + '"></span></label></div>';
      }).join("");
    }
    $$('input[name="room"]', picker).forEach(function (input) {
      input.checked = input.value === selectedRoom;
    });
    state.rooms.forEach(function (r) {
      var el = $('[data-room-state="' + r.name + '"]');
      if (el) el.textContent = !r.is_open ? "Closed" : r.current ? r.current.code : "Free";
    });

    var room = roomByName(selectedRoom);
    var line = state.lines.filter(function (l) { return l.prefix === room.line; })[0];
    var cur = room.current;
    var h = '<div class="panel-head"><h3 id="current-h">' + esc(room.name) + ", " + esc(room.line_name) + "</h3>" +
      '<button type="button" class="btn btn-small" data-act="toggle_room" data-room="' + esc(room.name) + '" data-key="toggle-room">' +
      (room.is_open ? "Close room" : "Open room") + "</button></div>";
    if (cur) {
      var calling = cur.status === "called";
      h += '<div class="now prio-' + cur.priority + '"><p class="now-label">' + (calling ? "Called, waiting for the patient" : "In consultation") + "</p>" +
        '<p class="now-code">' + esc(cur.code) + "</p>" +
        '<p class="now-name">' + esc(cur.name) + "</p>" +
        '<p class="q-meta"><span class="prio-text prio-' + cur.priority + '">' + PRIORITY_LABEL[cur.priority] + "</span>" + flags(cur) +
        "<span>Waited " + cur.waited + " min in total</span>" + (cur.recalls ? "<span>Recalled " + cur.recalls + " time" + (cur.recalls === 1 ? "" : "s") + "</span>" : "") + "</p></div>";
      h += '<div class="action-row">';
      if (calling) {
        h += btn("start", cur.pk, "Start consultation", "btn-primary", true) + btn("recall", cur.pk, "Recall") + btn("skip", cur.pk, "Skip (no-show)", "btn-danger");
      } else {
        h += btn("complete", cur.pk, "Complete", "btn-primary", true);
      }
      h += "</div>";
      var others = state.lines.filter(function (l) { return l.prefix !== room.line; });
      h += '<div class="transfer"><label for="transfer-to">Send to another service</label>' +
        '<select id="transfer-to">' + others.map(function (l) { return '<option value="' + l.prefix + '">' + esc(l.name) + "</option>"; }).join("") + "</select>" +
        '<button type="button" class="btn" data-act="transfer" data-ticket="' + cur.pk + '" data-select="transfer-to" data-select-as="line" data-key="transfer">Transfer</button></div>';
    } else if (!room.is_open) {
      h += '<p class="empty">This room is closed. Open it to call patients.</p>';
    } else {
      var nextRow = line.rows[0];
      h += '<p class="empty">No patient in the room.' +
        (nextRow ? " Next: <strong>" + esc(nextRow.code) + "</strong>" + (nextRow.bumped ? ", who waited long and is treated as urgent" : "") + "." : " Nobody is waiting.") + "</p>" +
        '<div class="action-row">' +
        '<button type="button" class="btn btn-primary btn-xl" data-act="call_next" data-room="' + esc(room.name) + '" data-key="call-next" data-primary>Call next patient</button></div>';
    }
    h += '<p class="muted stat">' + room.done_today + " completed in this room today. Typical " + esc(room.line_name) + " consultation: " + esc(typicalText(line.typical)) + ".</p>";
    $("#current").innerHTML = h;
    var cm = lastMessage.text && currentView !== "reception" ? lastMessage : null;
    if (cm) {
      $("#current").insertAdjacentHTML("beforeend", '<p class="form-status ' + (cm.ok ? "" : "is-error") + '" data-clin-msg>' + esc(cm.text) + "</p>");
    }

    $("#next-note").textContent = line.rows.length + " waiting for " + line.name;
    $("#next-list").innerHTML = line.rows.length
      ? '<ol class="queue">' + line.rows.slice(0, 6).map(function (r) { return queueRow(r, false); }).join("") + "</ol>" +
        (line.rows.length > 6 ? '<p class="muted">and ' + (line.rows.length - 6) + " more.</p>" : "")
      : '<p class="empty">Nobody is waiting.</p>';

    $("#skipped").innerHTML = line.skipped.length
      ? '<ul class="skipped">' + line.skipped.map(function (s) {
          return '<li><p><span class="q-code">' + esc(s.code) + "</span> " + esc(s.name) + '</p><p class="q-meta"><span>About ' + s.grace_min + " min left to rejoin</span></p>" +
            btn("rejoin", s.pk, "Rejoin", "btn-small") + "</li>";
        }).join("") + "</ul>"
      : '<p class="empty">Nobody has been skipped.</p>';

    $("#audit-count").textContent = "(" + state.audit_total + " entries)";
    $("#audit").innerHTML = state.audit.map(function (e) {
      return '<tr><td class="mono">' + e.at + '</td><td class="mono">' + esc(e.code) + "</td><td>" + esc(ACTION_LABEL[e.action] || e.action) + (e.detail ? ", " + esc(e.detail) : "") + "</td></tr>";
    }).join("");
  }

  function btn(act, pk, label, cls, primary) {
    return '<button type="button" class="btn ' + (cls || "") + '" data-act="' + act + '" data-ticket="' + pk + '" data-key="' + act + "-" + pk + '"' + (primary ? " data-primary" : "") + ">" + label + "</button>";
  }

  function renderBoard() {
    var b = state.board;
    var rooms = b.serving.map(function (s) {
      var cls = s.code ? (s.calling ? "is-calling" : "is-busy") : s.is_open ? "" : "is-closed";
      var code = s.code
        ? '<p class="room-code"><span class="sr-only">Ticket </span>' + esc(s.code) + "</p>"
        : '<p class="room-code room-code-idle" aria-hidden="true">&mdash;</p>';
      var text = s.code ? (s.calling ? "Please proceed to " + s.room : "In consultation") : s.is_open ? "Ready" : "Room closed";
      return '<li class="room-card ' + cls + '"><p class="room-name">' + esc(s.room) + "</p>" + code + '<p class="room-state">' + esc(text) + "</p></li>";
    }).join("");
    var lines = b.lines.map(function (l) {
      var next = l.next_up.length
        ? '<ul class="next-codes">' + l.next_up.map(function (c, i) { return '<li class="' + (i === 0 ? "first" : "") + '">' + esc(c) + "</li>"; }).join("") + "</ul>"
        : '<p class="line-none">No one waiting</p>';
      return '<li class="line-card"><div class="line-top"><p class="line-name">' + esc(l.name) + '</p><p class="line-count">' + l.waiting + " waiting</p></div>" +
        '<p class="line-next-label">Next up</p>' + next +
        '<p class="line-wait"><span class="line-wait-label">Wait for new arrivals</span><span class="line-wait-value">' + esc(l.estimate) + "</span></p></li>";
    }).join("");
    $("#board").innerHTML =
      '<div class="board-head"><p class="board-title">' + esc(state.clinic_name) + '</p><p class="board-sub">Please watch for your ticket number</p></div>' +
      '<div class="board-cols"><section aria-labelledby="b-serving"><h3 class="board-h" id="b-serving">Now serving</h3><ul class="rooms-grid">' + rooms + "</ul></section>" +
      '<section aria-labelledby="b-waiting"><h3 class="board-h" id="b-waiting">Waiting</h3><ul class="lines-grid">' + lines + "</ul></section></div>" +
      '<p class="board-foot">Only ticket numbers are shown on this screen. Names are never displayed. Updated ' + b.updated + ".</p>";
  }

  function renderChoices() {
    var svc = $("#service-choices");
    if (!svc.children.length) {
      svc.innerHTML = state.lines.map(function (l, i) {
        return '<div class="choice"><input type="radio" name="line" id="svc-' + l.prefix + '" value="' + l.prefix + '"' + (i === 0 ? " checked" : "") +
          '><label for="svc-' + l.prefix + '"><span class="choice-code">' + l.prefix + "</span>" + esc(l.name) + "</label></div>";
      }).join("");
      $("#priority-choices").innerHTML = state.priorities.map(function (p, i) {
        return '<div class="choice"><input type="radio" name="priority" id="pri-' + p[0] + '" value="' + p[0] + '"' + (i === 0 ? " checked" : "") +
          '><label for="pri-' + p[0] + '" class="pri-' + p[0] + '">' + esc(p[1]) + "</label></div>";
      }).join("");
    }
  }

  function renderMessages() {
    var ok = lastMessage.ok;
    var text = lastMessage.text;
    var show = function (id, on) {
      var el = document.getElementById(id);
      el.textContent = on ? text : "";
      el.classList.toggle("is-error", on && !ok);
    };
    show("reception-note", currentView !== "clinician" && !!text);
  }

  function render() {
    if (!state) return;
    $("#clock").textContent = state.clock;
    $$("[data-advance]").forEach(function (b) { b.disabled = state.clock_minutes_left <= 0; });
    renderChoices();
    renderReception();
    renderClinician();
    renderBoard();
    renderMessages();
  }

  // ---- views -------------------------------------------------------------------------------

  function wide() { return window.matchMedia("(min-width: 1200px)").matches; }

  function initialView() {
    var fromHash = location.hash.replace("#", "");
    if (fromHash === "all" && wide()) return "all";
    if (VIEWS.indexOf(fromHash) >= 0) return fromHash;
    var saved = load(VIEW_KEY);
    if (saved === "all" && wide()) return "all";
    if (VIEWS.indexOf(saved) >= 0) return saved;
    return wide() ? "all" : "reception";
  }

  function setView(view, focus) {
    if (view === "all" && !wide()) view = "reception";
    currentView = view;
    main.setAttribute("data-mode", view);
    VIEWS.forEach(function (v) {
      document.getElementById("view-" + v).hidden = !(view === "all" || view === v);
    });
    $$(".view-btn").forEach(function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-view") === view)); });
    document.title = TITLES[view] + " · ClinicQueue demo";
    store(VIEW_KEY, view);
    if (history.replaceState) history.replaceState(null, "", "#" + view);
    renderMessages();
    if (state) renderClinician();
    if (focus) main.focus({ preventScroll: false });
  }

  // ---- events ------------------------------------------------------------------------------

  document.addEventListener("click", function (event) {
    var viewBtn = event.target.closest("[data-view]");
    if (viewBtn) { setView(viewBtn.getAttribute("data-view"), true); return; }

    var adv = event.target.closest("[data-advance]");
    if (adv) { act("advance", { minutes: Number(adv.getAttribute("data-advance")) }); return; }

    if (event.target.closest("#walkins")) { act("walkins"); return; }
    if (event.target.closest("#reset")) {
      act("reset").then(function () {
        selectedRoom = "Room 1";
        render();
      });
      return;
    }
    if (event.target.closest("#fullscreen")) {
      var board = $("#view-board");
      if (board.requestFullscreen) board.requestFullscreen().catch(function () {});
      return;
    }

    var el = event.target.closest("[data-act]");
    if (!el) return;
    var data = {};
    ["ticket", "room", "booking"].forEach(function (k) {
      if (el.hasAttribute("data-" + k)) data[k] = el.getAttribute("data-" + k);
    });
    if (el.hasAttribute("data-select")) {
      var sel = document.getElementById(el.getAttribute("data-select"));
      data[el.getAttribute("data-select-as") || "priority"] = sel.value;
    }
    act(el.getAttribute("data-act"), data);
  });

  document.addEventListener("change", function (event) {
    if (event.target.name === "room" && event.target.closest("#room-choices")) {
      selectedRoom = event.target.value;
      lastMessage = { text: "", ok: true };
      renderClinician();
    }
    if (event.target.id === "bk-line" && state) renderReception();
  });

  function showErrors(prefix, errors, fields) {
    var first = null;
    fields.forEach(function (name) {
      var input = document.getElementById(prefix + "-" + name);
      var err = document.getElementById(prefix + "-" + name + "-error");
      var message = errors[name];
      err.hidden = !message;
      err.textContent = message || "";
      if (input) {
        if (message) { input.setAttribute("aria-invalid", "true"); first = first || input; } else input.removeAttribute("aria-invalid");
      }
    });
    if (first) first.focus();
  }

  $("#checkin").addEventListener("submit", function (event) {
    event.preventDefault();
    if (!ready) return;
    var form = event.target;
    var data = {
      line: (form.elements.line.value || ""),
      priority: form.elements.priority.value,
      name: form.elements.name.value,
      phone: form.elements.phone.value,
      is_return: form.elements.is_return.checked,
    };
    act("check_in", data).then(function (reply) {
      if (!reply) return;
      showErrors("ci", reply.errors, ["name", "phone"]);
      var lineErr = $("#line-error");
      lineErr.hidden = !reply.errors.line;
      lineErr.textContent = reply.errors.line || "";
      var status = $("#checkin-status");
      status.textContent = reply.message;
      status.classList.toggle("is-error", !reply.ok);
      if (reply.ok) {
        form.elements.name.value = "";
        form.elements.phone.value = "";
        form.elements.is_return.checked = false;
        form.elements.name.focus();
      }
    });
  });

  $("#booking").addEventListener("submit", function (event) {
    event.preventDefault();
    if (!ready) return;
    var form = event.target;
    act("book", {
      slot: form.elements.slot.value,
      name: form.elements.name.value,
      phone: form.elements.phone.value,
    }).then(function (reply) {
      if (!reply) return;
      showErrors("bk", reply.errors, ["slot", "name", "phone"]);
      var status = $("#booking-status");
      status.textContent = reply.message;
      status.classList.toggle("is-error", !reply.ok);
      if (reply.ok) { form.elements.name.value = ""; form.elements.phone.value = ""; }
    });
  });

  // Clear a field's error as soon as the person edits it.
  ["ci-name", "ci-phone", "bk-name", "bk-phone", "bk-slot"].forEach(function (id) {
    var input = document.getElementById(id);
    input.addEventListener("input", function () {
      var err = document.getElementById(id + "-error");
      err.hidden = true;
      input.removeAttribute("aria-invalid");
    });
  });

  window.matchMedia("(min-width: 1200px)").addEventListener("change", function () {
    if (!ready) return;
    if (!wide() && currentView === "all") setView("reception", false);
  });

  start();
})();
