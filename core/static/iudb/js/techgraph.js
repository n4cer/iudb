/* Tech tree graph (Cytoscape.js + dagre), shared by the graph page and the detail page. */
(function () {
  "use strict";

  const COLORS = {research: "#4a90d9", building: "#e0913f", ship: "#a66bd1", defense: "#d9534f", other: "#8a8f98"};
  // User-facing labels stay German.
  const KIND_LABELS = {research: "Forschung", building: "Gebäude", ship: "Schiff", defense: "Verteidigung", other: "Sonstiges"};

  const color = (node) => COLORS[node.data("kind")] || COLORS.other;
  const width = (node) => Math.max(56, node.data("label").length * 6.6 + 22);

  const STYLE = [
    {selector: "node", style: {
      "shape": "round-rectangle", "label": "data(label)", "width": width, "height": 26,
      "text-valign": "center", "text-halign": "center", "font-size": 11, "color": "#e8eaed",
      "background-color": "#1b2029", "border-width": 2, "border-color": color,
      "transition-property": "opacity", "transition-duration": "150ms"}},
    {selector: "node[?owned]", style: {"background-color": color, "color": "#fff", "font-weight": "bold"}},
    {selector: "node[?placeholder]", style: {"border-style": "dashed", "font-style": "italic", "opacity": 0.7}},
    {selector: "node[?focus]", style: {"border-width": 4, "border-color": "#fff", "height": 32, "font-size": 13}},
    {selector: "edge", style: {
      "width": 1.3, "line-color": "#4b5563", "target-arrow-color": "#4b5563", "target-arrow-shape": "triangle",
      "curve-style": "bezier", "arrow-scale": 0.8, "transition-property": "opacity", "transition-duration": "150ms"}},
    {selector: ".faded", style: {"opacity": 0.12}},
    {selector: "edge.up", style: {"line-color": "#e0b44c", "target-arrow-color": "#e0b44c", "width": 2.4}},
    {selector: "edge.down", style: {"line-color": "#4cc27f", "target-arrow-color": "#4cc27f", "width": 2.4}},
    {selector: "node.match", style: {"underlay-color": "#fff", "underlay-opacity": 0.35, "underlay-padding": 7}},
    {selector: "node:selected", style: {"underlay-color": "#e0b44c", "underlay-opacity": 0.45, "underlay-padding": 6}},
  ];

  function layout(rankDir) {
    return {name: "dagre", rankDir: rankDir, nodeSep: 12, rankSep: 70, edgeSep: 6, padding: 20};
  }

  /** Highlight the requirements (up) and unlocks (down) of ``node``; reset with ``null``. */
  function highlight(cy, node) {
    cy.elements().removeClass("faded up down");
    if (!node) return;
    const up = node.predecessors();
    const down = node.successors();
    cy.elements().not(up.union(down).union(node)).addClass("faded");
    up.edges().addClass("up");
    down.edges().addClass("down");
  }

  /**
   * Render the graph into ``el`` (data-src = JSON URL).
   * Options: navigateOnTap (open detail page on tap), onSelect(node | null), rankDir.
   */
  async function render(el, options = {}) {
    const response = await fetch(el.dataset.src);
    const data = await response.json();
    const rankDir = options.rankDir || "LR";
    const cy = cytoscape({
      container: el,
      elements: [...data.nodes, ...data.edges],
      style: STYLE,
      layout: layout(rankDir),
      minZoom: 0.08,
      maxZoom: 2.5,
      wheelSensitivity: 0.3,
    });
    cy.data("rankDir", rankDir);

    cy.on("tap", "node", (evt) => {
      if (options.navigateOnTap) {
        window.location = evt.target.data("url");
        return;
      }
      highlight(cy, evt.target);
      if (options.onSelect) options.onSelect(evt.target);
    });
    cy.on("dbltap", "node", (evt) => { window.location = evt.target.data("url"); });
    cy.on("tap", (evt) => {
      if (evt.target === cy) {
        highlight(cy, null);
        if (options.onSelect) options.onSelect(null);
      }
    });
    cy.on("mouseover", "node", () => { el.style.cursor = "pointer"; });
    cy.on("mouseout", "node", () => { el.style.cursor = ""; });

    const focus = cy.nodes("[?focus]");
    if (focus.nonempty()) highlight(cy, focus);
    return {cy, truncated: data.truncated};
  }

  function relayout(cy) {
    const rankDir = cy.data("rankDir") === "LR" ? "TB" : "LR";
    cy.data("rankDir", rankDir);
    cy.elements(":visible").layout(layout(rankDir)).run();
  }

  window.iudbTechGraph = {render, highlight, relayout, COLORS, KIND_LABELS};
})();
