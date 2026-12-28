"""Checks that a Flask app's templates, CSS and JS follow its visual identity (brand tokens.json).

Usage (from the app root):
    python check_identity.py                       # reads brand/tokens.json-style path from --tokens
    python check_identity.py --tokens app/static/brand/tokens.json --root .
    python check_identity.py --json                # machine-readable findings

What it enforces (errors fail with exit code 1; warnings don't):
  1. stylesheet   Every full HTML page links the shared brand stylesheet (warning for "legacy" pages).
  2. palette      No hex color outside the palette in templates, CSS or JS (the brand stylesheet may
                  define tokens; SVG assets are skipped).
  3. tokens       The brand stylesheet's :root defines every palette token with the same value.
  4. fonts        font-family only names the brand fonts, generic families or var(--...).
  5. contrast     Any rule or inline style that sets both a text color and a background resolvable to
                  the palette passes the minimum contrast, and never uses a forbidden pair.

Standard library only, so it runs anywhere (CI, Heroku, a fresh checkout).
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

GENERIC_FONTS = {
    "serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "ui-sans-serif", "ui-serif",
    "ui-monospace", "ui-rounded", "emoji", "math", "fangsong", "-apple-system", "blinkmacsystemfont",
    "segoe ui", "arial", "helvetica", "helvetica neue", "georgia", "times new roman", "comic sans ms",
    "inherit", "initial", "unset", "revert",
}
SCAN_SUFFIXES = {".html", ".htm", ".jinja", ".j2", ".css", ".js"}
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", "site-packages", "build"}

HEX_RE = re.compile(r"(?<![\w&])#([0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})\b")
FONT_RE = re.compile(r"font-family\s*:\s*([^;}<>]+)", re.I)
RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}")
STYLE_ATTR_RE = re.compile(r"style\s*=\s*\"([^\"]*)\"|style\s*=\s*'([^']*)'", re.I)
VAR_RE = re.compile(r"var\(\s*(--[\w-]+)")


@dataclass
class Finding:
    level: str      # "error" | "warning"
    rule: str
    path: str
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.level.upper()} [{self.rule}] {self.message}"


# ---------------------------------------------------------------- tokens

def load_tokens(path: Path) -> dict:
    data = json.loads(path.read_text())
    for key in ("name", "stylesheet", "colors", "fonts"):
        if key not in data:
            raise ValueError(f"{path}: tokens.json needs '{key}'")
    data.setdefault("token_prefix", "--brand-")
    data.setdefault("extra_colors", {})
    data.setdefault("min_contrast", 4.5)
    data.setdefault("forbidden_pairs", [])
    data.setdefault("legacy_templates", [])
    data.setdefault("ignore", [])
    return data


def norm_hex(value: str) -> str:
    h = value.lstrip("#").upper()
    if len(h) in (3, 4):
        h = "".join(c * 2 for c in h)
    return "#" + h[:6]


def palette(tokens: dict) -> dict[str, str]:
    """name -> #RRGGBB for colors and extra_colors (values may be "#hex" or {"hex": ...})."""
    out = {}
    for group in ("colors", "extra_colors"):
        for name, v in tokens[group].items():
            out[name] = norm_hex(v["hex"] if isinstance(v, dict) else v)
    return out


# ---------------------------------------------------------------- contrast (WCAG 2.2)

def _channel(c: float) -> float:
    c /= 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hex_value: str) -> float:
    h = norm_hex(hex_value)[1:]
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


# ---------------------------------------------------------------- scanning

def iter_files(root: Path, ignore: list[str]):
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in SCAN_SUFFIXES:
            continue
        rel = p.relative_to(root).as_posix()
        if any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        if any(fnmatch.fnmatch(rel, pat) for pat in ignore):
            continue
        yield p, rel


def line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def resolve_color(value: str, pal: dict[str, str], var_map: dict[str, str]) -> str | None:
    """Turn a CSS color value into #RRGGBB when it is a palette hex or a palette var(); else None."""
    value = value.strip()
    m = VAR_RE.search(value)
    if m:
        return var_map.get(m.group(1))
    m = HEX_RE.search(value)
    if m:
        return norm_hex(m.group(0))
    return None


def parse_decls(body: str) -> dict[str, str]:
    decls = {}
    for part in body.split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            decls[k.strip().lower()] = v.strip()
    return decls


