#!/usr/bin/env python3
"""Code comment provenance ratchet gate (pure Python stdlib).

Scans comments and docstrings in JS/TS/JSX/TSX, CSS, Python, and Shell sources
while skipping string literals, regex literals, pragmas, and license headers.
"""

from __future__ import annotations

import argparse
import ast
from dataclasses import dataclass
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tokenize

REPO_ROOT = Path(__file__).resolve().parent.parent
BASELINE_REL = Path("tools/code-comment-provenance-baseline.json")
BASELINE_SCHEMA = "soiadeck.code-comment-provenance-baseline/v1"

SCAN_ROOTS = ("plugins", "shared", "tests", "tools")
TOP_LEVEL_EXTS = (".py", ".sh", ".zsh", ".js", ".ts", ".mjs", ".cjs")
JS_EXTS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts")
CSS_EXTS = (".css",)
PY_EXTS = (".py",)
SH_EXTS = (".sh", ".zsh")
ALL_EXTS = JS_EXTS + CSS_EXTS + PY_EXTS + SH_EXTS

EXCLUDED_DIR_PARTS = frozenset(
    {
        ".git",
        ".agents",
        ".board",
        ".claude",
        ".claim-brief",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "dist",
        "build",
        "generated",
        "__generated__",
        "target",
    }
)

PRAGMA_RE = re.compile(
    r"(?:"
    r"@ts-(?:ignore|expect-error|nocheck|check)\b"
    r"|(?:eslint|oxlint|stylelint)-(?:disable|enable)(?:-next-line|-line)?\b"
    r"|prettier-ignore\b"
    r"|webpackChunkName\b"
    r"|vite-ignore\b"
    r"|@__PURE__|@preserve\b"
    r"|(?:istanbul|v8|c8)\s+ignore\b"
    r"|///\s*<reference\b"
    r"|#\s*sourceMappingURL="
    r"|\bnoqa\b"
    r"|\btype:\s*ignore\b"
    r"|\bpyright:\s*"
    r"|\bmypy:\s*"
    r"|\bpylint:\s*"
    r"|\bflake8:\s*"
    r"|\bruff:\s*"
    r"|\bfmt:\s*(?:off|on)\b"
    r"|\bisort:\s*"
    r"|\bpragma:\s*no\s+cover\b"
    r"|-\*-\s*coding:"
    r"|\bshellcheck\b"
    r"|^#!"
    r")",
    re.IGNORECASE,
)

LICENSE_RE = re.compile(
    r"(?:"
    r"SPDX-License-Identifier:"
    r"|Copyright\s+(?:\(c\)|©|\d{4})"
    r"|Licensed\s+under\s+the\b"
    r"|All\s+rights\s+reserved\."
    r")",
    re.IGNORECASE,
)

PROVENANCE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "node_id",
        re.compile(
            r"(?:G0\.0\.4(?:\.\d+)+|\bT\d+\.\d+\b"
            r"|(?<![\d.])(?:777|766|733|616)\.\d+(?:\.\d+)*(?![\d.]))"
        ),
    ),
    ("ruling_id", re.compile(r"\bR-0\d{2,3}\b")),
    ("fixes_ref", re.compile(r"\b(?:fixes|closes|resolves)\s+#\d+\b", re.IGNORECASE)),
    (
        "prototype_ref",
        re.compile(
            r"(?:原型|\b(?:resp|sys|pops|workbench|shell)\.css\b|design/ui-redesign/)"
        ),
    ),
    ("ruling_owner", re.compile(r"(?:\bOwner\b|总控|主控|裁定)")),
    (
        "date",
        re.compile(
            r"(?:\b202[4-9]-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])\b"
            r"|(?<![\d.])(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?![\d.])"
            r"(?=(?:[^\n]{0,20}(?:Owner|总控|主控|裁定|起|版|派|合入)))"
            r"|(?:Owner|总控|主控|裁定|（|\()\s*(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?![\d.]))"
        ),
    ),
    (
        "change_history",
        re.compile(
            r"(?:避免两处各写一份|原来是|原先是|旧版是|已迁入|迁自|搬家|不再[^\n]{0,16}改为|历史遗留"
            r"|\b(?:extracted|split)\s+(?:out\s+)?(?:from|of)\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "package_ticket_id",
        re.compile(
            r"(?:\bP[0-3]-(?:[A-Z]\d+|\d+)\b|\bAP-[A-Z]?\d+\b|\bWB-[A-Z]?\d+(?:\.\d+)*\b)"
        ),
    ),
    ("slice_ref", re.compile(r"\bSlice\s+\d+(?:\.\d+)*\b", re.IGNORECASE)),
    ("adr_ref", re.compile(r"\bADR-\d{3,4}\b")),
)

