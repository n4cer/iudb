// Small progressive enhancements for all pages. Every page works without this script.
(function () {
  "use strict";

  const narrow = window.matchMedia("(max-width: 768px)");
  const wide = window.matchMedia("(min-width: 1024px)");

  // The menu on small screens: the button in the bottom bar opens all areas with all pages. The CSS
  // hides them only when <html> has the class "js" (set inline in the base layout), so without
  // JavaScript they stay visible.
  function initNav() {
    const toggle = document.querySelector(".nav-toggle");
    const menu = document.getElementById("mainnav");
    if (!toggle || !menu) return;
    const setOpen = (open) => {
      document.body.classList.toggle("nav-open", open);
      toggle.setAttribute("aria-expanded", String(open));
      if (open) menu.scrollTop = 0;
    };
    toggle.addEventListener("click", () => setOpen(!document.body.classList.contains("nav-open")));
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") setOpen(false); });
    wide.addEventListener("change", () => setOpen(false));
    window.addEventListener("pageshow", (e) => { if (e.persisted) setOpen(false); });
  }

  // On a phone the tabs scroll sideways: start where the current page is visible.
  function initTabs() {
    const list = document.querySelector(".tabs ul");
    const current = list && list.querySelector("[aria-current]");
    if (current) list.scrollLeft = current.offsetLeft - (list.clientWidth - current.offsetWidth) / 2;
    const acting = document.querySelector(".acting-bar");
    if (acting) document.documentElement.style.setProperty("--acting", `${acting.offsetHeight}px`);
  }

  // Menus behind a button (<details class="account"> and "more") close like menus do: with a click
  // elsewhere, with Escape, and when another one opens.
  function initMenus() {
    const open = () => document.querySelectorAll("details.account[open], details.more[open]");
    document.addEventListener("click", (e) => { open().forEach((d) => { if (!d.contains(e.target)) d.open = false; }); });
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      open().forEach((d) => { d.open = false; d.querySelector("summary").focus(); });
    });
  }

  // Quick search (Strg+K or "/"): the links to the search page open a dialog instead, htmx loads
  // the hits while typing, and the arrow keys choose one.
  function initSearch() {
    const dialog = document.getElementById("search-dialog");
    if (!dialog || !dialog.showModal || !window.htmx) return;
    const input = dialog.querySelector("input[type=search]");
    const hits = () => [...dialog.querySelectorAll(".hits a")];
    const mark = (link) => {
      hits().forEach((a) => a.classList.toggle("active", a === link));
      if (link) link.scrollIntoView({block: "nearest"});
    };
    const show = () => {
      if (dialog.open) return;
      document.body.classList.remove("nav-open");
      dialog.showModal();
      input.select();
      window.htmx.trigger(input, "opened");
    };
    document.querySelectorAll("[data-search-open]").forEach((link) => {
      link.addEventListener("click", (e) => { if (e.ctrlKey || e.metaKey || e.shiftKey) return; e.preventDefault(); show(); });
    });
    dialog.querySelector("[data-search-close]").addEventListener("click", () => dialog.close());
    dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });
    dialog.addEventListener("htmx:afterSwap", () => mark(hits()[0]));
    dialog.addEventListener("keydown", (e) => {
      const links = hits();
      const index = links.findIndex((a) => a.classList.contains("active"));
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (links.length) mark(links[(index + (e.key === "ArrowDown" ? 1 : -1) + links.length) % links.length]);
      } else if (e.key === "Enter" && index >= 0 && e.target === input) {
        e.preventDefault();
        links[index].click();
      }
    });
    document.addEventListener("keydown", (e) => {
      const typing = e.target.closest && e.target.closest("input, textarea, select, [contenteditable]");
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); show(); }
      else if (e.key === "/" && !typing && !e.ctrlKey && !e.altKey) { e.preventDefault(); show(); }
    });
  }

  // What a mark in a picture stands for: <a data-tip="Titel" data-tip-more="Zeile darunter">.
  function initTips() {
    let tip = null;
    const hide = () => { if (tip) tip.hidden = true; };
    const show = (mark, x, y) => {
      if (!tip) { tip = document.createElement("div"); tip.id = "tip"; document.body.append(tip); }
      const title = document.createElement("strong");
      title.textContent = mark.dataset.tip;
      tip.replaceChildren(title, mark.dataset.tipMore || "");
      tip.hidden = false;
      const left = Math.min(Math.max(x - tip.offsetWidth / 2, 8), window.innerWidth - tip.offsetWidth - 8);
      const above = y - tip.offsetHeight - 14;
      tip.style.left = `${left}px`;
      tip.style.top = `${above > 8 ? above : y + 22}px`;
    };
    document.addEventListener("pointermove", (e) => {
      const mark = e.target.closest && e.target.closest("[data-tip]");
      if (mark) show(mark, e.clientX, e.clientY); else hide();
    });
    document.addEventListener("focusin", (e) => {
      const mark = e.target.closest("[data-tip]");
      if (!mark || !mark.matches(":focus-visible")) return;
      const box = mark.getBoundingClientRect();
      show(mark, box.left + box.width / 2, box.top);
    });
    document.addEventListener("focusout", hide);
    document.addEventListener("scroll", hide, {passive: true, capture: true});
  }

  // A long <select data-search> gets a text field that filters its options. The select stays the
  // form field, so nothing changes for the server.
  function initSearchSelects(root) {
    const plain = (text) => text.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/ß/g, "ss");
    root.querySelectorAll("select[data-search]:not([data-ready])").forEach((select, number) => {
      select.dataset.ready = "1";
      const box = document.createElement("span");
      box.className = "picker";
      const input = document.createElement("input");
      const list = document.createElement("ul");
      list.id = `picker-${Date.now()}-${number}`;
      list.setAttribute("role", "listbox");
      list.hidden = true;
      Object.assign(input, {type: "text", autocomplete: "off", placeholder: select.dataset.search, spellcheck: false});
      const label = select.getAttribute("aria-label") || (select.labels && select.labels[0] && select.labels[0].firstChild.textContent.trim());
      const aria = {role: "combobox", "aria-expanded": "false", "aria-controls": list.id, "aria-autocomplete": "list", "aria-label": label || select.dataset.search};
      Object.entries(aria).forEach(([name, value]) => input.setAttribute(name, value));
      select.before(box);
      box.append(input, list, select);
      select.classList.add("picker-value");
      select.tabIndex = -1;
      const chosen = () => select.options[select.selectedIndex];
      const show = () => { input.value = select.value ? chosen().dataset.name || chosen().text : ""; };
      const close = () => { list.hidden = true; input.setAttribute("aria-expanded", "false"); };
      const choose = (value) => { select.value = value; close(); show(); select.dispatchEvent(new Event("change", {bubbles: true})); };
      const mark = (item) => {
        list.querySelectorAll("[aria-selected=true]").forEach((li) => li.setAttribute("aria-selected", "false"));
        if (!item) return;
        item.setAttribute("aria-selected", "true");
        item.scrollIntoView({block: "nearest"});
      };
      const open = (text) => {
        const words = plain(text).split(/\s+/).filter(Boolean);
        list.replaceChildren();
        let group = null;
        [...select.options].forEach((option) => {
          if (!option.value) return;
          const heading = option.parentElement.label || "";
          const haystack = plain(`${option.text} ${heading}`);
          if (!words.every((word) => haystack.includes(word))) return;
          if (heading !== group) {
            group = heading;
            const li = document.createElement("li");
            li.className = "heading";
            li.textContent = heading;
            list.append(li);
          }
          const li = document.createElement("li");
          li.setAttribute("role", "option");
          li.dataset.value = option.value;
          li.textContent = option.text;
          list.append(li);
        });
        if (!list.children.length) {
          const li = document.createElement("li");
          li.className = "heading";
          li.textContent = "Nichts gefunden.";
          list.append(li);
        }
        list.hidden = false;
        input.setAttribute("aria-expanded", "true");
        mark(list.querySelector(`[data-value="${CSS.escape(select.value)}"]`) || (words.length ? list.querySelector("[role=option]") : null));
      };
      input.addEventListener("focus", () => { input.select(); open(""); });
      input.addEventListener("click", () => { if (list.hidden) open(""); });
      input.addEventListener("input", () => open(input.value));
      input.addEventListener("blur", () => { close(); show(); });
      input.addEventListener("keydown", (e) => {
        const items = [...list.querySelectorAll("[role=option]")];
        const index = items.findIndex((li) => li.getAttribute("aria-selected") === "true");
        if (e.key === "ArrowDown" || e.key === "ArrowUp") {
          e.preventDefault();
          if (list.hidden) open("");
          else if (items.length) mark(items[(index + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length]);
        } else if (e.key === "Enter" && !list.hidden) {
          e.preventDefault();
          if (index >= 0) choose(items[index].dataset.value);
        } else if (e.key === "Escape" && !list.hidden) {
          e.stopPropagation();
          close();
          show();
        }
      });
      // before the field loses the focus
      list.addEventListener("pointerdown", (e) => { if (!e.target.closest("[role=option]")) e.preventDefault(); });
      list.addEventListener("mousedown", (e) => e.preventDefault());
      list.addEventListener("click", (e) => {
        const item = e.target.closest("[role=option]");
        if (item) choose(item.dataset.value);
      });
      show();
    });
  }

  // Filter panels (<details class="filter-panel">) are always open on wide screens. On small
  // screens they stay as the server rendered them: open only when a filter is active.
  function initFilterPanels() {
    const panels = document.querySelectorAll("details.filter-panel");
    const apply = () => { if (!narrow.matches) panels.forEach((d) => { d.open = true; }); };
    apply();
    narrow.addEventListener("change", apply);
  }

  // "Aus Zwischenablage einfügen": reads the clipboard into a textarea. Long-pressing a large
  // textarea on a phone is fiddly. Needs HTTPS (or localhost) and the browser's permission.
  function initClipboardButtons() {
    document.querySelectorAll("[data-paste-into]").forEach((button) => {
      const target = document.getElementById(button.dataset.pasteInto);
      if (!target || !navigator.clipboard || !navigator.clipboard.readText) return;
      button.hidden = false;
      button.addEventListener("click", async () => {
        try {
          const text = await navigator.clipboard.readText();
          if (!text) { alert("Die Zwischenablage ist leer."); return; }
          target.value = text;
          target.dispatchEvent(new Event("input", {bubbles: true}));
        } catch (err) {
          alert("Kein Zugriff auf die Zwischenablage. Bitte lange in das Textfeld tippen und „Einfügen“ wählen.");
        }
      });
    });
  }

  // "+ weiteres Schiff": copies a <template> row into a container, numbering it with the next
  // free index ("__N__"). Without JavaScript the form shows a few blank rows instead.
  function initAddRowButtons() {
    document.querySelectorAll("[data-add-row]").forEach((button) => {
      const container = document.getElementById(button.dataset.addRow);
      const template = document.getElementById(button.dataset.template);
      if (!container || !template) return;
      button.hidden = false;
      button.addEventListener("click", () => {
        const index = Number(container.dataset.next || container.children.length);
        container.dataset.next = String(index + 1);
        container.insertAdjacentHTML("beforeend", template.innerHTML.replaceAll("__N__", String(index)).replaceAll("__prefix__", String(index)));
        // a Django formset counts its rows
        const total = document.getElementById(button.dataset.total);
        if (total) total.value = String(index + 1);
        initSearchSelects(container);
        container.dispatchEvent(new Event("row-added", {bubbles: true}));
        const field = container.lastElementChild && container.lastElementChild.querySelector(".picker input, select");
        if (field) field.focus();
      });
    });
  }

  // Collapsible row groups (e.g. a member's planets in the economy overview): the button toggles
  // the class "collapsed" on the element it names. Groups start collapsed; without JavaScript the
  // button stays hidden and all rows are shown.
  function initGroupToggles() {
    document.querySelectorAll("[data-toggle-group]").forEach((button) => {
      const group = document.getElementById(button.dataset.toggleGroup);
      if (!group) return;
      const setOpen = (open) => {
        group.classList.toggle("collapsed", !open);
        button.setAttribute("aria-expanded", String(open));
      };
      button.hidden = false;
      setOpen(false);
      button.addEventListener("click", () => setOpen(group.classList.contains("collapsed")));
    });
  }

  // The bookmarklet button on the paste page is meant to be dragged into the bookmarks, not
  // clicked here: on an iudb page it would send nothing. Explain that instead.
  function initBookmarkletButtons() {
    document.querySelectorAll("[data-bookmarklet]").forEach((link) => {
      link.addEventListener("click", (event) => {
        event.preventDefault();
        if (link.nextElementSibling && link.nextElementSibling.matches(".bookmarklet-hint")) return;
        const hint = document.createElement("small");
        hint.className = "bookmarklet-hint muted";
        hint.textContent = " Nicht hier klicken: in die Lesezeichen ziehen und im Spiel-Tab benutzen.";
        link.after(hint);
      });
    });
  }

  // "Schiffe im Ranking": the value fields of a row only take input while its mode is "eigene
  // Werte". Without JavaScript they stay editable and the server ignores them in other modes.
  function initShipValueRows() {
    document.querySelectorAll("[data-ship-mode]").forEach((select) => {
      const row = select.closest("tr");
      if (!row) return;
      const apply = () => {
        row.querySelectorAll("[data-ship-cost]").forEach((input) => { input.disabled = select.value !== "custom"; });
      };
      apply();
      select.addEventListener("change", apply);
    });
  }

  // Tick lists in a filter form ("Muss", "Ohne"): the summary shows how many are ticked. The
  // server renders the number; this keeps it right while htmx only replaces the table.
  function initTickCounts() {
    document.querySelectorAll("details[data-ticks]").forEach((details) => {
      const summary = details.querySelector("summary");
      details.addEventListener("change", () => {
        const count = details.querySelectorAll("input:checked").length;
        summary.textContent = details.dataset.ticks + (count ? ` (${count})` : "");
      });
    });
  }

  // The map of all galaxies: a tap on a system shows the short info in a dialog. Opening in a new
  // tab, a failed request and an expired login lead to the page of the system, like the plain link.
  function initSystemPeek() {
    const dialog = document.getElementById("system-peek");
    if (!dialog || !dialog.showModal) return;
    let latest = 0;
    const show = async (link) => {
      const mine = ++latest;
      const direction = link.dataset.peek;
      link.classList.add("loading");
      try {
        const answer = await fetch(`${link.href}?kurz=1`, { headers: { "HX-Request": "true" }, credentials: "same-origin" });
        const body = await answer.text();
        if (mine !== latest) return;
        if (answer.status !== 200 || answer.redirected || !body.includes("peek-title")) throw new Error("no short info");
        dialog.innerHTML = body;
        if (!dialog.open) dialog.showModal();
        const focus = (direction && dialog.querySelector(`[data-peek="${direction}"]`)) || dialog.querySelector("[data-peek-close]");
        focus.focus({ preventScroll: true });
      } catch {
        if (mine === latest) window.location.href = link.href;
      } finally {
        link.classList.remove("loading");
      }
    };
    document.addEventListener("click", (e) => {
      const link = e.target.closest("a.sys, a[data-system], #system-peek a[data-peek]");
      if (!link || e.button || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
      e.preventDefault();
      show(link);
    });
    dialog.addEventListener("click", (e) => {
      if (e.target === dialog || e.target.closest("[data-peek-close]")) dialog.close();
    });
    dialog.addEventListener("close", () => { latest += 1; }); // an answer on its way does not open it again
    dialog.addEventListener("keydown", (e) => {
      const direction = { ArrowLeft: "prev", ArrowRight: "next" }[e.key];
      const link = direction && dialog.querySelector(`[data-peek="${direction}"]`);
      if (link) { e.preventDefault(); show(link); }
    });
  }

  function init() {
    initNav();
    initTabs();
    initMenus();
    initSearch();
    initTips();
    initSearchSelects(document);
    document.addEventListener("htmx:load", (e) => initSearchSelects(e.target));
    initBookmarkletButtons();
    initFilterPanels();
    initClipboardButtons();
    initAddRowButtons();
    initGroupToggles();
    initShipValueRows();
    initTickCounts();
    initSystemPeek();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
