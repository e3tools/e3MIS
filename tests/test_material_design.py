"""Material Design line: the generated files are current and no Bootstrap 4 markup came back.

`develop` is still written for Bootstrap 4, so a merge from it can bring old class names or
attributes. When `test_no_bootstrap_4_markup` fails, run `python tools/material/bs5_migrate.py`.
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(script, *args):
    return subprocess.run([sys.executable, str(ROOT / "tools" / "material" / script), *args],
                          capture_output=True, text=True)


def test_design_tokens_are_current_and_pass_contrast():
    result = run("build_tokens.py", "--check")
    assert result.returncode == 0, result.stdout


def test_no_bootstrap_4_markup():
    result = run("bs5_migrate.py", "--check")
    assert result.returncode == 0, result.stdout


def test_pages_load_nothing_from_outside_servers():
    """The production server may not reach CDNs: styles, scripts and fonts come from static/."""
    outside = re.compile(r"""<(?:link|script)\b[^>]*(?:href|src)=["']https?://""")
    found = [str(path.relative_to(ROOT)) for path in (ROOT / "templates" / "layout").rglob("*.html")
             if outside.search(path.read_text())]
    found += [str(path.relative_to(ROOT)) for path in [ROOT / "templates" / "auth" / "login.html",
                                                       ROOT / "templates" / "events" / "public_base.html"]
              if outside.search(path.read_text())]
    assert not found, found


def test_every_mapped_icon_has_a_glyph_rule():
    import json
    mapping = json.loads((ROOT / "tools" / "material" / "icons.json").read_text())
    css = (ROOT / "static" / "css" / "m3-icons.css").read_text()
    missing = [name for name in mapping if not name.startswith("$") and f".{name}::before {{ content:" not in css]
    assert not missing, f"run tools/material/build_icons.py: {missing}"