_JS_REGEX_PREFIX_KEYWORDS = frozenset(
    {
        "return",
        "throw",
        "case",
        "delete",
        "void",
        "typeof",
        "yield",
        "await",
        "in",
        "instanceof",
        "new",
        "of",
        "else",
        "do",
    }
)
_JS_URL_SCHEME_RE = re.compile(r"(?:https?|wss?|ftp|file):$", re.IGNORECASE)


@dataclass(frozen=True)
class Hit:
    """One provenance hit in a comment or docstring line."""

    path: str
    line: int
    categories: tuple[str, ...]
    text: str


def _is_excluded(rel: str) -> bool:
    return any(part in EXCLUDED_DIR_PARTS for part in rel.split("/"))


def collect_files(root: Path, only_files: set[str] | None = None) -> list[str]:
    proc = subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "ls-files",
            "--cached",
            "--others",
            "--exclude-standard",
            "-z",
        ],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(f"git ls-files failed: {detail}")

    scan_prefixes = tuple(f"{sub}/" for sub in SCAN_ROOTS)
    found: set[str] = set()
    for raw in proc.stdout.split(b"\0"):
        if not raw:
            continue
        rel = raw.decode("utf-8", "surrogateescape")
        if _is_excluded(rel):
            continue
        if "/" not in rel:
            if not rel.endswith(TOP_LEVEL_EXTS):
                continue
        elif not (rel.startswith(scan_prefixes) and rel.endswith(ALL_EXTS)):
            continue
        if only_files is not None and rel not in only_files:
            continue
        if (root / rel).is_file():
            found.add(rel)
    return sorted(found)


def extract_python_comments(text: str) -> list[tuple[int, str]]:
    comments: list[tuple[int, str]] = []
    try:
        tokens = tokenize.generate_tokens(io.StringIO(text).readline)
        for tok in tokens:
            if tok.type == tokenize.COMMENT:
                comments.append((tok.start[0], tok.string))
    except (tokenize.TokenError, IndentationError):
        pass

    try:
        tree = ast.parse(text)
    except SyntaxError:
        return comments

    for node in ast.walk(tree):
        if not isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            continue
        if not node.body:
            continue
        first = node.body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            start_line = first.lineno
            for idx, line_text in enumerate(first.value.value.splitlines()):
                comments.append((start_line + idx, line_text))
    return comments


def _scan_template_literal(text: str, i: int, line: int) -> tuple[int, int, bool]:
    """Consume template text up to closing backtick or '${' expression start."""
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            if text[i + 1] == "\n":
                line += 1
            i += 2
            continue
        if ch == "`":
            return i + 1, line, False
        if ch == "$" and i + 1 < n and text[i + 1] == "{":
            return i + 2, line, True
        if ch == "\n":
            line += 1
        i += 1
    return i, line, False


def _scan_regex_literal(text: str, i: int, line: int) -> tuple[int, int]:
    """Consume JS regex literal body starting right after opening '/'."""
    n = len(text)
    in_class = False
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            if text[i + 1] == "\n":
                line += 1
            i += 2
            continue
        if ch == "[":
            in_class = True
        elif ch == "]":
            in_class = False
        elif ch == "/" and not in_class:
            i += 1
            while i < n and text[i].isalpha():
                i += 1
            return i, line
        elif ch == "\n":
            # Unterminated regex literal cannot span newlines; bail out safely.
            return i, line
        i += 1
    return i, line


