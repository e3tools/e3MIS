#!/usr/bin/env python3
"""Writes the generated copies of docs/design-tokens.json and checks contrast (WCAG AA).

    python tools/material/build_tokens.py            # MIS stylesheet variables
    python tools/material/build_tokens.py --check    # fails when a generated file is stale

The MIS copy is static/css/m3-tokens.css. The field app and the dashboard get their own
generated copy (tokens.ts, a Sass partial) when their migration starts: add the writer here,
do not write tokens by hand in those repositories.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "docs" / "design-tokens.json"
CSS = ROOT / "static" / "css" / "m3-tokens.css"
AA = 4.5


def luminance(hex_colour):
    channels = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(foreground, background):
    high, low = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def rgb(hex_colour):
    return ", ".join(str(int(hex_colour[i:i + 2], 16)) for i in (1, 3, 5))


def css(tokens):
    lines = ["/* Generated from docs/design-tokens.json by tools/material/build_tokens.py. Do not edit. */", ":root {"]
    for name, value in tokens["color"].items():
        lines.append(f"  --m3-{name}: {value};")
        lines.append(f"  --m3-{name}-rgb: {rgb(value)};")
    lines.append(f"  --m3-font: {tokens['font']['family']};")
    lines.append(f"  --m3-font-mono: {tokens['font']['mono']};")
    for name, spec in tokens["type"].items():
        lines.append(f"  --m3-type-{name}: {spec['weight']} {spec['size'] / 16:g}rem/{spec['line'] / 16:g}rem var(--m3-font);")
    for group in ("shape", "space", "size"):
        for name, value in tokens[group].items():
            lines.append(f"  --m3-{group}-{name}: {value}px;")
    for name, value in tokens["motion"].items():
        lines.append(f"  --m3-motion-{name}: {value};")
    lines.append("}")
    return "\n".join(lines) + "\n"


def main():
    tokens = json.loads(SOURCE.read_text())
    failed = False
    for foreground, background in tokens["contrast-pairs"]:
        ratio = contrast(tokens["color"][foreground], tokens["color"][background])
        if ratio < AA:
            failed = True
            print(f"contrast {foreground} on {background}: {ratio:.2f} < {AA}")
    output = css(tokens)
    if "--check" in sys.argv:
        if not CSS.exists() or CSS.read_text() != output:
            failed = True
            print(f"{CSS.relative_to(ROOT)} is stale: run tools/material/build_tokens.py")
    else:
        CSS.write_text(output)
        print(f"wrote {CSS.relative_to(ROOT)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
