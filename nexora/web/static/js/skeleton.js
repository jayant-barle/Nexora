/* Shared, non-flashing loading skeleton helpers for Nexora Web UI */
(function (global) {
  "use strict";

  function el(tag, className) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    return node;
  }

  /**
   * Delayed-show async loader to avoid flashing on fast local bridge calls,
   * with stale-request cancellation via sequence tokens.
   */
  function createLoader(opts) {
    var delayMs = (opts && typeof opts.delayMs === "number") ? opts.delayMs : 90;
    var defaultOnHide = opts && typeof opts.onHide === "function" ? opts.onHide : null;
    var timer = null;
    var activeSeq = 0;

    function clearTimer() {
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
    }

    return {
      start: function (onShow) {
        clearTimer();
        var seq = ++activeSeq;
        timer = setTimeout(function () {
          timer = null;
          if (seq === activeSeq && typeof onShow === "function") {
            onShow(seq);
          }
        }, delayMs);
        return seq;
      },
      isCurrent: function (seq) {
        return seq === activeSeq;
      },
      finish: function (seq, onHide) {
        if (seq !== undefined && seq !== activeSeq) return false;
        clearTimer();
        if (typeof onHide === "function") onHide();
        else if (defaultOnHide) defaultOnHide();
        return true;
      },
      cancel: function () {
        activeSeq++;
        clearTimer();
        if (defaultOnHide) defaultOnHide();
      }
    };
  }

  function renderTableRows(tbody, cols, count) {
    if (!tbody) return;
    tbody.innerHTML = "";
    var n = count || 4;
    var widths = ["is-lg", "is-md", "is-sm"];
    for (var r = 0; r < n; r++) {
      var tr = el("tr", "nx-skel-table-row");
      tr.setAttribute("aria-hidden", "true");
      for (var c = 0; c < cols; c++) {
        var td = el("td");
        var bar = el("div", "nx-skel nx-skel-text " + widths[(r + c) % widths.length]);
        td.appendChild(bar);
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
  }

  function renderFileRows(container, count) {
    if (!container) return;
    container.innerHTML = "";
    container.setAttribute("aria-busy", "true");
    var n = count || 6;
    for (var i = 0; i < n; i++) {
      var row = el("div", "nx-skel-row");
      row.setAttribute("aria-hidden", "true");
      row.appendChild(el("div", "nx-skel nx-skel-thumb"));
      var body = el("div", "nx-skel-row-body");
      body.appendChild(el("div", "nx-skel nx-skel-text is-lg"));
      body.appendChild(el("div", "nx-skel nx-skel-text is-sm"));
      row.appendChild(body);
      row.appendChild(el("div", "nx-skel nx-skel-pill"));
      container.appendChild(row);
    }
  }

  function renderDetailCard(container) {
    if (!container) return;
    container.innerHTML = "";
    container.setAttribute("aria-busy", "true");
    var wrap = el("div", "nx-skel-detail");
    wrap.setAttribute("aria-hidden", "true");
    wrap.appendChild(el("div", "nx-skel nx-skel-preview"));
    wrap.appendChild(el("div", "nx-skel nx-skel-text is-lg"));
    wrap.appendChild(el("div", "nx-skel nx-skel-text is-md"));
    wrap.appendChild(el("div", "nx-skel nx-skel-text is-md"));
    wrap.appendChild(el("div", "nx-skel nx-skel-text is-sm"));
    container.appendChild(wrap);
  }

  function renderPeopleCards(container, count) {
    if (!container) return;
    container.innerHTML = "";
    container.setAttribute("aria-busy", "true");
    var grid = el("div", "nx-people-grid");
    var n = count || 4;
    for (var i = 0; i < n; i++) {
      var card = el("div", "nx-card nx-skel-card");
      card.setAttribute("aria-hidden", "true");
      var head = el("div", "nx-skel-head");
      head.appendChild(el("div", "nx-skel nx-skel-text is-md"));
      head.appendChild(el("div", "nx-skel nx-skel-pill"));
      card.appendChild(head);
      var thumbs = el("div", "nx-skel-thumbs");
      for (var t = 0; t < 4; t++) {
        thumbs.appendChild(el("div", "nx-skel nx-skel-circle"));
      }
      card.appendChild(thumbs);
      grid.appendChild(card);
    }
    container.appendChild(grid);
  }

  function renderGalleryCards(container, count) {
    if (!container) return;
    container.innerHTML = "";
    container.setAttribute("aria-busy", "true");
    var grid = el("div", "nx-gallery-grid");
    var n = count || 8;
    for (var i = 0; i < n; i++) {
      var card = el("div", "nx-card nx-skel-gallery-card");
      card.setAttribute("aria-hidden", "true");
      card.appendChild(el("div", "nx-skel nx-skel-gallery-img"));
      var body = el("div", "nx-gallery-body");
      body.appendChild(el("div", "nx-skel nx-skel-text is-lg"));
      body.appendChild(el("div", "nx-skel nx-skel-text is-sm"));
      card.appendChild(body);
      grid.appendChild(card);
    }
    container.appendChild(grid);
  }

  function renderChipPlaceholders(container, count) {
    if (!container) return;
    container.innerHTML = "";
    var n = count || 3;
    for (var i = 0; i < n; i++) {
      var chip = el("span", "nx-skel nx-skel-pill");
      chip.setAttribute("aria-hidden", "true");
      container.appendChild(chip);
    }
  }

  function renderErrorBanner(container, message, onRetry) {
    if (!container) return;
    container.removeAttribute("aria-busy");
    container.innerHTML = "";
    var box = el("div", "nx-error-row");
    var msg = el("span");
    msg.textContent = message || "Unable to load data.";
    box.appendChild(msg);
    if (typeof onRetry === "function") {
      var btn = el("button", "nx-btn");
      btn.type = "button";
      btn.textContent = "Retry";
      btn.addEventListener("click", onRetry);
      box.appendChild(btn);
    }
    container.appendChild(box);
  }

  function renderTableError(tbody, cols, message, onRetry) {
    if (!tbody) return;
    tbody.innerHTML = "";
    var tr = el("tr");
    var td = el("td");
    td.colSpan = cols;
    renderErrorBanner(td, message, onRetry);
    tr.appendChild(td);
    tbody.appendChild(tr);
  }

  global.NexoraSkeleton = {
    createLoader: createLoader,
    tableRows: renderTableRows,
    fileRows: renderFileRows,
    detailCard: renderDetailCard,
    peopleCards: renderPeopleCards,
    galleryCards: renderGalleryCards,
    chips: renderChipPlaceholders,
    errorBanner: renderErrorBanner,
    tableError: renderTableError
  };
})(window);