def extract_js_comments(text: str) -> list[tuple[int, str]]:
    """Lex JS/TS/JSX/TSX comments while ignoring strings, templates, and regexes."""
    comments: list[tuple[int, str]] = []
    i = 0
    n = len(text)
    line = 1
    regex_allowed = True
    template_brace_stack: list[int] = []
    brace_depth = 0
    recent = ""

    while i < n:
        ch = text[i]
        if ch in (" ", "\t", "\r", "\f", "\v"):
            i += 1
            continue
        if ch == "\n":
            line += 1
            i += 1
            continue

        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            # Avoid treating bare URLs inside JSX text as line comments.
            if _JS_URL_SCHEME_RE.search(recent):
                i += 2
                recent = ""
                continue
            nl = text.find("\n", i + 2)
            end = n if nl == -1 else nl
            comments.append((line, text[i:end]))
            i = end
            continue

        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            body = text[i + 2 : end if end != -1 else n]
            for offset, raw_line in enumerate(body.splitlines() or [""]):
                comments.append((line + offset, raw_line))
            line += body.count("\n")
            i = n if end == -1 else end + 2
            continue

        if ch == "/" and regex_allowed:
            i, line = _scan_regex_literal(text, i + 1, line)
            regex_allowed = False
            recent = "/"
            continue

        if ch in ('"', "'"):
            quote = ch
            i += 1
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    if text[i + 1] == "\n":
                        line += 1
                    i += 2
                    continue
                if c == quote:
                    i += 1
                    break
                if c == "\n":
                    line += 1
                i += 1
            regex_allowed = False
            recent = quote
            continue

        if ch == "`":
            i, line, entered_expr = _scan_template_literal(text, i + 1, line)
            if entered_expr:
                brace_depth += 1
                template_brace_stack.append(brace_depth)
                regex_allowed = True
            else:
                regex_allowed = False
            recent = "`"
            continue

        if ch == "{":
            brace_depth += 1
            regex_allowed = True
            recent = "{"
            i += 1
            continue

        if ch == "}":
            if template_brace_stack and brace_depth == template_brace_stack[-1]:
                template_brace_stack.pop()
                brace_depth -= 1
                i, line, entered_expr = _scan_template_literal(text, i + 1, line)
                if entered_expr:
                    brace_depth += 1
                    template_brace_stack.append(brace_depth)
                    regex_allowed = True
                else:
                    regex_allowed = False
                recent = "`"
                continue
            brace_depth = max(0, brace_depth - 1)
            regex_allowed = False
            recent = "}"
            i += 1
            continue

        if ch.isalpha() or ch in ("_", "$"):
            start = i
            i += 1
            while i < n and (text[i].isalnum() or text[i] in ("_", "$")):
                i += 1
            ident = text[start:i]
            regex_allowed = ident in _JS_REGEX_PREFIX_KEYWORDS
            recent = ident
            continue

        if ch.isdigit():
            i += 1
            while i < n and (text[i].isalnum() or text[i] in (".", "_")):
                i += 1
            regex_allowed = False
            recent = "0"
            continue

        if ch in (")", "]"):
            regex_allowed = False
        elif ch in ("(", "[", ",", ";", ":", "?", "!", "=", "&", "|", "^", "~", "+", "-", "*", "%", "<", ">"):
            regex_allowed = True
        else:
            regex_allowed = False
        if ch == ":":
            recent = f"{recent}:"
        else:
            recent = ch
        i += 1

    return comments


def extract_css_comments(text: str) -> list[tuple[int, str]]:
    comments: list[tuple[int, str]] = []
    i = 0
    n = len(text)
    line = 1
    in_str: str | None = None
    while i < n:
        ch = text[i]
        if in_str is not None:
            if ch == "\\" and i + 1 < n:
                if text[i + 1] == "\n":
                    line += 1
                i += 2
                continue
            if ch == in_str:
                in_str = None
            elif ch == "\n":
                line += 1
            i += 1
            continue
        if ch in ('"', "'"):
            in_str = ch
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            body = text[i + 2 : end if end != -1 else n]
            for offset, raw_line in enumerate(body.splitlines() or [""]):
                comments.append((line + offset, raw_line))
            line += body.count("\n")
            i = n if end == -1 else end + 2
            continue
        if ch == "\n":
            line += 1
        i += 1
    return comments


def extract_shell_comments(text: str) -> list[tuple[int, str]]:
    comments: list[tuple[int, str]] = []
    i = 0
    n = len(text)
    line = 1
    in_single = False
    in_double = False
    while i < n:
        ch = text[i]
        if in_single:
            if ch == "'":
                in_single = False
            elif ch == "\n":
                line += 1
            i += 1
            continue
        if in_double:
            if ch == "\\" and i + 1 < n:
                if text[i + 1] == "\n":
                    line += 1
                i += 2
                continue
            if ch == '"':
                in_double = False
            elif ch == "\n":
                line += 1
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            if text[i + 1] == "\n":
                line += 1
            i += 2
            continue
        if ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            i += 1
            continue
        if ch == "#":
            prev = text[i - 1] if i > 0 else "\n"
            if prev in ("\n", " ", "\t", ";", "&", "|", "(", ")"):
                nl = text.find("\n", i)
                end = n if nl == -1 else nl
                comments.append((line, text[i:end]))
                i = end
                continue
        if ch == "\n":
            line += 1
        i += 1
    return comments


