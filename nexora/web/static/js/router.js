/* NEXORA — Dark 3D Glassmorphism + Electric Lime Router & Dashboard Presenter */
(function (global) {
  "use strict";

  var RING_CIRCUMFERENCE = 87.96;
  var ARC_CIRCUMFERENCE = 270.18;
  var jobBusy = false;
  var actionInFlight = false;
  var activePollTimer = null;
  var activePreviewId = null;

  var ROOM_TITLES = {
    "dashboard": "Dashboard",
    "library": "File Explorer",
    "photo-garden": "Photos & People",
    "potion-workshop": "File Organizer",
    "memory-room": "Activity & History",
    "secret-vault": "Settings & Privacy",
    "crystal-chamber": "Safety & Restrictions"
  };

  function normalizeRoom(roomId) {
    if (roomId === "treehouse" || !ROOM_TITLES[roomId]) return "dashboard";
    return roomId;
  }

  function el(id) {
    return document.getElementById(id);
  }

  function setRing(circleId, textId, pct, customText) {
    var bounded = Math.max(0, Math.min(100, Math.round(pct || 0)));
    var circle = el(circleId);
    if (circle) {
      circle.style.strokeDashoffset = String(RING_CIRCUMFERENCE * (1 - bounded / 100));
    }
    var txt = el(textId);
    if (txt) {
      txt.textContent = customText !== undefined ? customText : bounded + "%";
    }
  }

  function navigateTo(roomId) {
    var target = normalizeRoom(roomId);
    if (global.NexoraConfirm && global.NexoraConfirm.close) global.NexoraConfirm.close();
    document.body.dataset.room = target;

    var titleEl = el("topbar-page-title");
    if (titleEl) titleEl.textContent = ROOM_TITLES[target] || "Dashboard";

    document.querySelectorAll(".nx-nav-item[data-room-target]").forEach(function (btn) {
      btn.classList.toggle("is-active", btn.dataset.roomTarget === target);
    });

    document.querySelectorAll("[data-room-panel]").forEach(function (panel) {
      panel.hidden = panel.dataset.roomPanel !== target;
    });

    if (target === "dashboard" || target === "crystal-chamber" || target === "library" || target === "photo-garden" || target === "potion-workshop" || target === "memory-room" || target === "secret-vault") {
      refreshRoomData(target);
    }
  }

  function refreshAppState() {
    return global.NexoraApi.call("get_app_state").then(function (state) {
      if (el("app-version")) el("app-version").textContent = "v" + state.version;
      if (el("status-text") && state.job) {
        if (!state.source_dir && !state.job.running) {
          el("status-text").textContent = "No source workspace selected — showing saved runs/ cache only";
        } else {
          el("status-text").textContent = state.job.status_text || "Ready";
        }
      }
      if (el("safety-footer") && state.footer) el("safety-footer").textContent = state.footer;

      var srcPill = el("source-path-pill");
      if (srcPill) {
        srcPill.textContent = state.source_dir || "No source folder chosen";
        srcPill.title = state.source_dir || "No source folder chosen";
      }

      var dstPill = el("dest-path-pill");
      if (dstPill) {
        dstPill.textContent = state.dest_dir || "No destination folder chosen";
        dstPill.title = state.dest_dir || "No destination folder chosen";
      }

      var topWsText = el("topbar-workspace-text");
      var topWsDot = el("topbar-workspace-dot");
      if (topWsText && topWsDot) {
        topWsText.textContent = state.source_dir || "No source selected";
        topWsText.title = state.source_dir || "No source selected";
        topWsDot.classList.toggle("is-ready", Boolean(state.source_dir));
      }

      var topBadge = el("topbar-status-badge");
      if (topBadge && state.job) {
        jobBusy = Boolean(state.job.running);
        topBadge.textContent = jobBusy ? "Running" : (state.has_active_plan ? "Plan Ready" : "Ready");
        syncJobControls(jobBusy);
      }

      var faceEnabled = state.face_recognition_enabled !== false;
      var orgChk = el("org-face-toggle");
      if (orgChk) orgChk.checked = faceEnabled;
      var orgReason = el("org-face-reason");
      if (orgReason) {
        orgReason.textContent = faceEnabled ? "" : "Scan people disabled: face recognition is off.";
      }

      return state;
    }).catch(function (err) {
      if (el("status-text")) el("status-text").textContent = "Bridge error: " + err.message;
    });
  }

  function renderPeopleChips(container, previewPeople) {
    if (!container) return;
    container.innerHTML = "";
    if (!previewPeople || previewPeople.length === 0) {
      var empty = document.createElement("span");
      empty.className = "nx-muted";
      empty.textContent = "No visible people groups scanned yet.";
      container.appendChild(empty);
      return;
    }

    previewPeople.forEach(function (person) {
      var chip = document.createElement("button");
      chip.className = "nx-people-chip";
      chip.type = "button";
      chip.title = "Open Photos & People";
      chip.addEventListener("click", function () {
        navigateTo("photo-garden");
      });

      if (person.crop_url) {
        var img = document.createElement("img");
        img.src = person.crop_url;
        img.alt = person.display_name;
        chip.appendChild(img);
      } else {
        var dot = document.createElement("span");
        dot.className = "nx-people-chip-dot";
        dot.textContent = (person.display_name || "?").charAt(0).toUpperCase();
        chip.appendChild(dot);
      }

      var label = document.createElement("span");
      label.textContent = person.display_name + " (" + person.size + ")";
      chip.appendChild(label);
      container.appendChild(chip);
    });
  }

  function renderDistributionChart(metrics) {
    var container = el("dash-barchart");
    if (!container) return;
    container.innerHTML = "";

    var maxVal = 0;
    var peakItem = null;
    metrics.forEach(function (m) {
      if (m.value > maxVal) {
        maxVal = m.value;
        peakItem = m;
      }
    });

    metrics.forEach(function (m) {
      var col = document.createElement("div");
      col.className = "nx-bar-col";
      if (peakItem && m === peakItem && m.value > 0) {
        col.classList.add("is-peak");
      }

      var valSpan = document.createElement("span");
      valSpan.className = "nx-bar-val";
      valSpan.textContent = String(m.value);

      var track = document.createElement("div");
      track.className = "nx-bar-track";
      track.title = m.label + ": " + m.value;

      var fill = document.createElement("div");
      fill.className = "nx-bar-fill";
      var pct = maxVal > 0 ? Math.max(m.value > 0 ? 12 : 4, Math.round((m.value / maxVal) * 100)) : 4;
      fill.style.height = pct + "%";
      track.appendChild(fill);

      var lbl = document.createElement("span");
      lbl.className = "nx-bar-lbl";
      lbl.textContent = m.label;

      col.appendChild(valSpan);
      col.appendChild(track);
      col.appendChild(lbl);
      container.appendChild(col);
    });
  }

  function renderDashboard(data) {
    if (!data || !data.ok) return;
    var appSt = data.app_state || {};
    var pCounts = appSt.plan_counts || {};

    var indexedTotal = Number(data.indexed_total || 0);
    var indexedImages = Number(data.indexed_images || 0);
    var indexedVideos = Number(data.indexed_videos || 0);
    var visiblePeople = Number(data.visible_people || 0);
    var namedPeople = Number(data.named_people || 0);
    var unnamedPeople = Number(data.unnamed_people || 0);
    var needsReview = Number(data.needs_review_count || 0);
    var unreadableCount = Number(data.unreadable_count || 0);
    var planTotal = Number(pCounts.total || 0);
    var planReady = appSt.has_active_plan ? Number(pCounts.ready || 0) : 0;
    var hasSource = Boolean(appSt.source_dir);

    var noticeEl = el("dash-workspace-notice");
    if (noticeEl) {
      noticeEl.hidden = hasSource;
      if (!hasSource) {
        if (el("dash-notice-title")) el("dash-notice-title").textContent = "No source workspace selected";
        if (el("dash-notice-pill")) {
          el("dash-notice-pill").textContent = indexedTotal > 0 ? "Saved Cache Only" : "Awaiting Folder";
        }
      }
    }

    if (el("dash-kpi-indexed-label")) {
      el("dash-kpi-indexed-label").textContent = hasSource ? "Indexed Media (Cache)" : "Indexed Media (Saved Cache)";
    }
    if (el("dash-kpi-indexed")) el("dash-kpi-indexed").textContent = String(indexedTotal);
    if (el("dash-kpi-indexed-sub")) {
      el("dash-kpi-indexed-sub").textContent = indexedImages + " images · " + indexedVideos + " videos" + (!hasSource && indexedTotal > 0 ? " (saved)" : "");
    }
    var imageShare = indexedTotal > 0 ? (indexedImages / indexedTotal) * 100 : 0;
    setRing("dash-ring-indexed", "dash-ring-indexed-txt", imageShare);

    if (el("dash-kpi-people-label")) {
      el("dash-kpi-people-label").textContent = hasSource ? "People Discovered" : "People (Saved Cache)";
    }
    if (el("dash-kpi-people")) el("dash-kpi-people").textContent = String(visiblePeople);
    if (el("dash-kpi-people-sub")) {
      el("dash-kpi-people-sub").textContent = namedPeople + " confirmed · " + unnamedPeople + " unnamed" + (!hasSource && visiblePeople > 0 ? " (saved)" : "");
    }
    var namedShare = visiblePeople > 0 ? (namedPeople / visiblePeople) * 100 : 0;
    setRing("dash-ring-people", "dash-ring-people-txt", namedShare);

    if (el("dash-kpi-ready")) el("dash-kpi-ready").textContent = String(planReady);
    if (el("dash-kpi-ready-sub")) {
      el("dash-kpi-ready-sub").textContent = appSt.has_active_plan
        ? planReady + " ready · " + (pCounts.skipped || 0) + " skipped"
        : (appSt.source_dir && appSt.dest_dir ? "Ready to build preview" : "Select source & destination");
    }
    var planShare = appSt.has_active_plan && planTotal > 0 ? (planReady / planTotal) * 100 : 0;
    setRing("dash-ring-ready", "dash-ring-ready-txt", planShare);

    if (el("dash-kpi-undo")) el("dash-kpi-undo").textContent = appSt.can_undo ? "Available" : "None";
    if (el("dash-kpi-undo-sub")) {
      el("dash-kpi-undo-sub").textContent = appSt.can_undo
        ? "Latest: " + appSt.active_undo_run
        : "Zero un-reversed runs";
    }
    setRing("dash-ring-undo", "dash-ring-undo-txt", appSt.can_undo ? 100 : 0, appSt.can_undo ? "On" : "Off");

    // Hero Frosted Glass Gauge: displays active plan readiness when previewed, else named-people ratio from cache
    var heroPct = 0;
    var heroLabel = "0 of 0 groups named";
    var heroSub = "Saved cache · select workspace for live scan";
    if (appSt.has_active_plan && planTotal > 0) {
      heroPct = Math.round((planReady / planTotal) * 100);
      heroLabel = planReady + " of " + planTotal + " planned files ready";
      heroSub = "Active preview plan breakdown";
      if (el("dash-hero-badge")) el("dash-hero-badge").textContent = "Move Plan";
    } else {
      heroPct = visiblePeople > 0 ? Math.round((namedPeople / visiblePeople) * 100) : 0;
      heroLabel = visiblePeople > 0
        ? namedPeople + " of " + visiblePeople + " saved groups named"
        : "No face cache groups saved yet";
      if (hasSource) {
        heroSub = "Active workspace face-cache coverage";
        if (el("dash-hero-badge")) el("dash-hero-badge").textContent = indexedTotal > 0 ? "Active Cache" : "Workspace Ready";
      } else {
        heroSub = indexedTotal > 0 ? "From saved runs/ cache · no workspace selected" : "No workspace selected yet";
        if (el("dash-hero-badge")) el("dash-hero-badge").textContent = indexedTotal > 0 ? "Saved Cache" : "No Workspace";
      }
    }

    if (el("dash-chart-subtitle")) {
      el("dash-chart-subtitle").textContent = hasSource
        ? "Active workspace & preview counts"
        : (indexedTotal > 0 ? "Saved cache counts · no active source" : "No workspace selected yet");
    }

    var arc = el("dash-gauge-arc");
    if (arc) {
      arc.style.strokeDashoffset = String(ARC_CIRCUMFERENCE * (1 - Math.max(0, Math.min(100, heroPct)) / 100));
    }
    if (el("dash-gauge-pct")) el("dash-gauge-pct").textContent = heroPct + "%";
    if (el("dash-gauge-label")) el("dash-gauge-label").textContent = heroLabel;
    if (el("dash-gauge-subtitle")) el("dash-gauge-subtitle").textContent = heroSub;
    if (el("dash-cached-size")) el("dash-cached-size").textContent = data.indexed_size_formatted || "0.0 KB";
    if (el("dash-unreadable-count")) el("dash-unreadable-count").textContent = String(unreadableCount);

    // Stacked Metrics
    if (el("dash-mix-images")) el("dash-mix-images").textContent = String(indexedImages);
    if (el("dash-mix-videos")) el("dash-mix-videos").textContent = String(indexedVideos);
    if (el("dash-media-bar")) el("dash-media-bar").style.width = Math.round(imageShare) + "%";
    if (el("dash-needs-review")) el("dash-needs-review").textContent = String(needsReview);
    if (el("dash-unnamed-count")) el("dash-unnamed-count").textContent = String(unnamedPeople);

    // Lime Bar Chart using real backend counts
    renderDistributionChart([
      { label: "Images", value: indexedImages },
      { label: "Videos", value: indexedVideos },
      { label: "Groups", value: visiblePeople },
      { label: "Named", value: namedPeople },
      { label: "Review", value: needsReview },
      { label: "Ready", value: planReady }
    ]);

    var tbody = el("dash-activity-tbody");
    if (tbody) {
      tbody.innerHTML = "";
      var entries = data.recent_activity || [];
      if (entries.length === 0) {
        var emptyTr = document.createElement("tr");
        var emptyTd = document.createElement("td");
        emptyTd.colSpan = 3;
        emptyTd.className = "nx-muted";
        emptyTd.textContent = "No scan logs or organization runs recorded in runs/ yet.";
        emptyTr.appendChild(emptyTd);
        tbody.appendChild(emptyTr);
      } else {
        entries.forEach(function (entry) {
          var tr = document.createElement("tr");

          var idTd = document.createElement("td");
          idTd.className = "nx-mono";
          idTd.textContent = entry.id || entry.kind;

          var detTd = document.createElement("td");
          detTd.className = "nx-muted";
          detTd.textContent = entry.kind === "move_run"
            ? entry.moved_count + " file(s) moved (" + entry.timestamp + ")"
            : (entry.summary || "Scan recorded");

          var stTd = document.createElement("td");
          var badge = document.createElement("span");
          badge.className = "nx-pill-badge";
          if (entry.kind === "move_run") {
            badge.classList.add(entry.undone ? "is-warn" : "is-good");
            badge.textContent = entry.undone ? "Undone" : "Completed";
          } else {
            badge.classList.add("is-accent");
            badge.textContent = "Face Scan";
          }
          stTd.appendChild(badge);

          tr.appendChild(idTd);
          tr.appendChild(detTd);
          tr.appendChild(stTd);
          tbody.appendChild(tr);
        });
      }
    }

    renderPeopleChips(el("dash-people-chips"), data.people_preview || []);
  }

  function renderActivityRows(tbody, entries, emptyMsg) {
    if (!tbody) return;
    tbody.innerHTML = "";
    if (!entries || entries.length === 0) {
      var emptyTr = document.createElement("tr");
      var emptyTd = document.createElement("td");
      emptyTd.colSpan = 3;
      emptyTd.className = "nx-muted";
      emptyTd.textContent = emptyMsg;
      emptyTr.appendChild(emptyTd);
      tbody.appendChild(emptyTr);
      return;
    }
    entries.forEach(function (entry) {
      var tr = document.createElement("tr");
      var idTd = document.createElement("td");
      idTd.className = "nx-mono";
      idTd.textContent = entry.id || entry.kind;

      var detTd = document.createElement("td");
      detTd.className = "nx-muted";
      if (entry.kind === "move_run") {
        var parts = [entry.moved_count + " moved"];
        if (entry.restored_count) parts.push(entry.restored_count + " restored");
        if (entry.redone_count) parts.push(entry.redone_count + " redone");
        detTd.textContent = parts.join(", ") + " (" + entry.timestamp + ")";
      } else {
        detTd.textContent = entry.summary || "Scan recorded";
      }

      var stTd = document.createElement("td");
      var badge = document.createElement("span");
      badge.className = "nx-pill-badge";
      if (entry.kind === "move_run") {
        var rState = entry.state || (entry.undone ? "redo_available" : "completed");
        if (rState === "failed" || rState === "interrupted" || rState === "partial") {
          badge.classList.add("is-warn");
          badge.textContent = rState;
        } else if (entry.journal_incomplete_count > 0 && rState === "completed") {
          badge.classList.add("is-warn");
          badge.textContent = "Incomplete (" + entry.journal_incomplete_count + ")";
        } else if (rState === "redo_available" || rState === "undone") {
          badge.classList.add("is-warn");
          badge.textContent = "redo_available";
        } else if (rState === "redone") {
          badge.classList.add("is-good");
          badge.textContent = "redone";
        } else {
          badge.classList.add("is-good");
          badge.textContent = "completed";
        }
      } else {
        badge.classList.add("is-accent");
        badge.textContent = "Face Scan";
      }
      stTd.appendChild(badge);
      tr.appendChild(idTd);
      tr.appendChild(detTd);
      tr.appendChild(stTd);
      tbody.appendChild(tr);
    });
  }

  function renderPreviewPlan(data) {
    activePreviewId = (data && data.preview_id) || null;
    var counts = (data && data.counts) || {};
    var ready = Number(counts.ready || 0);
    var skipped = Number(counts.skipped || 0);
    var refused = Number(counts.refused || 0);
    var total = Number(counts.total || 0);

    if (el("org-kpi-ready")) el("org-kpi-ready").textContent = String(ready);
    if (el("org-kpi-skipped")) el("org-kpi-skipped").textContent = String(skipped);
    if (el("org-kpi-refused")) el("org-kpi-refused").textContent = String(refused);
    if (el("org-approve-btn")) el("org-approve-btn").disabled = jobBusy || ready <= 0;
    if (el("org-reject-btn")) el("org-reject-btn").disabled = jobBusy || total <= 0;
    if (el("org-preview-btn")) el("org-preview-btn").disabled = jobBusy;
    if (el("org-face-toggle")) el("org-face-toggle").disabled = jobBusy;
    if (el("org-status-text")) {
      el("org-status-text").textContent = total > 0
        ? ready + " ready, " + skipped + " skipped, " + refused + " refused."
        : "Preview planned moves before any file is touched.";
    }

    var tbody = el("org-preview-tbody");
    if (!tbody) return;
    tbody.innerHTML = "";
    var rows = (data && data.rows) || [];
    if (rows.length === 0) {
      var tr0 = document.createElement("tr");
      var td0 = document.createElement("td");
      td0.colSpan = 4;
      td0.className = "nx-muted";
      td0.textContent = "Click Preview Plan to inspect planned moves.";
      tr0.appendChild(td0);
      tbody.appendChild(tr0);
      return;
    }
    rows.slice(0, 200).forEach(function (r) {
      var tr = document.createElement("tr");
      var td1 = document.createElement("td");
      td1.className = "nx-mono";
      td1.textContent = r.source_name || "";
      var td2 = document.createElement("td");
      td2.className = "nx-muted nx-mono";
      td2.textContent = r.target_display || "-";
      var td3 = document.createElement("td");
      td3.textContent = r.matched_by || "";
      var td4 = document.createElement("td");
      var b = document.createElement("span");
      b.className = "nx-pill-badge " + (r.status === "ready" ? "is-good" : (r.status === "refused" ? "is-warn" : ""));
      b.textContent = r.reason ? r.status + ": " + r.reason : r.status;
      td4.appendChild(b);
      tr.appendChild(td1);
      tr.appendChild(td2);
      tr.appendChild(td3);
      tr.appendChild(td4);
      tbody.appendChild(tr);
    });
  }

  function renderJournalWarningsInto(container, inc) {
    if (!container) return;
    container.innerHTML = "";
    container.hidden = inc.length === 0;
    inc.forEach(function (item) {
      var row = document.createElement("div");
      row.style.marginBottom = "6px";
      var title = document.createElement("strong");
      title.textContent = "Recovery warning (" + (item.recovery_hint || item.state) + "): ";
      var msg = document.createElement("span");
      msg.className = "nx-muted";
      msg.textContent = item.manual_instruction || (item.original + " -> " + item.moved_to);
      row.appendChild(title);
      row.appendChild(msg);
      container.appendChild(row);
    });
  }

  function renderUndoStatus(data) {
    if (!data || !data.ok) return;
    var canUndo = Boolean(data.can_undo !== undefined ? data.can_undo : data.has_active_run);
    var canRedo = Boolean(data.can_redo !== undefined ? data.can_redo : data.has_redo_run);
    var undoCount = Number(data.movable_count || data.move_count || 0);
    var redoCount = Number(data.redo_movable_count || 0);

    if (el("undo-execute-btn")) el("undo-execute-btn").disabled = jobBusy || !canUndo;
    if (el("hist-undo-btn")) el("hist-undo-btn").disabled = jobBusy || !canUndo;
    if (el("redo-execute-btn")) el("redo-execute-btn").disabled = jobBusy || !canRedo;
    if (el("hist-redo-btn")) el("hist-redo-btn").disabled = jobBusy || !canRedo;

    var summaryParts = [];
    if (canUndo) {
      var uPrefix = data.state && data.state !== "completed" && data.state !== "redone"
        ? "Resumable Undo (" + data.state + "): "
        : "Undo ready: ";
      summaryParts.push(uPrefix + data.run_id + " (" + undoCount + " file(s))");
    }
    if (canRedo) {
      var rPrefix = data.state && data.state !== "redo_available" && data.state !== "undone"
        ? "Resumable Redo (" + data.state + "): "
        : "Redo ready: ";
      summaryParts.push(rPrefix + data.redo_run_id + " (" + redoCount + " file(s))");
    }
    var summaryMsg = summaryParts.length > 0
      ? summaryParts.join(" | ")
      : "No active move or undone run available.";

    if (el("undo-summary-text")) el("undo-summary-text").textContent = summaryMsg;
    if (el("hist-summary-text")) el("hist-summary-text").textContent = summaryMsg;

    var inc = (data.journal_status && data.journal_status.incomplete) || [];
    renderJournalWarningsInto(el("undo-journal-warnings"), inc);
    renderJournalWarningsInto(el("hist-journal-warnings"), inc);

    var wrap = el("undo-backups-list");
    if (!wrap) return;
    wrap.innerHTML = "";
    var backups = data.corrupt_backups || [];
    if (backups.length === 0) {
      var none = document.createElement("span");
      none.className = "nx-muted";
      none.textContent = "No corrupt cache backups recorded.";
      wrap.appendChild(none);
      return;
    }
    backups.forEach(function (name) {
      var chip = document.createElement("span");
      chip.className = "nx-pill-badge is-warn";
      chip.textContent = name;
      wrap.appendChild(chip);
    });
  }

  function syncJobControls(running) {
    if (running) {
      if (el("org-preview-btn")) el("org-preview-btn").disabled = true;
      if (el("org-approve-btn")) el("org-approve-btn").disabled = true;
      if (el("org-reject-btn")) el("org-reject-btn").disabled = true;
      if (el("org-face-toggle")) el("org-face-toggle").disabled = true;
      if (el("undo-execute-btn")) el("undo-execute-btn").disabled = true;
      if (el("redo-execute-btn")) el("redo-execute-btn").disabled = true;
      if (el("hist-undo-btn")) el("hist-undo-btn").disabled = true;
      if (el("hist-redo-btn")) el("hist-redo-btn").disabled = true;
    } else {
      if (el("org-preview-btn")) el("org-preview-btn").disabled = false;
      if (el("org-face-toggle")) el("org-face-toggle").disabled = false;
    }
  }

  function updateJobProgressUi(job) {
    var wrap = el("hist-progress-wrap");
    var bar = el("hist-progress-bar");
    var txt = el("hist-progress-text");
    var utxt = el("undo-progress-text");
    if (!job || !job.running) {
      if (wrap) wrap.hidden = true;
      if (bar) bar.style.width = "0%";
      if (utxt) utxt.hidden = true;
      return;
    }
    if (job.kind === "undo" || job.kind === "redo") {
      var pct = Number(job.percent || 0);
      var msg = job.status_text || (job.kind === "undo" ? "Reversing previous run..." : "Re-applying undone run...");
      if (wrap) wrap.hidden = false;
      if (bar) bar.style.width = pct + "%";
      if (txt) txt.textContent = msg;
      if (utxt) {
        utxt.hidden = false;
        utxt.textContent = msg;
      }
    }
  }

  function pollJobUntilDone(expectedKind, onDone) {
    if (activePollTimer) {
      clearInterval(activePollTimer);
      activePollTimer = null;
    }
    activePollTimer = setInterval(function () {
      global.NexoraApi.call("get_job_status").then(function (job) {
        updateJobProgressUi(job);
        if (!job || !job.running) {
          clearInterval(activePollTimer);
          activePollTimer = null;
          jobBusy = false;
          actionInFlight = false;
          syncJobControls(false);
          refreshAppState();
          refreshRoomData("dashboard");
          refreshRoomData("memory-room");
          refreshRoomData("secret-vault");
          if (job && job.error) notify(job.error, "error");
          else if (job && job.status_text) notify(job.status_text, "good");
          if (onDone) onDone(job);
        }
      }).catch(function (err) {
        clearInterval(activePollTimer);
        activePollTimer = null;
        jobBusy = false;
        actionInFlight = false;
        updateJobProgressUi(null);
        syncJobControls(false);
        refreshAppState();
        refreshRoomData("memory-room");
        refreshRoomData("secret-vault");
        notify((err && err.message) || "Lost connection while checking job status.", "error");
        if (onDone) onDone(null);
      });
    }, 450);
  }

  var roomLoaders = {
    dashboard: global.NexoraSkeleton ? global.NexoraSkeleton.createLoader({ delayMs: 90 }) : null,
    "potion-workshop": global.NexoraSkeleton ? global.NexoraSkeleton.createLoader({ delayMs: 90 }) : null,
    "memory-room": global.NexoraSkeleton ? global.NexoraSkeleton.createLoader({ delayMs: 90 }) : null,
    "secret-vault": global.NexoraSkeleton ? global.NexoraSkeleton.createLoader({ delayMs: 90 }) : null
  };

  function setRoomSubtleLoading(selectors, active) {
    selectors.forEach(function (sel) {
      var node = document.querySelector(sel);
      if (node) node.classList.toggle("is-loading-subtle", Boolean(active));
    });
  }

  function refreshRoomData(roomId) {
    var skel = global.NexoraSkeleton;
    var loader = roomLoaders[roomId] || null;
    if (roomId === "dashboard") {
      var dSeq = loader ? loader.start(function () {
        setRoomSubtleLoading(["#dashboard-panel .nx-kpi-grid", "#dashboard-panel .nx-hero-analytics"], true);
        if (skel) skel.tableRows(el("dash-activity-tbody"), 3, 4);
      }) : 0;
      return global.NexoraApi.call("get_main_hall_summary").then(function (data) {
        if (loader && !loader.finish(dSeq)) return data;
        setRoomSubtleLoading(["#dashboard-panel .nx-kpi-grid", "#dashboard-panel .nx-hero-analytics"], false);
        if (!data || !data.ok) {
          if (skel) skel.tableError(el("dash-activity-tbody"), 3, (data && data.error) || "Could not load dashboard summary.", function () { refreshRoomData("dashboard"); });
          return data;
        }
        renderDashboard(data);
        return data;
      }).catch(function (err) {
        if (loader && !loader.finish(dSeq)) return;
        setRoomSubtleLoading(["#dashboard-panel .nx-kpi-grid", "#dashboard-panel .nx-hero-analytics"], false);
        if (skel) skel.tableError(el("dash-activity-tbody"), 3, (err && err.message) || "Could not load dashboard summary.", function () { refreshRoomData("dashboard"); });
      });
    } else if (roomId === "library") {
      if (global.NexoraLibrary) return global.NexoraLibrary.refresh(true);
    } else if (roomId === "photo-garden") {
      if (global.NexoraGarden) return global.NexoraGarden.refresh(true);
    } else if (roomId === "potion-workshop") {
      var pSeq = loader ? loader.start(function () {
        if (skel) skel.tableRows(el("org-preview-rows"), 4, 4);
      }) : 0;
      return global.NexoraApi.call("get_preview_state").then(function (data) {
        if (loader && !loader.finish(pSeq)) return data;
        if (!data || !data.ok) {
          if (skel) skel.tableError(el("org-preview-rows"), 4, (data && data.error) || "Could not load preview state.", function () { refreshRoomData("potion-workshop"); });
          return data;
        }
        renderPreviewPlan(data);
        return data;
      }).catch(function (err) {
        if (loader && !loader.finish(pSeq)) return;
        if (skel) skel.tableError(el("org-preview-rows"), 4, (err && err.message) || "Could not load preview state.", function () { refreshRoomData("potion-workshop"); });
      });
    } else if (roomId === "memory-room") {
      var mSeq = loader ? loader.start(function () {
        setRoomSubtleLoading(["#hist-summary-text"], true);
        if (skel) skel.tableRows(el("hist-tbody"), 3, 5);
      }) : 0;
      return Promise.all([
        global.NexoraApi.call("list_activity_logs"),
        global.NexoraApi.call("get_undo_status")
      ]).then(function (results) {
        if (loader && !loader.finish(mSeq)) return results;
        setRoomSubtleLoading(["#hist-summary-text"], false);
        var logs = results[0];
        var undoSt = results[1];
        if (logs && logs.ok) {
          renderActivityRows(el("hist-tbody"), logs.entries || [], "No scan logs or organization runs recorded in runs/ yet.");
        } else if (skel) {
          skel.tableError(el("hist-tbody"), 3, (logs && logs.error) || "Could not load activity logs.", function () { refreshRoomData("memory-room"); });
        }
        if (undoSt && undoSt.ok) {
          renderUndoStatus(undoSt);
        }
      }).catch(function (err) {
        if (loader && !loader.finish(mSeq)) return;
        setRoomSubtleLoading(["#hist-summary-text"], false);
        if (skel) skel.tableError(el("hist-tbody"), 3, (err && err.message) || "Could not load activity history.", function () { refreshRoomData("memory-room"); });
      });
    } else if (roomId === "secret-vault") {
      var vSeq = loader ? loader.start(function () {
        setRoomSubtleLoading(["#undo-summary-text"], true);
        if (skel) skel.chips(el("undo-backups-list"), 3);
      }) : 0;
      return Promise.all([
        global.NexoraApi.call("get_undo_status"),
        global.NexoraApi.call("get_explorer_settings")
      ]).then(function (results) {
        var data = results[0];
        var exp = results[1];
        if (loader && !loader.finish(vSeq)) return data;
        setRoomSubtleLoading(["#undo-summary-text"], false);
        if (exp && exp.ok && el("setting-remember-folder")) {
          el("setting-remember-folder").checked = Boolean(exp.remember_last_folder);
        }
        if (!data || !data.ok) {
          if (skel) skel.errorBanner(el("undo-backups-list"), (data && data.error) || "Could not load settings status.", function () { refreshRoomData("secret-vault"); });
          return data;
        }
        renderUndoStatus(data);
        return data;
      }).catch(function (err) {
        if (loader && !loader.finish(vSeq)) return;
        setRoomSubtleLoading(["#undo-summary-text"], false);
        if (skel) skel.errorBanner(el("undo-backups-list"), (err && err.message) || "Could not load settings status.", function () { refreshRoomData("secret-vault"); });
      });
    } else if (roomId === "crystal-chamber") {
      return global.NexoraApi.call("get_crystal_chamber_status").then(function (data) {
        if (!data || !data.ok) return;
        if (el("crystal-summary")) el("crystal-summary").textContent = data.summary;
        var list = el("crystal-details");
        if (list) {
          list.innerHTML = "";
          (data.details || []).forEach(function (line) {
            var li = document.createElement("li");
            li.textContent = line;
            list.appendChild(li);
          });
        }
      });
    }
  }

  function bindControls() {
    document.querySelectorAll("[data-room-target]").forEach(function (item) {
      item.addEventListener("click", function () {
        navigateTo(item.dataset.roomTarget);
      });
    });

    var topSearch = el("topbar-search-input");
    if (topSearch) {
      topSearch.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter") {
          ev.preventDefault();
          if (global.NexoraLibrary && global.NexoraLibrary.searchFromTopbar) {
            global.NexoraLibrary.searchFromTopbar(topSearch.value || "");
          }
          navigateTo("library");
        }
      });
    }

    var pickSrc = el("btn-pick-source");
    if (pickSrc) {
      pickSrc.addEventListener("click", function () {
        global.NexoraApi.call("pick_folder", "source").then(function (res) {
          if (res && res.ok && !res.cancelled) {
            refreshAppState();
            refreshRoomData("dashboard");
            if (global.NexoraLibrary) global.NexoraLibrary.refresh(false);
            if (global.NexoraGarden) global.NexoraGarden.refresh(false);
          }
        });
      });
    }

    var pickDst = el("btn-pick-dest");
    if (pickDst) {
      pickDst.addEventListener("click", function () {
        global.NexoraApi.call("pick_folder", "dest").then(function (res) {
          if (res && res.ok && !res.cancelled) {
            refreshAppState();
            refreshRoomData("dashboard");
          }
        });
      });
    }

    if (el("org-face-toggle")) {
      el("org-face-toggle").addEventListener("change", function () {
        var enabled = Boolean(el("org-face-toggle").checked);
        global.NexoraApi.call("set_face_recognition", enabled).then(function (res) {
          if (!res || !res.ok) {
            el("org-face-toggle").checked = !enabled;
            notify((res && res.error) || "Could not update face recognition setting.", "error");
            return;
          }
          if (res.preview_cleared) {
            renderPreviewPlan({ counts: { ready: 0, skipped: 0, refused: 0, total: 0 }, rows: [] });
            if (el("org-status-text")) {
              el("org-status-text").textContent = "Preview is out of date. Preview again before approving.";
            }
            notify("Preview is out of date. Preview again before approving.", "good");
          }
          refreshAppState();
          if (global.NexoraGarden && global.NexoraGarden.refresh) {
            global.NexoraGarden.refresh(true);
          }
        });
      });
    }

    if (el("org-preview-btn")) {
      el("org-preview-btn").addEventListener("click", function () {
        if (actionInFlight || jobBusy) return;
        actionInFlight = true;
        if (el("org-status-text")) el("org-status-text").textContent = "Building move preview plan...";
        global.NexoraApi.call("start_preview").then(function (res) {
          actionInFlight = false;
          if (!res || !res.ok) {
            syncJobControls(jobBusy);
            notify((res && res.error) || "Unable to start preview.", "error");
            return;
          }
          jobBusy = true;
          syncJobControls(true);
          if (global.NexoraSkeleton) global.NexoraSkeleton.tableRows(el("org-preview-rows"), 4, 4);
          pollJobUntilDone("preview", function (job) {
            if (job && job.last_result) renderPreviewPlan(job.last_result);
            else refreshRoomData("potion-workshop");
          });
        }).catch(function (err) {
          actionInFlight = false;
          syncJobControls(jobBusy);
          notify(err && err.message ? err.message : "Preview error.", "error");
        });
      });
    }

    if (el("org-reject-btn")) {
      el("org-reject-btn").addEventListener("click", function () {
        if (actionInFlight || jobBusy) return;
        actionInFlight = true;
        el("org-reject-btn").disabled = true;
        global.NexoraApi.call("reject_preview").then(function (res) {
          actionInFlight = false;
          if (res && !res.ok) {
            refreshRoomData("potion-workshop");
            syncJobControls(jobBusy);
            notify(res.error || "Could not clear preview.", "error");
            return;
          }
          renderPreviewPlan({
            preview_id: null,
            counts: { ready: 0, skipped: 0, refused: 0, total: 0 },
            rows: []
          });
          refreshAppState();
          notify("Preview plan cleared.", "good");
        }).catch(function (err) {
          actionInFlight = false;
          refreshRoomData("potion-workshop");
          syncJobControls(jobBusy);
          notify(err && err.message ? err.message : "Could not clear preview.", "error");
        });
      });
    }

    if (el("org-approve-btn")) {
      el("org-approve-btn").addEventListener("click", function () {
        if (actionInFlight || jobBusy) return;
        var readyCount = (el("org-kpi-ready") && el("org-kpi-ready").textContent) || "0";
        var doMove = function () {
          if (actionInFlight || jobBusy) return;
          actionInFlight = true;
          global.NexoraApi.call("approve_move", true, activePreviewId).then(function (res) {
            actionInFlight = false;
            if (global.NexoraGarden) global.NexoraGarden.closeModal();
            if (!res || !res.ok) {
              syncJobControls(jobBusy);
              notify((res && res.error) || "Could not start move.", "error");
              return;
            }
            jobBusy = true;
            syncJobControls(true);
            if (el("org-status-text")) el("org-status-text").textContent = "Moving files with SHA-256 verification...";
            pollJobUntilDone("move", function () {
              refreshRoomData("potion-workshop");
            });
          }).catch(function (err) {
            actionInFlight = false;
            if (global.NexoraGarden) global.NexoraGarden.closeModal();
            syncJobControls(jobBusy);
            notify(err && err.message ? err.message : "Could not start move.", "error");
          });
        };
        if (global.NexoraGarden && global.NexoraGarden.confirm) {
          global.NexoraGarden.confirm({
            title: "Approve & Move Files",
            body: "Move " + readyCount + " planned file(s) with SHA-256 verification?",
            confirmLabel: "Approve & Move",
            onConfirm: doMove
          });
        }
      });
    }

    if (el("hist-refresh-btn")) {
      el("hist-refresh-btn").addEventListener("click", function () {
        refreshRoomData("memory-room");
      });
    }

    if (el("undo-refresh-btn")) {
      el("undo-refresh-btn").addEventListener("click", function () {
        refreshRoomData("secret-vault");
      });
    }

    if (el("setting-remember-folder")) {
      el("setting-remember-folder").addEventListener("change", function () {
        var box = el("setting-remember-folder");
        var desired = Boolean(box.checked);
        global.NexoraApi.call("set_remember_last_folder", desired).then(function (res) {
          if (!res || !res.ok) {
            box.checked = !desired;
            notify((res && res.error) || "Could not update folder preference.", "error");
            return;
          }
          notify(
            res.remember_last_folder
              ? "Remember Last Folder enabled."
              : "Remember Last Folder disabled; saved folder cleared.",
            "good"
          );
        }).catch(function (err) {
          box.checked = !desired;
          notify((err && err.message) || "Could not update folder preference.", "error");
        });
      });
    }

    function bindHistoryAction(btnId, kind, methodName, modalTitle, confirmLabel, summaryId, runningText) {
      if (!el(btnId)) return;
      el(btnId).addEventListener("click", function () {
        if (actionInFlight || jobBusy) return;
        var runAction = function () {
          if (actionInFlight || jobBusy) return;
          actionInFlight = true;
          syncJobControls(true);
          global.NexoraApi.call(methodName, true).then(function (res) {
            actionInFlight = false;
            if (global.NexoraGarden) global.NexoraGarden.closeModal();
            if (!res || !res.ok) {
              syncJobControls(jobBusy);
              refreshRoomData("memory-room");
              refreshRoomData("secret-vault");
              notify((res && res.error) || "Could not start " + kind + ".", "error");
              return;
            }
            jobBusy = true;
            syncJobControls(true);
            if (el("undo-summary-text")) el("undo-summary-text").textContent = runningText;
            if (el("hist-summary-text")) el("hist-summary-text").textContent = runningText;
            pollJobUntilDone(kind, function () {
              refreshRoomData("memory-room");
              refreshRoomData("secret-vault");
            });
          }).catch(function (err) {
            actionInFlight = false;
            if (global.NexoraGarden) global.NexoraGarden.closeModal();
            syncJobControls(jobBusy);
            refreshRoomData("memory-room");
            refreshRoomData("secret-vault");
            notify(err && err.message ? err.message : "Could not start " + kind + ".", "error");
          });
        };
        if (global.NexoraGarden && global.NexoraGarden.confirm) {
          global.NexoraGarden.confirm({
            title: modalTitle,
            body: (el(summaryId) && el(summaryId).textContent) || (confirmLabel + "?"),
            warning: "Atomic no-overwrite moves with SHA-256 verification.",
            confirmLabel: confirmLabel,
            onConfirm: runAction
          });
        }
      });
    }

    bindHistoryAction("undo-execute-btn", "undo", "execute_undo", "Undo Latest Run", "Undo Run", "undo-summary-text", "Reversing previous run...");
    bindHistoryAction("hist-undo-btn", "undo", "execute_undo", "Undo Latest Run", "Undo Run", "hist-summary-text", "Reversing previous run...");
    bindHistoryAction("redo-execute-btn", "redo", "execute_redo", "Redo Latest Undo", "Redo Run", "undo-summary-text", "Re-applying undone run...");
    bindHistoryAction("hist-redo-btn", "redo", "execute_redo", "Redo Latest Undo", "Redo Run", "hist-summary-text", "Re-applying undone run...");
  }

  function notify(message, kind) {
    var region = el("nx-toast-region");
    if (!region || !message) return;
    var toast = document.createElement("div");
    toast.className = "nx-toast";
    if (kind === "error") toast.classList.add("is-error");
    else if (kind === "celebrate" || kind === "good") toast.classList.add("is-good");
    toast.setAttribute("role", kind === "error" ? "alert" : "status");

    var txt = document.createElement("span");
    txt.textContent = String(message);
    var closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "nx-toast-close";
    closeBtn.setAttribute("aria-label", "Dismiss message");
    closeBtn.setAttribute("data-nx-tooltip", "Dismiss message");
    closeBtn.setAttribute("data-nx-tooltip-pos", "left");
    closeBtn.textContent = "×";
    closeBtn.addEventListener("click", function () {
      toast.remove();
    });

    toast.appendChild(txt);
    toast.appendChild(closeBtn);
    region.appendChild(toast);
    while (region.children.length > 4) {
      region.removeChild(region.firstChild);
    }
    setTimeout(function () {
      if (toast.parentNode) toast.remove();
    }, kind === "error" ? 6000 : 4000);
  }

  document.addEventListener("DOMContentLoaded", function () {
    bindControls();
    navigateTo("dashboard");
    refreshAppState().then(function () {
      refreshRoomData("dashboard");
      refreshRoomData("crystal-chamber");
    });
  });

  global.addEventListener("pagehide", function () {
    if (activePollTimer) {
      clearInterval(activePollTimer);
      activePollTimer = null;
    }
    Object.keys(roomLoaders).forEach(function (k) {
      if (roomLoaders[k] && roomLoaders[k].cancel) roomLoaders[k].cancel();
    });
  });

  global.NexoraRouter = { navigateTo: navigateTo, refreshAppState: refreshAppState, notify: notify };
})(window);
