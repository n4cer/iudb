"""Small texts in the real page format (as of 2026-12-09) for tech tree tests."""


def research_text(name, fp, category="Testgebiet", research=(), buildings=(), enables=(), evo=1):
    lines = [name, f"{category} · EVO {evo}", "📖 Beschreibung", "Beschreibung folgt.", "", "🔬 Forschungskosten"]
    lines.append(f"forschungspunkte: {fp}")
    lines += ["", "🔒 Voraussetzungen"]
    if research:
        lines += ["forschungen:"] + [f"✓ {r}" for r in research] + [""]
    if buildings:
        lines += ["gebaeude:"] + [f"✓ {b}" for b in buildings] + [""]
    if enables:
        lines += ["🚀 Freischaltungen", "forschungen: " + ", ".join(enables)]
    lines += ["", "Schließen"]
    return "\r\n".join(lines)


def building_text(name, costs, research=("Keine",), buildings=("Keine",)):
    return "\n".join(
        [
            name,
            "👁 Ausblenden",
            "Stufe:",
            "0 / 1",
            "Kosten",
            costs.replace(" · ", ""),
            "Beschreibung",
            "Ein Testgebäude.",
            "Grundkosten",
            costs,
            "Grundbauzeit",
            "10 Std.",
            "Punkte",
            "50",
            "Forschungsvoraussetzungen",
            *research,
            "Gebäudevoraussetzungen",
            *buildings,
        ]
    )