def is_exempt_comment(text: str) -> bool:
    return bool(PRAGMA_RE.search(text) or LICENSE_RE.search(text))


def scan_repo(
    root: Path, only_files: set[str] | None = None
) -> tuple[dict[str, int], list[Hit]]:
    files = collect_files(root, only_files=only_files)
    counts: dict[str, int] = {}
    hits: list[Hit] = []
    for rel in files:
        text = (root / rel).read_text(encoding="utf-8", errors="replace")
        if rel.endswith(PY_EXTS):
            comment_lines = extract_python_comments(text)
        elif rel.endswith(JS_EXTS):
            comment_lines = extract_js_comments(text)
        elif rel.endswith(CSS_EXTS):
            comment_lines = extract_css_comments(text)
        else:
            comment_lines = extract_shell_comments(text)

        seen_lines: set[int] = set()
        for lineno, line_text in comment_lines:
            if lineno in seen_lines or is_exempt_comment(line_text):
                continue
            cats = tuple(
                name for name, pattern in PROVENANCE_RULES if pattern.search(line_text)
            )
            if cats:
                seen_lines.add(lineno)
                counts[rel] = counts.get(rel, 0) + 1
                hits.append(
                    Hit(path=rel, line=lineno, categories=cats, text=line_text.strip())
                )
    return counts, hits


def _changed_files_from_git(root: Path, base: str) -> set[str]:
    changed: set[str] = set()
    cmds = [
        ["git", "diff", "--name-only", "--diff-filter=ACMRT", f"{base}...HEAD"],
        ["git", "diff", "--name-only", "--diff-filter=ACMRT"],
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMRT"],
        ["git", "ls-files", "--others", "--exclude-standard"],
    ]
    for cmd in cmds:
        proc = subprocess.run(
            cmd,
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"{' '.join(cmd)} failed: {proc.stderr.strip()}")
        for line in proc.stdout.splitlines():
            line = line.strip()
            if line:
                changed.add(line)
    return changed


def load_baseline(path: Path) -> dict[str, int]:
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if "schema" in data and data.get("schema") != BASELINE_SCHEMA:
        raise ValueError(f"invalid baseline schema: {data.get('schema')!r}")
    files = data.get("files")
    if not isinstance(files, dict):
        raise ValueError("baseline files must be an object")
    return {str(k): int(v) for k, v in files.items()}


