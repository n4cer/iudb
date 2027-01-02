// Planning pages: drag goals into another order, and fields that fit the chosen item.
// Everything works without this script: arrows in the menu of a goal, and all fields visible.
(function () {
  "use strict";

  // --- Drag a goal at its grip (mouse, finger and pen) ---
  let drag = null;

  function start(event) {
    const grip = event.target.closest(".grip");
    const list = grip && grip.closest("[data-sort]");
    if (!list || event.button > 0) return;
    event.preventDefault();
    const item = grip.closest("li");
    drag = {list, item, grip, y: event.clientY, before: order(list)};
    grip.setPointerCapture(event.pointerId);
    item.classList.add("dragged");
    list.classList.add("sorting");
  }

  function move(event) {
    if (!drag) return;
    const {list, item} = drag;
    // swap places as soon as the pointer is past the middle of a neighbour
    const top = item.offsetTop;
    const above = item.previousElementSibling;
    const below = item.nextElementSibling;
    const middle = (li) => { const box = li.getBoundingClientRect(); return box.top + box.height / 2; };
    if (above && event.clientY < middle(above)) list.insertBefore(item, above);
    else if (below && event.clientY > middle(below)) list.insertBefore(below, item);
    drag.y += item.offsetTop - top;
    item.style.transform = `translateY(${event.clientY - drag.y}px)`;
    const edge = 90;
    if (event.clientY < edge) window.scrollBy(0, -12);
    else if (event.clientY > window.innerHeight - edge) window.scrollBy(0, 12);
  }

  function stop() {
    if (!drag) return;
    const {list, item, before} = drag;
    drag = null;
    item.classList.remove("dragged");
    list.classList.remove("sorting");
    item.style.transform = "";
    const now = order(list);
    if (now === before) return;
    window.htmx.ajax("POST", list.dataset.sort, {source: list, values: {ziele: now}});
  }

  const order = (list) => [...list.querySelectorAll(":scope > [data-goal]")].map((li) => li.dataset.goal).join(",");

  document.addEventListener("pointerdown", start);
  document.addEventListener("pointermove", move);
  document.addEventListener("pointerup", stop);
  document.addEventListener("pointercancel", stop);

  // --- Fields that fit the chosen item: a research has no amount, a building with levels has a level ---
  function fit(select) {
    const form = select.closest("form, .part-row");
    const scope = select.closest(".part-row") || form;
    const amount = scope.querySelector("[data-goal-amount]");
    const planet = scope.querySelector("[data-goal-planet]");
    const option = select.selectedOptions[0];
    const chosen = option && option.value ? option.dataset : {};
    const research = chosen.kind === "research";
    if (planet) planet.hidden = research;
    if (!amount) return;
    amount.hidden = research;
    const text = amount.querySelector("span");
    const levels = "levels" in chosen;
    text.textContent = levels ? "Bis zu welcher Stufe?" : amount.closest(".part-row") ? "Anzahl oder Stufe" : "Wie viele insgesamt?";
    if (chosen.have) {
      const have = document.createElement("em");
      have.textContent = levels ? ` du hast Stufe ${chosen.have}` : ` du hast ${chosen.have}`;
      text.append(have);
    }
  }

  // "Wie viele Mitglieder" only matters for "Einige"
  function fitMode(row) {
    const mode = row.querySelector("select[name$=mode]");
    const wanted = row.querySelector("[data-part-wanted]");
    if (mode && wanted) wanted.hidden = mode.value !== "some";
  }

  function refresh(root) {
    root.querySelectorAll("select[data-goal-item]").forEach(fit);
    root.querySelectorAll("[data-part]").forEach(fitMode);
  }

  // A page that takes a few seconds: say so, and do not ask twice. Undone when coming back with "zurück".
  document.addEventListener("click", (event) => {
    const link = event.target.closest("a[data-slow]");
    if (!link || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (link.getAttribute("aria-busy") === "true") event.preventDefault();
    else {
      link.contentBefore = [...link.childNodes];
      link.setAttribute("aria-busy", "true");
      link.textContent = link.dataset.slow;
    }
  });
  window.addEventListener("pageshow", () => document.querySelectorAll("a[data-slow][aria-busy]").forEach((link) => {
    link.removeAttribute("aria-busy");
    if (link.contentBefore) link.replaceChildren(...link.contentBefore);
  }));

  document.addEventListener("change", (event) => {
    if (event.target.matches("select[data-goal-item]")) fit(event.target);
    const row = event.target.closest("[data-part]");
    if (row) fitMode(row);
  });
  document.addEventListener("row-added", (event) => refresh(event.target));
  document.addEventListener("htmx:load", (event) => refresh(event.target));
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => refresh(document));
  else refresh(document);
})();