def build_var_map(css: str, prefix: str, pal: dict[str, str]) -> dict[str, str]:
    """--prefix-name -> hex, following one level of var() aliases (semantic roles)."""
    raw = dict(re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", css))
    out = {}
    for name, val in raw.items():
        m = HEX_RE.search(val)
        if m and val.strip().startswith("#"):
            out[name] = norm_hex(m.group(0))
    for _ in range(3):
        for name, val in raw.items():
            m = VAR_RE.match(val.strip())
            if m and m.group(1) in out and name not in out:
                out[name] = out[m.group(1)]
    return out


def check(root: Path, tokens: dict) -> list[Finding]:
    findings: list[Finding] = []
    pal = palette(tokens)
    allowed_hex = set(pal.values())
    prefix = tokens["token_prefix"]
    sheet_rel = tokens["stylesheet"]
    sheet_path = root / sheet_rel
    sheet_name = Path(sheet_rel).name
    fonts = {f.lower() for f in tokens["fonts"]} | GENERIC_FONTS
    by_hex = {v: k for k, v in pal.items()}
    forbidden = {(norm_hex(pal[a]), norm_hex(pal[b])) for a, b in tokens["forbidden_pairs"] if a in pal and b in pal}
    min_ratio = float(tokens["min_contrast"])

    # 3. tokens: the stylesheet defines every palette color as --prefix-name with the same value.
    if not sheet_path.exists():
        findings.append(Finding("error", "stylesheet", sheet_rel, 1, "brand stylesheet not found"))
        sheet_css = ""
    else:
        sheet_css = sheet_path.read_text()
        defined = dict((k, norm_hex(v)) for k, v in re.findall(rf"({re.escape(prefix)}[\w-]+)\s*:\s*(#[0-9a-fA-F]{{3,8}})", sheet_css))
        for name, hex_value in pal.items():
            var = prefix + name
            if var not in defined:
                findings.append(Finding("error", "tokens", sheet_rel, 1, f"{var} ({hex_value}) is not defined in :root"))
            elif defined[var] != hex_value:
                findings.append(Finding("error", "tokens", sheet_rel, line_of(sheet_css, sheet_css.find(var)),
                                        f"{var} is {defined[var]} but tokens.json says {hex_value}"))
    var_map = build_var_map(sheet_css, prefix, pal)

    for path, rel in iter_files(root, tokens["ignore"]):
        text = path.read_text(errors="replace")
        is_sheet = path.resolve() == sheet_path.resolve()
        legacy = any(fnmatch.fnmatch(rel, pat) for pat in tokens["legacy_templates"])

        # 1. stylesheet: full HTML documents must link the brand stylesheet.
        if path.suffix.lower() in {".html", ".htm", ".jinja", ".j2"} and re.search(r"<html[\s>]", text, re.I):
            if sheet_name not in text:
                findings.append(Finding("warning" if legacy else "error", "stylesheet", rel, 1,
                                        f"page does not link {sheet_name}" + (" (legacy page)" if legacy else "")))
        if legacy:
            continue  # legacy pages are reported once above, not line by line

        # 2. palette: no stray hex colors (the brand sheet may hold the tokens themselves).
        if not is_sheet:
            for m in HEX_RE.finditer(text):
                if text[max(0, m.start() - 6):m.start()].lower().endswith(("&", "href=\"")):
                    continue
                value = norm_hex(m.group(0))
                if value not in allowed_hex:
                    findings.append(Finding("error", "palette", rel, line_of(text, m.start()),
                                            f"{m.group(0)} is not in the {tokens['name']} palette; use a {prefix}* token"))
        else:
            root_end = sheet_css.find("}") if ":root" in sheet_css else 0
            for m in HEX_RE.finditer(text):
                if m.start() < root_end:
                    continue
                value = norm_hex(m.group(0))
                if value not in allowed_hex:
                    findings.append(Finding("error", "palette", rel, line_of(text, m.start()),
                                            f"{m.group(0)} outside :root is not in the palette; add it to tokens.json or use a token"))

        # 4. fonts
        for m in FONT_RE.finditer(text):
            for fam in m.group(1).split(","):
                fam = fam.strip().strip("\"'").strip()
                if not fam or fam.startswith("var(") or fam.lower() in fonts or "{{" in fam:
                    continue
                findings.append(Finding("error", "fonts", rel, line_of(text, m.start()),
                                        f"font '{fam}' is not a brand font ({', '.join(tokens['fonts'])})"))

        # 5. contrast: CSS rule blocks and inline style attributes.
        blocks = []
        if path.suffix.lower() == ".css" or "<style" in text:
            for m in RULE_RE.finditer(text):
                blocks.append((m.start(), m.group(2)))
        for m in STYLE_ATTR_RE.finditer(text):
            blocks.append((m.start(), m.group(1) or m.group(2) or ""))
        for start, body in blocks:
            d = parse_decls(body)
            fg_raw = d.get("color")
            bg_raw = d.get("background-color") or d.get("background")
            if not fg_raw or not bg_raw:
                continue
            fg = resolve_color(fg_raw, pal, var_map)
            bg = resolve_color(bg_raw, pal, var_map)
            if not fg or not bg:
                continue
            ratio = contrast(fg, bg)
            pair = f"{by_hex.get(fg, fg)} on {by_hex.get(bg, bg)}"
            if (fg, bg) in forbidden:
                findings.append(Finding("error", "contrast", rel, line_of(text, start), f"{pair} is a forbidden pair"))
            elif ratio < min_ratio:
                findings.append(Finding("error", "contrast", rel, line_of(text, start),
                                        f"{pair} is {ratio:.2f}:1, needs {min_ratio}:1 for text"))
    return findings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tokens", default="brand/tokens.json", help="path to tokens.json (relative to --root)")
    ap.add_argument("--root", default=".", help="app root to scan")
    ap.add_argument("--json", action="store_true", help="print findings as JSON")
    ap.add_argument("--contrast", nargs=2, metavar=("FG", "BG"), help="just print the contrast of two colors")
    args = ap.parse_args(argv)

    if args.contrast:
        print(f"{contrast(*args.contrast):.2f}:1")
        return 0

    root = Path(args.root).resolve()
    tokens_path = (root / args.tokens) if not Path(args.tokens).is_absolute() else Path(args.tokens)
    try:
        tokens = load_tokens(tokens_path)
    except (OSError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    findings = check(root, tokens)
    errors = [f for f in findings if f.level == "error"]
    if args.json:
        print(json.dumps([asdict(f) for f in findings], indent=2))
    else:
        for f in findings:
            print(f)
        print(f"{tokens['name']} identity: {len(errors)} error(s), {len(findings) - len(errors)} warning(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