def save_baseline(path: Path, counts: dict[str, int]) -> None:
    filtered = {k: counts[k] for k in sorted(counts) if counts[k] > 0}
    payload = {
        "schema": BASELINE_SCHEMA,
        "note": "Code comment provenance ratchet baseline (counts may only decrease).",
        "total_files": len(filtered),
        "total_hits": sum(filtered.values()),
        "files": filtered,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def check_against_baseline(
    counts: dict[str, int],
    hits: list[Hit],
    baseline: dict[str, int],
    *,
    scoped_files: set[str] | None = None,
) -> tuple[list[str], list[str]]:
    violations: list[str] = []
    notes: list[str] = []
    hits_by_file: dict[str, list[Hit]] = {}
    for hit in hits:
        hits_by_file.setdefault(hit.path, []).append(hit)
    for rel, actual in sorted(counts.items()):
        allowed = baseline.get(rel, 0)
        if actual > allowed:
            sample = hits_by_file[rel][0]
            violations.append(
                f"{rel}: actual={actual} > baseline={allowed} "
                f"(first at L{sample.line} [{','.join(sample.categories)}]: {sample.text[:80]})"
            )
        elif actual < allowed:
            notes.append(
                f"{rel}: actual={actual} < baseline={allowed}; run --update-baseline to tighten"
            )
    for rel, allowed in sorted(baseline.items()):
        if scoped_files is not None and rel not in scoped_files:
            continue
        if rel not in counts and allowed > 0:
            notes.append(
                f"{rel}: actual=0 < baseline={allowed}; run --update-baseline to tighten"
            )
    return violations, notes


def run_self_test() -> int:
    node_tag = "G0.0." + "4.100.200"
    with tempfile.TemporaryDirectory(prefix="sd-prov-") as tmp:
        root = Path(tmp)
        subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
        subprocess.run(
            ["git", "-C", str(root), "config", "core.excludesfile", ""],
            check=True,
        )
        (root / ".gitignore").write_text(".claim-brief/\n", encoding="utf-8")
        (root / "plugins" / "demo" / "web" / "src").mkdir(parents=True)
        (root / "tools").mkdir(parents=True)
        (root / ".claim-brief").mkdir(parents=True)

        ts_ok = root / "plugins" / "demo" / "web" / "src" / "ok.tsx"
        ts_ok.write_text(
            "// @ts-ignore\n"
            "// SPDX-License-Identifier: MIT\n"
            f'const id = "{node_tag}";\n'
            "const re = /G0\\.0\\.4\\.123/;\n"
            "const tmpl = `value // " + node_tag + "`;\n"
            "const link = <a>https://example.com</a>;\n"
            "// Keep focus stable when dialog closes.\n"
            "export const x = id + String(re) + tmpl + String(link);\n",
            encoding="utf-8",
        )
        py_ok = root / "tools" / "ok.py"
        py_ok.write_text(
            "# ruff: noqa: E501\n"
            f'MSG = "{node_tag} R-001"\n'
            "def fn():\n"
            '    """Return the configured label."""\n'
            "    return MSG\n",
            encoding="utf-8",
        )
        css_ok = root / "plugins" / "demo" / "web" / "src" / "ok.css"
        css_ok.write_text(
            f'.a::before {{ content: "/* {node_tag} */"; }}\n'
            "/* Keep border aligned with host surface. */\n",
            encoding="utf-8",
        )
        sh_ok = root / "tools" / "ok.sh"
        sh_ok.write_text(
            "#!/usr/bin/env bash\n"
            f'echo "# {node_tag}"\n'
            "# Exit early on missing input.\n",
            encoding="utf-8",
        )
        subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "add",
                ".gitignore",
                "plugins/demo/web/src/ok.tsx",
                "plugins/demo/web/src/ok.css",
                "tools/ok.py",
                "tools/ok.sh",
            ],
            check=True,
        )
        (root / ".claim-brief" / "ignored.py").write_text(
            f"# {node_tag} ignored scratch\nx = 1\n", encoding="utf-8"
        )

        baseline_path = root / BASELINE_REL
        counts_ok, hits_ok = scan_repo(root)
        if counts_ok or hits_ok:
            print(
                f"SELF-TEST FAIL: expected 0 hits on clean files, got {counts_ok} ({hits_ok})",
                file=sys.stderr,
            )
            return 1
        save_baseline(baseline_path, counts_ok)

        ts_bad = root / "plugins" / "demo" / "web" / "src" / "bad.ts"
        ts_bad.write_text(
            f"// {node_tag} provenance leak\n"
            "const s = `a ${/* " + "R-042" + " */ 1}`;\n"
            "export const y = s;\n",
            encoding="utf-8",
        )
        for label in ("untracked", "tracked"):
            if label == "tracked":
                subprocess.run(
                    ["git", "-C", str(root), "add", "plugins/demo/web/src/bad.ts"],
                    check=True,
                )
            counts_bad, hits_bad = scan_repo(root)
            violations, _ = check_against_baseline(
                counts_bad, hits_bad, load_baseline(baseline_path)
            )
            if not violations or counts_bad.get("plugins/demo/web/src/bad.ts", 0) != 2:
                print(
                    f"SELF-TEST FAIL: expected 2 hits for {label} bad.ts, got {counts_bad} ({violations})",
                    file=sys.stderr,
                )
                return 1

        py_bad = root / "tools" / "bad_extra.py"
        py_bad.write_text(
            '"""Docstring citing ADR-0099."""\n'
            "# P1-B1 package tag\n"
            "# AP-42 ticket tag\n"
            "# WB-K1 workbench ticket\n"
            "# Slice 1.3 phase tag\n"
            "# fixes #123\n"
            "# Split out of old_module.py\n"
            "x = 1\n",
            encoding="utf-8",
        )
        counts_extra, hits_extra = scan_repo(root, only_files={"tools/bad_extra.py"})
        if counts_extra.get("tools/bad_extra.py", 0) != 7:
            print(
                f"SELF-TEST FAIL: expected 7 hits on bad_extra.py, got {counts_extra} ({hits_extra})",
                file=sys.stderr,
            )
            return 1

        css_bad = root / "plugins" / "demo" / "web" / "src" / "bad.css"
        css_bad.write_text(f"/* {node_tag} */\n", encoding="utf-8")
        counts_css, _ = scan_repo(root, only_files={"plugins/demo/web/src/bad.css"})
        if counts_css.get("plugins/demo/web/src/bad.css", 0) != 1:
            print(
                f"SELF-TEST FAIL: expected 1 hit on bad.css, got {counts_css}",
                file=sys.stderr,
            )
            return 1

        sh_bad = root / "tools" / "bad.sh"
        sh_bad.write_text(f"#!/usr/bin/env bash\n# {node_tag}\n", encoding="utf-8")
        counts_sh, _ = scan_repo(root, only_files={"tools/bad.sh"})
        if counts_sh.get("tools/bad.sh", 0) != 1:
            print(
                f"SELF-TEST FAIL: expected 1 hit on bad.sh, got {counts_sh}",
                file=sys.stderr,
            )
            return 1

        # Verify ratchet refuses to raise an existing count.
        save_baseline(baseline_path, {"tools/bad.sh": 1})
        viols_raise, _ = check_against_baseline(
            {"tools/bad.sh": 2},
            [Hit(path="tools/bad.sh", line=2, categories=("node_id",), text=node_tag)],
            load_baseline(baseline_path),
        )
        if not viols_raise:
            print("SELF-TEST FAIL: expected ratchet regression to fail", file=sys.stderr)
            return 1

    print("CODE_COMMENT_PROVENANCE_SELF_TEST: OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Code comment provenance ratchet gate (pure Python stdlib)."
    )
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--baseline", type=Path, default=None)
    parser.add_argument(
        "--changed-base", default=None, help="Only check files changed vs git ref"
    )
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="Bootstrap or tighten baseline (never raises existing counts)",
    )
    parser.add_argument(
        "--tighten", action="store_true", help="Alias for --update-baseline"
    )
    parser.add_argument(
        "--fail-on-loose",
        action="store_true",
        help="Fail when measured counts are strictly below the committed baseline",
    )
    parser.add_argument(
        "--list-hits", action="store_true", help="Print every hit line and exit 0"
    )
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)

    if args.self_test:
        return run_self_test()

    root = args.root.resolve()
    baseline_path = args.baseline.resolve() if args.baseline else (root / BASELINE_REL)
    only_files = (
        _changed_files_from_git(root, args.changed_base) if args.changed_base else None
    )
    counts, hits = scan_repo(root, only_files=only_files)

    if args.list_hits:
        for hit in hits:
            print(f"{hit.path}:{hit.line} [{','.join(hit.categories)}] {hit.text}")
        print(f"TOTAL_HITS={len(hits)} TOTAL_FILES={len(counts)}")
        return 0

    baseline = load_baseline(baseline_path)
    if args.update_baseline or args.tighten:
        if not baseline_path.is_file():
            save_baseline(baseline_path, counts)
            print(
                f"Bootstrapped baseline: {baseline_path} "
                f"(hits={sum(counts.values())}, files={len(counts)})"
            )
            return 0
        if args.changed_base:
            new_baseline = dict(baseline)
            for rel in only_files or ():
                actual = counts.get(rel, 0)
                allowed = baseline.get(rel, 0)
                if actual > allowed:
                    print(
                        f"FAIL: cannot raise {rel}: {actual} > {allowed}",
                        file=sys.stderr,
                    )
                    return 1
                if actual == 0:
                    new_baseline.pop(rel, None)
                else:
                    new_baseline[rel] = actual
            save_baseline(baseline_path, new_baseline)
            print(f"Tightened baseline for changed files: {baseline_path}")
            return 0
        violations, _ = check_against_baseline(counts, hits, baseline)
        if violations:
            for v in violations[:20]:
                print(f"FAIL: {v}", file=sys.stderr)
            return 1
        save_baseline(baseline_path, counts)
        print(
            f"Tightened baseline: {baseline_path} "
            f"(hits={sum(counts.values())}, files={len(counts)})"
        )
        return 0

    if not baseline_path.is_file():
        print(f"FAIL: missing baseline {baseline_path}", file=sys.stderr)
        return 1

    violations, notes = check_against_baseline(
        counts, hits, baseline, scoped_files=only_files
    )
    for note in notes:
        print(f"NOTE: {note}")
    if args.fail_on_loose and notes:
        violations.extend(notes)
    if violations:
        for v in violations[:30]:
            print(f"FAIL: {v}", file=sys.stderr)
        if len(violations) > 30:
            print(f"... and {len(violations) - 30} more", file=sys.stderr)
        return 1

    print(
        f"CODE_COMMENT_PROVENANCE: OK "
        f"(checked={len(only_files) if only_files is not None else 'all'}, "
        f"hits={sum(counts.values())}, files={len(counts)})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
