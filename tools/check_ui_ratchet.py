#!/usr/bin/env python3
"""Hand-drawn UI ratchet gate for plugin web sources (pure Python stdlib)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parent.parent
BASELINE_PATH = Path(__file__).resolve().parent / "ui-ratchet-baseline.json"
SKIP_DIRS = frozenset({"node_modules", "dist", "generated", "__pycache__"})
METRICS = ("raw_controls", "inline_styles", "hex_colors")

RAW_CONTROL_RE = re.compile(r"<(?:button|input|select|textarea)(?=[\s/>])")
INLINE_STYLE_RE = re.compile(r"\bstyle=\{\{")
HEX_COLOR_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b")


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return re.sub(r"//[^\n]*", "", text)


def measure_plugin_web(web_src: Path) -> dict[str, int]:
    """Count raw HTML controls, inline style objects, and hex colors in a plugin web/src tree."""
    counts = {metric: 0 for metric in METRICS}
    if not web_src.is_dir():
        return counts
    for path in sorted(web_src.rglob("*")):
        if not path.is_file() or path.suffix not in {".ts", ".tsx"}:
            continue
        rel = path.relative_to(web_src)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        text = _strip_comments(path.read_text(encoding="utf-8"))
        counts["raw_controls"] += len(RAW_CONTROL_RE.findall(text))
        counts["inline_styles"] += len(INLINE_STYLE_RE.findall(text))
        counts["hex_colors"] += len(HEX_COLOR_RE.findall(text))
    return counts


def scan_repo_web(repo_root: Path) -> dict[str, dict[str, int]]:
    """Return measured UI counts for every plugin that contains web/src."""
    plugins_dir = repo_root / "plugins"
    if not plugins_dir.is_dir():
        return {}
    results: dict[str, dict[str, int]] = {}
    for plugin_dir in sorted(plugins_dir.iterdir()):
        web_src = plugin_dir / "web" / "src"
        if plugin_dir.is_dir() and web_src.is_dir():
            results[plugin_dir.name] = measure_plugin_web(web_src)
    return results


def evaluate_ratchet(
    actual: dict[str, dict[str, int]],
    baseline: dict[str, dict[str, int]],
) -> tuple[list[str], list[str]]:
    """Compare measured counts against a monotonic ratchet baseline."""
    errors: list[str] = []
    notes: list[str] = []
    for plugin_id in sorted(actual):
        plugin_actual = actual[plugin_id]
        plugin_base = baseline.get(plugin_id, {metric: 0 for metric in METRICS})
        for metric in METRICS:
            cur = int(plugin_actual.get(metric, 0))
            cap = int(plugin_base.get(metric, 0))
            if cur > cap:
                errors.append(
                    f"UI ratchet regression in plugins/{plugin_id} ({metric}): actual={cur} > baseline={cap}"
                )
            elif cur < cap:
                notes.append(
                    f"UI ratchet tightened in plugins/{plugin_id} ({metric}): actual={cur} < baseline={cap}; "
                    "run --update-baseline to lock the lower count"
                )
    return errors, notes


def update_baseline(repo_root: Path, baseline_path: Path) -> int:
    """Tighten baseline file; refuse to raise any existing count."""
    actual = scan_repo_web(repo_root)
    existing: dict[str, dict[str, int]] = {}
    if baseline_path.is_file():
        doc = json.loads(baseline_path.read_text(encoding="utf-8"))
        raw_plugins = doc.get("plugins")
        if isinstance(raw_plugins, dict):
            existing = {
                str(k): {m: int(v.get(m, 0)) for m in METRICS}
                for k, v in raw_plugins.items()
                if isinstance(v, dict)
            }
    if existing:
        errors, _ = evaluate_ratchet(actual, existing)
        if errors:
            for err in errors:
                print(f"ERROR: {err}", file=sys.stderr)
            return 1
    payload = {
        "schema": "soiadeck.ui-ratchet-baseline/v1",
        "metrics": list(METRICS),
        "plugins": {
            pid: {metric: int(counts[metric]) for metric in METRICS}
            for pid, counts in sorted(actual.items())
        },
    }
    baseline_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"UI_RATCHET_BASELINE_UPDATED: plugins={len(actual)}")
    return 0


def run_self_test() -> None:
    """Verify ratchet counting, regression rejection, and monotonic tightening."""
    with tempfile.TemporaryDirectory(prefix="sd-ui-ratchet-") as tmp:
        root = Path(tmp)
        sample = root / "plugins" / "demo" / "web" / "src"
        sample.mkdir(parents=True)
        (sample / "View.tsx").write_text(
            'export const View = () => <button style={{ color: "#fff" }}>ok</button>;\n',
            encoding="utf-8",
        )
        measured = scan_repo_web(root)
        assert measured == {"demo": {"raw_controls": 1, "inline_styles": 1, "hex_colors": 1}}, measured
        errs, _ = evaluate_ratchet(measured, {"demo": {"raw_controls": 0, "inline_styles": 0, "hex_colors": 0}})
        assert len(errs) == 3, errs
        errs_ok, notes = evaluate_ratchet(
            measured, {"demo": {"raw_controls": 2, "inline_styles": 1, "hex_colors": 1}}
        )
        assert not errs_ok and len(notes) == 1, (errs_ok, notes)
        exact_errs, exact_notes = evaluate_ratchet(
            measured, {"demo": {"raw_controls": 1, "inline_styles": 1, "hex_colors": 1}}
        )
        assert not exact_errs and not exact_notes, (exact_errs, exact_notes)
    print("UI_RATCHET_SELF_TEST: OK")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check hand-drawn UI ratchet baseline for plugin web UIs.")
    parser.add_argument("--baseline", type=Path, default=BASELINE_PATH, help="Baseline JSON path")
    parser.add_argument("--update-baseline", action="store_true", help="Write or tighten baseline JSON")
    parser.add_argument(
        "--fail-on-loose",
        action="store_true",
        help="Fail when measured counts are strictly below the committed baseline",
    )
    parser.add_argument("--self-test", action="store_true", help="Run built-in self-tests")
    args = parser.parse_args(argv)

    if args.self_test:
        run_self_test()
        return 0
    if args.update_baseline:
        return update_baseline(REPO_ROOT, args.baseline)
    if not args.baseline.is_file():
        print(f"ERROR: missing baseline file {args.baseline}", file=sys.stderr)
        return 1
    doc = json.loads(args.baseline.read_text(encoding="utf-8"))
    if doc.get("schema") != "soiadeck.ui-ratchet-baseline/v1":
        print("ERROR: invalid ui-ratchet baseline schema", file=sys.stderr)
        return 1
    baseline = doc.get("plugins")
    if not isinstance(baseline, dict):
        print("ERROR: ui-ratchet baseline plugins must be an object", file=sys.stderr)
        return 1
    actual = scan_repo_web(REPO_ROOT)
    errors, notes = evaluate_ratchet(actual, baseline)
    for note in notes:
        print(f"NOTE: {note}")
    if args.fail_on_loose and notes:
        errors.extend(notes)
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print(f"UI_RATCHET: OK (plugins={len(actual)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
