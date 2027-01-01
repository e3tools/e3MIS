#!/usr/bin/env python3
"""Rewrites Bootstrap 4 markup as Bootstrap 5 in the MIS templates, scripts and form classes.

    python tools/material/bs5_migrate.py            # rewrite in place
    python tools/material/bs5_migrate.py --check    # list what would change, exit 1 if anything

Safe to run again: a converted file does not change. Run it after every merge of `develop`
into the Material line, because `develop` is still written for Bootstrap 4
(tests/test_material_design.py fails until it is run).

AdminLTE component names (info-box, card-tools, content-wrapper, nav-sidebar, btn-default,
callout, form-group, form-inline, input-group-prepend/append …) are kept on purpose: static/css/material.css
draws them, so templates shared with `develop` change as little as possible.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKIP_PARTS = {".venv", "venv", "node_modules", "collected_static", "migrations", "AdminLTE", "plugins",
              "vendor", "bootstrap", "jquery", "tests", "tools", "media", ".git"}
SIDES = {"l": "s", "r": "e"}
EDGE = r"(?<![\w-]){}(?![\w-])"


def token(old, new):
    return re.compile(EDGE.format(old)), new


RULES = [
    # data attributes read by Bootstrap's JavaScript
    (re.compile(r"(?<![\w-])data-(toggle|dismiss|target|parent|placement|delay|backdrop|keyboard)(?==)"), r"data-bs-\1"),
    # spacing: ml-2 -> ms-2, pr-md-3 -> pe-md-3
    (re.compile(r"(?<![\w-])([mp])([lr])-((?:sm-|md-|lg-|xl-)?(?:n?[0-5]|auto))(?![\w-])"),
     lambda m: f"{m.group(1)}{SIDES[m.group(2)]}-{m.group(3)}"),
    (re.compile(r"(?<![\w-])(float|text)-((?:sm-|md-|lg-|xl-)?)left(?![\w-])"), r"\1-\2start"),
    (re.compile(r"(?<![\w-])(float|text)-((?:sm-|md-|lg-|xl-)?)right(?![\w-])"), r"\1-\2end"),
    (re.compile(r"(?<![\w-])badge-(primary|secondary|success|danger|warning|info|light|dark)(?![\w-])"), r"text-bg-\1"),
    token("badge-pill", "rounded-pill"),
    (re.compile(r"(?<![\w-])font-weight-(bold|bolder|normal|light|lighter)(?![\w-])"), r"fw-\1"),
    token("font-italic", "fst-italic"),
    token("text-monospace", "font-monospace"),
    token("sr-only", "visually-hidden"),
    # forms
    token("custom-select", "form-select"),
    token("custom-control-input", "form-check-input"),
    token("custom-control-label", "form-check-label"),
    token("custom-control-inline", "form-check-inline"),
    (re.compile(r"(?<![\w-])custom-control custom-switch(?![\w-])"), "form-check form-switch"),
    (re.compile(r"(?<![\w-])custom-control custom-(?:checkbox|radio)(?![\w-])"), "form-check"),
    token("custom-control", "form-check"),
    token("custom-switch", "form-switch"),
    token("custom-file-input", "form-control"),
    token("custom-file-label", "form-label"),
    token("custom-file", "mb-3"),
    token("form-row", "row g-2"),
    token("no-gutters", "g-0"),
    token("btn-block", "w-100"),
    (re.compile(r"(?<![\w-])dropdown-menu-right(?![\w-])"), "dropdown-menu-end"),
    (re.compile(r"(?<![\w-])dropdown-menu-left(?![\w-])"), "dropdown-menu-start"),
    # close buttons: Bootstrap 5 draws the cross itself
    (re.compile(r"(<button\b[^>]*?class=\"[^\"]*?)(?<![\w-])close(?![\w-])([^\"]*\"[^>]*>)\s*"
                r"(?:<span[^>]*>\s*(?:&times;|×)\s*</span>|&times;|×)\s*(</button>)", re.S), r"\1btn-close\2\3"),
    # django-bootstrap4 -> django-bootstrap5
    (re.compile(r"(\{%\s*load\b[^%]*?)(?<![\w-])bootstrap4(?![\w-])"), r"\1django_bootstrap5"),
    (re.compile(r"(?<![\w-])form_group_class="), "wrapper_class="),
]


def convert(text):
    for pattern, replacement in RULES:
        text = pattern.sub(replacement, text)
    return text


def files():
    for pattern in ("templates/**/*.html", "static/js/*.js", "static/js/custom/*.js", "**/*.py"):
        for path in ROOT.glob(pattern):
            relative = path.relative_to(ROOT)
            if SKIP_PARTS & set(relative.parts) or path.name.endswith(".min.js") or path.name == "settings.py":
                continue
            yield path


def main():
    check = "--check" in sys.argv
    changed = []
    for path in sorted(set(files())):
        before = path.read_text(encoding="utf-8")
        after = convert(before)
        if after != before:
            changed.append(path.relative_to(ROOT))
            if not check:
                path.write_text(after, encoding="utf-8")
    for path in changed:
        print(("would change " if check else "changed ") + str(path))
    print(f"{len(changed)} file(s)")
    return 1 if check and changed else 0


if __name__ == "__main__":
    sys.exit(main())
