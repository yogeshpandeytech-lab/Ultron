from pathlib import Path
from app.persona.template_banks import LINE_BANKS

# Output to ignored directory to avoid recreating deleted repository tracking files
doc_path = Path("docs/generated/persona_line_banks.md")
doc_path.parent.mkdir(parents=True, exist_ok=True)

lines_out = []
lines_out.append("# NEXUS Persona Line Banks Sheet\n")
lines_out.append("This document is generated directly from code (`app/persona/template_banks.py`).")
lines_out.append("It contains every language, category/mood, and roast level line with `{nick}`, `{hour}`, and `{part_of_day}` placeholders visible.\n")

total_lines_count = 0
category_counts = {}

for lang, cats in LINE_BANKS.items():
    lines_out.append(f"## Language: {lang.upper()}\n")
    for cat, roasts in cats.items():
        lines_out.append(f"### Category: `{cat}`\n")
        for roast, items in sorted(roasts.items()):
            lines_out.append(f"#### Roast Level: {roast} ({len(items)} lines)\n")
            for idx, item in enumerate(items, 1):
                lines_out.append(f"{idx}. `{item}`")
                total_lines_count += 1
                category_counts[(lang, cat, roast)] = len(items)
            lines_out.append("")

doc_path.write_text("\n".join(lines_out), encoding="utf-8")
print(f"EXPORT COMPLETE: Wrote {total_lines_count} lines to {doc_path}")
print(f"Total cells: {len(category_counts)}")

