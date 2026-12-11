/*
 * Tech tree map: a small SVG renderer without dependencies.
 *
 * Layout: one horizontal band per EVO level (research) and per kind (buildings, ships, ...).
 * Inside a band, columns follow the longest requirement chain within that band; rows are
 * ordered with a few barycenter sweeps to reduce edge crossings. Long columns wrap.
 * Interaction: drag to pan, wheel or buttons to zoom, hover shows direct neighbours,
 * click highlights the whole path (requirements up, unlocks down), double click opens.
 *
 * User-facing strings are German like the rest of the UI.
 */
(function () {
  "use strict";

  const NS = "http://www.w3.org/2000/svg";
  const M = {nodeW: 224, nodeH: 30, rowGap: 10, colW: 296, maxRows: 8, bandHead: 46, bandGap: 34, pad: 36};
  const PALETTE = [
    "#5ab0ff", "#ffb454", "#c792ea", "#65e6a5", "#ff6b7a", "#5ee7ff",
    "#ffd166", "#f78c6c", "#9aa5ff", "#7fdbca", "#e6a3ff", "#c3e88d",
  ];
  const KIND_BANDS = {
    building: ["🏗️ Gebäude", 10],
    ship: ["🚀 Schiffe", 1000],
    defense: ["🛡️ Verteidigung", 1100],
    other: ["◆ Sonstiges", 1200],
  };
  const KIND_LABELS = {research: "Forschung", building: "Gebäude", ship: "Schiff", defense: "Verteidigung", other: "Sonstiges"};

  const svgEl = (name, attrs = {}) => {
    const el = document.createElementNS(NS, name);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
    return el;
  };
  const fmt = (n) => (n == null ? "" : Number(n).toLocaleString("de-DE"));

  function bandOf(node) {
    if (node.kind === "research") {
      if (node.evo != null) return {key: "evo" + node.evo, label: "🔬 EVO " + node.evo, order: 100 + Number(node.evo)};
      return {key: "evo-unknown", label: "🔬 Forschung ohne EVO", order: 900};
    }
    const [label, order] = KIND_BANDS[node.kind] || KIND_BANDS.other;
    return {key: node.kind, label, order};
  }

  /** Assign x/y to nodes and return the bands and the total size. */
  function layout(nodes, preds, succs) {
    const bands = new Map();
    for (const node of nodes) {
      const band = bandOf(node);
      node.band = band.key;
      if (!bands.has(band.key)) bands.set(band.key, {...band, nodes: []});
      bands.get(band.key).nodes.push(node);
    }
    const ordered = [...bands.values()].sort((a, b) => a.order - b.order);
    let y = M.pad;
    let width = 0;

    for (const band of ordered) {
      const inBand = new Set(band.nodes.map((n) => n.id));
      const depth = new Map();
      const visiting = new Set();
      const depthOf = (id) => {
        if (depth.has(id)) return depth.get(id);
        if (visiting.has(id)) return 0; // cycle: data error, do not loop forever
        visiting.add(id);
        let best = 0;
        for (const p of preds.get(id)) if (inBand.has(p)) best = Math.max(best, depthOf(p) + 1);
        visiting.delete(id);
        depth.set(id, best);
        return best;
      };
      band.nodes.forEach((n) => depthOf(n.id));
      const maxDepth = Math.max(0, ...depth.values());
      const layers = Array.from({length: maxDepth + 1}, () => []);
      band.nodes.forEach((n) => layers[depth.get(n.id)].push(n));
      const byName = (a, b) =>
        (a.category || "").localeCompare(b.category || "", "de") || a.label.localeCompare(b.label, "de");
      layers.forEach((layer) => layer.sort(byName));

      // barycenter sweeps: order each column by the mean position of its neighbours in the band
      const pos = new Map();
      const reindex = (layer) => layer.forEach((n, i) => pos.set(n.id, i));
      layers.forEach(reindex);
      const bary = (node, links) => {
        const ids = links.get(node.id).filter((id) => inBand.has(id) && pos.has(id));
        return ids.length ? ids.reduce((sum, id) => sum + pos.get(id), 0) / ids.length : pos.get(node.id);
      };
      for (let sweep = 0; sweep < 6; sweep++) {
        for (let d = 1; d <= maxDepth; d++) {
          const keys = new Map(layers[d].map((n) => [n.id, bary(n, preds)]));
          layers[d].sort((a, b) => keys.get(a.id) - keys.get(b.id) || byName(a, b));
          reindex(layers[d]);
        }
        for (let d = maxDepth - 1; d >= 0; d--) {
          const keys = new Map(layers[d].map((n) => [n.id, bary(n, succs)]));
          layers[d].sort((a, b) => keys.get(a.id) - keys.get(b.id) || byName(a, b));
          reindex(layers[d]);
        }
      }

      const rows = Math.min(M.maxRows, Math.max(1, ...layers.map((l) => l.length)));
      const innerH = rows * (M.nodeH + M.rowGap) - M.rowGap;
      let x = M.pad + 18;
      layers.forEach((layer, d) => {
        const cols = Math.max(1, Math.ceil(layer.length / M.maxRows));
        const perCol = Math.ceil(layer.length / cols);
        layer.forEach((node, i) => {
          const col = Math.floor(i / perCol);
          const row = i % perCol;
          const used = Math.min(perCol, layer.length - col * perCol);
          const offset = (innerH - (used * (M.nodeH + M.rowGap) - M.rowGap)) / 2;
          node.x = x + col * M.colW;
          node.y = y + M.bandHead + offset + row * (M.nodeH + M.rowGap);
          node.depth = d;
        });
        x += cols * M.colW;
      });
      band.x = M.pad;
      band.y = y;
      band.w = x - (M.colW - M.nodeW) + 18 - M.pad;
      band.h = M.bandHead + innerH + 18;
      band.columns = maxDepth + 1;
      y += band.h + M.bandGap;
      width = Math.max(width, band.x + band.w + M.pad);
    }
    return {bands: ordered, width, height: y - M.bandGap + M.pad};
  }

  function edgePath(a, b) {
    const W = M.nodeW, H = M.nodeH;
    if (a.band === b.band && b.x > a.x + W / 2) {
      const sx = a.x + W, sy = a.y + H / 2, tx = b.x, ty = b.y + H / 2;
      const dx = Math.max(30, (tx - sx) * 0.5);
      return `M${sx},${sy} C${sx + dx},${sy} ${tx - dx},${ty} ${tx - 2},${ty}`;
    }
    if (a.band === b.band) {
      // same column (wrapped) or backwards: bulge out to the right
      const sx = a.x + W, sy = a.y + H / 2, tx = b.x + W, ty = b.y + H / 2;
      return `M${sx},${sy} C${sx + 46},${sy} ${tx + 46},${ty} ${tx + 2},${ty}`;
    }
    const down = a.y < b.y;
    const sx = a.x + W / 2, sy = down ? a.y + H : a.y;
    const tx = b.x + W / 2, ty = down ? b.y - 2 : b.y + H + 2;
    const dy = Math.max(50, Math.abs(ty - sy) * 0.35) * (down ? 1 : -1);
    return `M${sx},${sy} C${sx},${sy + dy} ${tx},${ty - dy} ${tx},${ty}`;
  }

  function truncate(text, maxChars) {
    return text.length > maxChars ? text.slice(0, maxChars - 1) + "…" : text;
  }

  /**
   * Create a map in ``container``. Options:
   *   src          JSON URL (nodes, edges); default: the container's data-src
   *   data         the JSON itself instead of ``src``
   *   minimap      element for the overview map (optional)
   *   compact      smaller margins, open item on click (detail page)
   *   onSelect     callback(node | null, api)
   *   onReady      callback(api)
   */
  async function create(container, options = {}) {
    const data = options.data || (await (await fetch(options.src || container.dataset.src)).json());
    const all = data.nodes;
    const byId = new Map(all.map((n) => [n.id, n]));

    const categories = [...new Set(all.map((n) => n.category).filter(Boolean))].sort((a, b) => a.localeCompare(b, "de"));
    const colorOf = new Map(categories.map((c, i) => [c, PALETTE[i % PALETTE.length]]));
    const nodeColor = (n) => colorOf.get(n.category) || "#8a8f98";

    const svg = svgEl("svg", {class: "tm-svg", role: "img", "aria-label": "Techtree-Karte"});
    container.replaceChildren(svg);
    const defs = svgEl("defs");
    PALETTE.concat(["#8a8f98", "#e0b44c", "#4cc27f"]).forEach((color, i) => {
      const marker = svgEl("marker", {
        id: `tm-arrow-${i}`, viewBox: "0 0 10 10", refX: 9, refY: 5,
        markerWidth: 6, markerHeight: 6, orient: "auto-start-reverse",
      });
      marker.appendChild(svgEl("path", {d: "M0,0 L10,5 L0,10 z", fill: color}));
      defs.appendChild(marker);
    });
    svg.appendChild(defs);
    const markerIndex = (color) => Math.max(0, PALETTE.concat(["#8a8f98"]).indexOf(color));
    const viewport = svgEl("g");
    svg.appendChild(viewport);

    const state = {x: 0, y: 0, k: 1, filter: () => true, selected: null, size: {width: 1, height: 1}};
    let nodeEls = new Map(), edgeEls = [], visible = [], preds = new Map(), succs = new Map(), bands = [];

    function applyTransform() {
      viewport.setAttribute("transform", `translate(${state.x},${state.y}) scale(${state.k})`);
      drawMiniView();
    }

    function render() {
      visible = all.filter((n) => state.filter(n));
      const ids = new Set(visible.map((n) => n.id));
      preds = new Map(visible.map((n) => [n.id, []]));
      succs = new Map(visible.map((n) => [n.id, []]));
      const edges = data.edges.filter((e) => ids.has(e.source) && ids.has(e.target));
      edges.forEach((e) => { preds.get(e.target).push(e.source); succs.get(e.source).push(e.target); });
      const result = layout(visible, preds, succs);
      bands = result.bands;
      state.size = {width: result.width, height: result.height};

      viewport.replaceChildren();
      nodeEls = new Map();
      edgeEls = [];
      const bandLayer = svgEl("g", {class: "tm-bands"});
      const edgeLayer = svgEl("g", {class: "tm-edges"});
      const titleLayer = svgEl("g", {class: "tm-titles"});
      const nodeLayer = svgEl("g", {class: "tm-nodes"});
      viewport.append(bandLayer, edgeLayer, titleLayer, nodeLayer);

      for (const band of bands) {
        bandLayer.appendChild(svgEl("rect", {class: "tm-band", x: band.x, y: band.y, width: band.w, height: band.h, rx: 14}));
        const title = svgEl("text", {class: "tm-band-title", x: band.x + 18, y: band.y + 28});
        title.textContent = band.label;
        const owned = band.nodes.filter((n) => n.owned).length;
        const meta = svgEl("tspan", {class: "tm-band-meta", dx: 12});
        meta.textContent = `${band.nodes.length} Einträge · ${owned} vorhanden`;
        title.appendChild(meta);
        const plate = svgEl("rect", {class: "tm-band-plate", rx: 6});
        titleLayer.append(plate, title);
        const box = title.getBBox();
        plate.setAttribute("x", box.x - 6);
        plate.setAttribute("y", box.y - 3);
        plate.setAttribute("width", box.width + 12);
        plate.setAttribute("height", box.height + 6);
      }

      for (const e of edges) {
        const a = byId.get(e.source), b = byId.get(e.target);
        const color = nodeColor(a);
        const path = svgEl("path", {
          class: "tm-edge" + (a.band === b.band ? "" : " tm-edge-cross"),
          d: edgePath(a, b), stroke: color, "marker-end": `url(#tm-arrow-${markerIndex(color)})`,
        });
        path.dataset.marker = path.getAttribute("marker-end");
        path.dataset.source = e.source;
        path.dataset.target = e.target;
        edgeLayer.appendChild(path);
        edgeEls.push(path);
      }

      for (const n of visible) {
        const cls = ["tm-node"];
        if (n.owned) cls.push("owned");
        else if (n.buildable) cls.push("buildable");
        if (n.placeholder) cls.push("placeholder");
        if (n.focus) cls.push("focus");
        const g = svgEl("g", {class: cls.join(" "), transform: `translate(${n.x},${n.y})`, tabindex: 0});
        g.dataset.id = n.id;
        g.appendChild(svgEl("rect", {class: "tm-box", width: M.nodeW, height: M.nodeH, rx: 7}));
        g.appendChild(svgEl("rect", {class: "tm-stripe", width: 5, height: M.nodeH, rx: 2, fill: nodeColor(n)}));
        const meta = n.owned ? "✓" : n.buildable ? "baubar" : n.fp ? fmt(n.fp) + " FP" : "";
        const label = svgEl("text", {class: "tm-label", x: 13, y: 19.5});
        label.textContent = truncate(n.label, meta.length > 2 ? 23 : 30);
        g.appendChild(label);
        if (meta) {
          const m = svgEl("text", {class: "tm-meta", x: M.nodeW - 9, y: 19.5, "text-anchor": "end"});
          m.textContent = meta;
          g.appendChild(m);
        }
        const tip = svgEl("title");
        const facts = [KIND_LABELS[n.kind] || n.kind, n.category, n.evo != null ? "EVO " + n.evo : "", n.fp ? fmt(n.fp) + " FP" : ""];
        tip.textContent = `${n.label}\n${facts.filter(Boolean).join(" · ")}${n.owned ? "\n✓ vorhanden" : ""}${n.buildable ? "\nbaubar" : ""}${n.placeholder ? "\nInfoseite fehlt" : ""}`;
        g.appendChild(tip);
        nodeLayer.appendChild(g);
        nodeEls.set(n.id, g);
      }
      buildMini();
      if (state.selected && nodeEls.has(state.selected)) select(state.selected, false);
      else select(null, false);
    }

    // --- highlighting ---------------------------------------------------------------------------
    function walk(start, links) {
      const seen = new Set();
      const stack = [...(links.get(start) || [])];
      while (stack.length) {
        const id = stack.pop();
        if (seen.has(id)) continue;
        seen.add(id);
        stack.push(...(links.get(id) || []));
      }
      return seen;
    }

    const UP_MARKER = `url(#tm-arrow-${PALETTE.length + 1})`;
    const DOWN_MARKER = `url(#tm-arrow-${PALETTE.length + 2})`;

    function clearMarks() {
      svg.classList.remove("tm-hovering", "tm-selecting");
      svg.querySelectorAll(".hot, .up, .down, .sel").forEach((el) => {
        el.classList.remove("hot", "up", "down", "sel");
        if (el.dataset.marker) el.setAttribute("marker-end", el.dataset.marker);
      });
    }

    function hover(id) {
      if (state.selected) return;
      svg.classList.remove("tm-hovering");
      svg.querySelectorAll(".hot").forEach((el) => el.classList.remove("hot"));
      if (id == null) return;
      svg.classList.add("tm-hovering");
      const keep = new Set([id, ...preds.get(id), ...succs.get(id)]);
      keep.forEach((k) => nodeEls.get(k)?.classList.add("hot"));
      edgeEls.forEach((p) => {
        if (Number(p.dataset.source) === id || Number(p.dataset.target) === id) p.classList.add("hot");
      });
    }

    function select(id, notify = true) {
      clearMarks();
      state.selected = id;
      if (id != null) {
        const up = walk(id, preds), down = walk(id, succs);
        svg.classList.add("tm-selecting");
        nodeEls.get(id)?.classList.add("sel");
        up.forEach((k) => nodeEls.get(k)?.classList.add("up"));
        down.forEach((k) => nodeEls.get(k)?.classList.add("down"));
        edgeEls.forEach((p) => {
          const s = Number(p.dataset.source), t = Number(p.dataset.target);
          if ((up.has(s) || s === id) && (up.has(t) || t === id)) {
            p.classList.add("up");
            p.setAttribute("marker-end", UP_MARKER);
          } else if ((down.has(t) || t === id) && (down.has(s) || s === id)) {
            p.classList.add("down");
            p.setAttribute("marker-end", DOWN_MARKER);
          }
        });
      }
      if (notify && options.onSelect) options.onSelect(id == null ? null : summary(id), api);
    }

    function summary(id) {
      const n = byId.get(id);
      return {...n, kindLabel: KIND_LABELS[n.kind] || n.kind, upCount: walk(id, preds).size, downCount: walk(id, succs).size};
    }

    // --- pan & zoom -----------------------------------------------------------------------------
    function zoomAt(factor, cx, cy) {
      const k = Math.min(2.5, Math.max(0.08, state.k * factor));
      state.x = cx - (cx - state.x) * (k / state.k);
      state.y = cy - (cy - state.y) * (k / state.k);
      state.k = k;
      applyTransform();
    }

    function fit() {
      const r = svg.getBoundingClientRect();
      const k = Math.min(1.1, Math.max(0.08, Math.min(r.width / state.size.width, r.height / state.size.height)));
      state.k = k;
      state.x = (r.width - state.size.width * k) / 2;
      state.y = Math.max(0, (r.height - state.size.height * k) / 2);
      applyTransform();
    }

    function centerOn(id, minZoom = 0.9) {
      const n = byId.get(id);
      if (!n || n.x == null) return;
      const r = svg.getBoundingClientRect();
      state.k = Math.max(state.k, minZoom);
      state.x = r.width / 2 - (n.x + M.nodeW / 2) * state.k;
      state.y = r.height / 2 - (n.y + M.nodeH / 2) * state.k;
      applyTransform();
    }

    function centerOnBand(key) {
      const band = bands.find((b) => b.key === key);
      if (!band) return;
      const r = svg.getBoundingClientRect();
      state.k = Math.min(1, Math.max(0.3, r.width / (band.w + 2 * M.pad)));
      state.x = M.pad / 2 - band.x * state.k;
      state.y = 20 - band.y * state.k;
      applyTransform();
    }

    // One pointer pans (mouse or finger), two fingers pinch to zoom.
    let drag = null;
    let pinch = null;
    const touches = new Map();
    const pinchInfo = () => {
      const [a, b] = [...touches.values()];
      const r = svg.getBoundingClientRect();
      return {dist: Math.hypot(a.x - b.x, a.y - b.y), cx: (a.x + b.x) / 2 - r.left, cy: (a.y + b.y) / 2 - r.top};
    };
    svg.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      if (e.pointerType === "touch") {
        touches.set(e.pointerId, {x: e.clientX, y: e.clientY});
        if (touches.size === 2) {
          for (const id of touches.keys()) { try { svg.setPointerCapture(id); } catch (err) { /* already released */ } }
          drag = null;
          pinch = {...pinchInfo(), k: state.k, x: state.x, y: state.y};
          return;
        }
        if (touches.size > 2) return;
      }
      drag = {x: e.clientX, y: e.clientY, sx: state.x, sy: state.y, moved: false, id: e.pointerId};
    });
    svg.addEventListener("pointermove", (e) => {
      if (touches.has(e.pointerId)) touches.set(e.pointerId, {x: e.clientX, y: e.clientY});
      if (pinch) {
        if (touches.size < 2) return;
        const now = pinchInfo();
        const k = Math.min(2.5, Math.max(0.08, pinch.k * now.dist / Math.max(1, pinch.dist)));
        // keep the map point under the starting midpoint under the current midpoint
        state.x = now.cx - (pinch.cx - pinch.x) * (k / pinch.k);
        state.y = now.cy - (pinch.cy - pinch.y) * (k / pinch.k);
        state.k = k;
        applyTransform();
        return;
      }
      if (!drag) {
        if (e.pointerType === "touch") return;
        const g = e.target.closest(".tm-node");
        hover(g ? Number(g.dataset.id) : null);
        return;
      }
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (!drag.moved && Math.hypot(dx, dy) > (e.pointerType === "touch" ? 8 : 4)) {
        drag.moved = true;
        svg.setPointerCapture(drag.id);
        svg.classList.add("tm-dragging");
      }
      if (drag.moved) {
        state.x = drag.sx + dx;
        state.y = drag.sy + dy;
        applyTransform();
      }
    });
    const endDrag = (e) => {
      if (touches.delete(e.pointerId) && pinch) {
        // the gesture ends when the last finger lifts; never treat it as a tap
        if (touches.size === 0) pinch = null;
        return;
      }
      if (!drag) return;
      const wasDrag = drag.moved;
      drag = null;
      svg.classList.remove("tm-dragging");
      if (wasDrag || e.type !== "pointerup") return;
      const g = e.target.closest(".tm-node");
      if (!g) { select(null); return; }
      const id = Number(g.dataset.id);
      if (options.compact) { window.location = byId.get(id).url; return; }
      select(id);
    };
    svg.addEventListener("pointerup", endDrag);
    svg.addEventListener("pointercancel", endDrag);
    svg.addEventListener("pointerleave", () => hover(null));
    svg.addEventListener("dblclick", (e) => {
      const g = e.target.closest(".tm-node");
      if (g) window.location = byId.get(Number(g.dataset.id)).url;
    });
    svg.addEventListener("keydown", (e) => {
      const g = e.target.closest(".tm-node");
      if (g && e.key === "Enter") window.location = byId.get(Number(g.dataset.id)).url;
      if (e.key === "Escape") select(null);
    });
    svg.addEventListener("wheel", (e) => {
      e.preventDefault();
      const r = svg.getBoundingClientRect();
      zoomAt(e.deltaY < 0 ? 1.15 : 1 / 1.15, e.clientX - r.left, e.clientY - r.top);
    }, {passive: false});

    // --- minimap --------------------------------------------------------------------------------
    let miniSvg = null, miniRect = null;
    function buildMini() {
      if (!options.minimap) return;
      const {width, height} = state.size;
      miniSvg = svgEl("svg", {viewBox: `0 0 ${width} ${height}`, preserveAspectRatio: "xMidYMid meet"});
      for (const band of bands) {
        miniSvg.appendChild(svgEl("rect", {class: "tm-mini-band", x: band.x, y: band.y, width: band.w, height: band.h, rx: 14}));
      }
      for (const n of visible) {
        miniSvg.appendChild(svgEl("rect", {
          x: n.x, y: n.y, width: M.nodeW, height: M.nodeH,
          class: "tm-mini-node" + (n.owned ? " owned" : ""),
        }));
      }
      miniRect = svgEl("rect", {class: "tm-mini-view", "stroke-width": Math.max(4, width / 250)});
      miniSvg.appendChild(miniRect);
      options.minimap.replaceChildren(miniSvg);
      let down = false;
      const move = (e) => {
        const r = miniSvg.getBoundingClientRect();
        const scale = Math.min(r.width / width, r.height / height);
        const ox = (r.width - width * scale) / 2, oy = (r.height - height * scale) / 2;
        const px = (e.clientX - r.left - ox) / scale, py = (e.clientY - r.top - oy) / scale;
        const s = svg.getBoundingClientRect();
        state.x = s.width / 2 - px * state.k;
        state.y = s.height / 2 - py * state.k;
        applyTransform();
      };
      miniSvg.addEventListener("pointerdown", (e) => { down = true; miniSvg.setPointerCapture(e.pointerId); move(e); });
      miniSvg.addEventListener("pointermove", (e) => { if (down) move(e); });
      miniSvg.addEventListener("pointerup", () => { down = false; });
      drawMiniView();
    }
    function drawMiniView() {
      if (!miniRect) return;
      const r = svg.getBoundingClientRect();
      miniRect.setAttribute("x", -state.x / state.k);
      miniRect.setAttribute("y", -state.y / state.k);
      miniRect.setAttribute("width", r.width / state.k);
      miniRect.setAttribute("height", r.height / state.k);
    }

    // --- public API -----------------------------------------------------------------------------
    const api = {
      fit,
      zoomBy: (f) => { const r = svg.getBoundingClientRect(); zoomAt(f, r.width / 2, r.height / 2); },
      centerOn,
      centerOnBand,
      select: (id) => { select(id); if (id != null) centerOn(id, state.k); },
      setFilter: (fn) => { state.filter = fn; render(); fit(); },
      search: (query) => {
        const q = query.trim().toLowerCase();
        nodeEls.forEach((g) => g.classList.remove("match"));
        if (q.length < 2) return [];
        const hits = visible.filter((n) => n.label.toLowerCase().includes(q));
        hits.forEach((n) => nodeEls.get(n.id)?.classList.add("match"));
        return hits.map((n) => n.id);
      },
      bands: () => bands.map((b) => ({key: b.key, label: b.label})),
      categories: () => categories.map((c) => ({name: c, color: colorOf.get(c)})),
      truncated: data.truncated,
    };

    render();
    const focus = all.find((n) => n.focus);
    fit();
    if (focus) {
      select(focus.id, false);
      if (!options.compact) centerOn(focus.id, Math.max(state.k, 0.7));
    }
    window.addEventListener("resize", drawMiniView);
    if (options.onReady) options.onReady(api);
    return api;
  }

  window.iudbTechMap = {create, KIND_LABELS};
})();
