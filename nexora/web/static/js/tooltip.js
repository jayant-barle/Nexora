/* Lightweight, accessible tooltip system for icon-only buttons */
(function (global) {
  "use strict";

  var HOVER_DELAY_MS = 380;
  var VIEWPORT_PAD = 8;
  var GAP = 8;

  var tipEl = null;
  var activeTarget = null;
  var hoverTimer = null;
  var describedAdded = false;

  function ensureTipEl() {
    if (tipEl && document.body.contains(tipEl)) return tipEl;
    tipEl = document.createElement("div");
    tipEl.id = "nx-tooltip";
    tipEl.className = "nx-tooltip";
    tipEl.setAttribute("role", "tooltip");
    tipEl.hidden = true;
    document.body.appendChild(tipEl);
    return tipEl;
  }

  function clearHoverTimer() {
    if (hoverTimer !== null) {
      clearTimeout(hoverTimer);
      hoverTimer = null;
    }
  }

  function clearDescribedBy(target) {
    if (describedAdded && target) {
      target.removeAttribute("aria-describedby");
    }
    describedAdded = false;
  }

  function hide() {
    clearHoverTimer();
    if (activeTarget) {
      clearDescribedBy(activeTarget);
      activeTarget = null;
    }
    if (tipEl) {
      tipEl.hidden = true;
      tipEl.classList.remove("is-visible");
      delete tipEl.dataset.placement;
    }
  }

  function positionTooltip(target, el) {
    var rect = target.getBoundingClientRect();
    var tipRect = el.getBoundingClientRect();
    var vw = global.innerWidth || document.documentElement.clientWidth;
    var vh = global.innerHeight || document.documentElement.clientHeight;
    var pref = target.getAttribute("data-nx-tooltip-pos") || "top";

    function fits(pos) {
      if (pos === "top") return rect.top - tipRect.height - GAP >= VIEWPORT_PAD;
      if (pos === "bottom") return rect.bottom + tipRect.height + GAP <= vh - VIEWPORT_PAD;
      if (pos === "left") return rect.left - tipRect.width - GAP >= VIEWPORT_PAD;
      if (pos === "right") return rect.right + tipRect.width + GAP <= vw - VIEWPORT_PAD;
      return true;
    }

    var flips = { top: "bottom", bottom: "top", left: "right", right: "left" };
    var order = [pref, flips[pref] || "bottom", "bottom", "top", "left", "right"];
    var chosen = pref;
    for (var i = 0; i < order.length; i++) {
      if (fits(order[i])) {
        chosen = order[i];
        break;
      }
    }

    var left = 0;
    var top = 0;
    if (chosen === "top" || chosen === "bottom") {
      left = rect.left + (rect.width - tipRect.width) / 2;
      top = chosen === "top"
        ? rect.top - tipRect.height - GAP
        : rect.bottom + GAP;
    } else {
      top = rect.top + (rect.height - tipRect.height) / 2;
      left = chosen === "left"
        ? rect.left - tipRect.width - GAP
        : rect.right + GAP;
    }

    left = Math.max(VIEWPORT_PAD, Math.min(left, vw - tipRect.width - VIEWPORT_PAD));
    top = Math.max(VIEWPORT_PAD, Math.min(top, vh - tipRect.height - VIEWPORT_PAD));

    el.dataset.placement = chosen;
    el.style.left = Math.round(left) + "px";
    el.style.top = Math.round(top) + "px";
  }

  function showFor(target) {
    if (!target || target.disabled || target.getAttribute("aria-disabled") === "true") return;
    if (!document.contains(target)) return;
    var text = target.getAttribute("data-nx-tooltip");
    if (!text) return;

    if (activeTarget && activeTarget !== target) {
      clearDescribedBy(activeTarget);
    }
    activeTarget = target;

    var el = ensureTipEl();
    el.textContent = text;
    el.hidden = false;
    el.classList.remove("is-visible");
    positionTooltip(target, el);
    el.classList.add("is-visible");

    // Avoid duplicate screen-reader announcements when aria-label already matches
    var label = (target.getAttribute("aria-label") || "").trim().toLowerCase();
    if (label !== text.trim().toLowerCase() && !target.getAttribute("aria-describedby")) {
      target.setAttribute("aria-describedby", "nx-tooltip");
      describedAdded = true;
    } else {
      describedAdded = false;
    }
  }

  function findTooltipTarget(node) {
    return node && node.closest ? node.closest("[data-nx-tooltip]") : null;
  }

  document.addEventListener("mouseover", function (ev) {
    var target = findTooltipTarget(ev.target);
    if (!target) return;
    if (ev.relatedTarget && target.contains(ev.relatedTarget)) return;
    clearHoverTimer();
    hoverTimer = setTimeout(function () {
      hoverTimer = null;
      showFor(target);
    }, HOVER_DELAY_MS);
  });

  document.addEventListener("mouseout", function (ev) {
    var target = findTooltipTarget(ev.target);
    if (!target) return;
    if (ev.relatedTarget && target.contains(ev.relatedTarget)) return;
    if (activeTarget === target || hoverTimer !== null) {
      hide();
    }
  });

  document.addEventListener("focusin", function (ev) {
    var target = findTooltipTarget(ev.target);
    if (!target) return;
    clearHoverTimer();
    showFor(target);
  });

  document.addEventListener("focusout", function (ev) {
    var target = findTooltipTarget(ev.target);
    if (target && activeTarget === target) {
      hide();
    }
  });

  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape" && (activeTarget || hoverTimer !== null)) {
      hide();
    }
  });

  document.addEventListener("click", hide, true);
  global.addEventListener("scroll", hide, true);
  global.addEventListener("blur", hide);

  global.NexoraTooltip = {
    showFor: showFor,
    hide: hide
  };
})(window);
