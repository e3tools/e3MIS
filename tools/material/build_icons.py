#!/usr/bin/env python3
"""Builds the icon font subset and static/css/m3-icons.css from tools/material/icons.json.

    python tools/material/build_icons.py /path/to/material-symbols-rounded.woff2

The full font is not in the repository (npm package @material-symbols/font-400, Apache 2.0).
Needs fontTools with brotli (in requirements through fpdf2; `pip install brotli` for woff2).
"""
import json
import sys
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parents[2]
MAPPING = ROOT / "tools" / "material" / "icons.json"
FONT_OUT = ROOT / "static" / "fonts" / "material" / "material-symbols-rounded-subset.woff2"
CSS_OUT = ROOT / "static" / "css" / "m3-icons.css"


def ligature_glyphs(font):
    """Icon name -> glyph name, read from the font's ligature table."""
    cmap = font.getBestCmap()
    by_glyph = {glyph: chr(code) for code, glyph in cmap.items()}
    names = {}
    for lookup in font["GSUB"].table.LookupList.Lookup:
        for table in lookup.SubTable:
            table = getattr(table, "ExtSubTable", table)
            for first, ligatures in getattr(table, "ligatures", {}).items():
                for ligature in ligatures:
                    try:
                        name = by_glyph[first] + "".join(by_glyph[g] for g in ligature.Component)
                    except KeyError:
                        continue
                    names[name] = ligature.LigGlyph
    return names


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    mapping = {k: v for k, v in json.loads(MAPPING.read_text()).items() if not k.startswith("$")}
    font = TTFont(sys.argv[1])
    glyphs = ligature_glyphs(font)
    codes = {glyph: code for code, glyph in font.getBestCmap().items() if code >= 0xE000}
    missing = sorted({name for name in mapping.values() if glyphs.get(name) not in codes})
    if missing:
        print("not in the font:", ", ".join(missing))
        return 1
    code_of = {name: codes[glyphs[name]] for name in set(mapping.values())}

    options = subset.Options()
    options.flavor = "woff2"
    options.layout_features = []
    options.notdef_outline = True
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=sorted(code_of.values()))
    subsetter.subset(font)
    FONT_OUT.parent.mkdir(parents=True, exist_ok=True)
    font.flavor = "woff2"
    font.save(FONT_OUT)

    lines = [
        "/* Generated from tools/material/icons.json by tools/material/build_icons.py. Do not edit. */",
        "@font-face {",
        "  font-family: 'Material Symbols Rounded';",
        "  font-style: normal;",
        "  font-weight: 400;",
        "  font-display: block;",
        "  src: url('../fonts/material/material-symbols-rounded-subset.woff2') format('woff2');",
        "}",
        "",
    ]
    selectors = ",\n".join(f".{fa}::before" for fa in sorted(mapping))
    lines.append(selectors + " {")
    lines += [
        "  font-family: 'Material Symbols Rounded';",
        "  font-weight: 400;",
        "  font-style: normal;",
        "  font-size: 1.25em;",
        "  line-height: 1;",
        "  vertical-align: -0.22em;",
        "  display: inline-block;",
        "  font-variation-settings: 'FILL' 0;",
        "  -webkit-font-smoothing: antialiased;",
        "}",
        "",
    ]
    for fa in sorted(mapping):
        lines.append(f".{fa}::before {{ content: \"\\{code_of[mapping[fa]]:x}\"; }}")
    CSS_OUT.write_text("\n".join(lines) + "\n")
    print(f"{len(mapping)} icons, {FONT_OUT.stat().st_size // 1024} KB font")
    return 0


if __name__ == "__main__":
    sys.exit(main())
