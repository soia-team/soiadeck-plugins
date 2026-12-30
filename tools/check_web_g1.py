#!/usr/bin/env python3
"""G1 web plugin gate: static contracts, lock/build-info parity, and tsc --noEmit."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from check_ui_ratchet import BASELINE_PATH, evaluate_ratchet, scan_repo_web
from verify_repo import _check_web_host_packages
from web_bundle import RELEASED_BUILD_INFO, WEB_DIST_FILES, read_lock_doc, source_digest

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_LOCALES = ("zh-CN", "zh-TW", "en-US", "ja-JP", "de-DE")
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
FORBIDDEN_WEB_PATTERNS = (
    ("window.parent.postMessage", re.compile(r"\bwindow\.parent\.postMessage\s*\(")),
    ("external CDN URL", re.compile(r"https?://(?:cdn\.|unpkg\.com|esm\.sh|cdn\.jsdelivr\.net)", re.IGNORECASE)),
)
STANDALONE_AMBIENT_DTS = """\
declare namespace React {
  export type ReactNode = any;
  export interface ReactElement {
    readonly type?: any;
    readonly props?: any;
    readonly key?: any;
  }
  export type CSSProperties = Record<string, any>;
  export type ComponentType<P = any> = (props: P) => any;
  export type ComponentProps<T = any> = Record<string, any>;
  export type SVGProps<T = any> = Record<string, any>;
  export type HTMLAttributes<T = any> = Record<string, any>;
  export type MouseEvent<T = Element> = any;
  export type KeyboardEvent<T = Element> = any;
  export type PointerEvent<T = Element> = any;
  export type ChangeEvent<T = Element> = any;
  export type FormEvent<T = Element> = any;
  export type FocusEvent<T = Element> = any;
  export type RefObject<T> = { current: T | null };
  export type MutableRefObject<T> = { current: T };
  export type Dispatch<A> = (value: A) => void;
  export type SetStateAction<S> = S | ((prevState: S) => S);
}
declare module "react" {
  export type ReactNode = any;
  export type ReactElement = React.ReactElement;
  export type CSSProperties = Record<string, any>;
  export type ComponentType<P = any> = (props: P) => any;
  export type ComponentProps<T = any> = Record<string, any>;
  export type SVGProps<T = any> = Record<string, any>;
  export type HTMLAttributes<T = any> = Record<string, any>;
  export type MouseEvent<T = Element> = any;
  export type KeyboardEvent<T = Element> = any;
  export type PointerEvent<T = Element> = any;
  export type ChangeEvent<T = Element> = any;
  export type FormEvent<T = Element> = any;
  export type FocusEvent<T = Element> = any;
  export type RefObject<T> = { current: T | null };
  export type MutableRefObject<T> = { current: T };
  export function useState<T>(initial: T | (() => T)): [T, (next: T | ((prev: T) => T)) => void];
  export function useState<T = undefined>(): [T | undefined, (next: T | undefined | ((prev: T | undefined) => T | undefined)) => void];
  export function useEffect(effect: () => void | (() => void), deps?: readonly unknown[]): void;
  export function useLayoutEffect(effect: () => void | (() => void), deps?: readonly unknown[]): void;
  export function useCallback<T extends (...args: any[]) => any>(fn: T, deps: readonly unknown[]): T;
  export function useMemo<T>(factory: () => T, deps: readonly unknown[]): T;
  export function useRef<T>(initial: T): { current: T };
  export function useRef<T>(initial: T | null): { current: T | null };
  export function useRef<T = undefined>(): { current: T | undefined };
  export function createContext<T>(defaultValue: T): any;
  export function useContext<T>(context: any): T;
  export function useId(): string;
  export function useSyncExternalStore<T>(subscribe: (cb: () => void) => () => void, getSnapshot: () => T, getServerSnapshot?: () => T): T;
  export const Fragment: any;
  export default React;
}
declare module "react/jsx-runtime" {
  export const jsx: any;
  export const jsxs: any;
  export const Fragment: any;
  export namespace JSX {
    type Element = React.ReactElement;
    interface IntrinsicAttributes {
      key?: any;
    }
    interface IntrinsicElements {
      [elemName: string]: {
        [key: `on${string}`]: ((...args: any[]) => any) | undefined;
        [key: string]: any;
      };
    }
  }
}
declare module "@stylexjs/stylex" {
  export type StyleXStyles = any;
  export type CompiledStyles = any;
  export function create<T extends Record<string, any>>(styles: T): T;
  export function props(...styles: any[]): Record<string, any>;
  export function keyframes(frames: Record<string, any>): string;
  const stylex: { create: typeof create; props: typeof props; keyframes: typeof keyframes };
  export default stylex;
}
declare module "vite/client";
declare namespace JSX {
  type Element = React.ReactElement;
  interface IntrinsicAttributes {
    key?: any;
  }
  interface IntrinsicElements {
    [elemName: string]: {
      [key: `on${string}`]: ((...args: any[]) => any) | undefined;
      [key: string]: any;
    };
  }
}
"""
HOST_IMPORT_DECL_RE = re.compile(
    r"""import\s+(?:type\s+)?\{([^}]*)\}\s+from\s+["'](@soiadeck/[^"']+)["']""",
    re.DOTALL,
)


def _generate_host_module_stubs(staged_src: Path) -> str:
    """Emit typed+callable ambient stubs for every @soiadeck/* symbol imported by the plugin."""
    by_mod: dict[str, set[str]] = {}
    all_chunks: list[str] = []
    for src_file in sorted(staged_src.rglob("*")):
        if not src_file.is_file() or src_file.suffix not in {".ts", ".tsx"}:
            continue
        text = src_file.read_text(encoding="utf-8")
        all_chunks.append(text)
        for match in HOST_IMPORT_DECL_RE.finditer(text):
            raw_specifiers, mod_name = match.group(1), match.group(2)
            bucket = by_mod.setdefault(mod_name, set())
            for part in raw_specifiers.split(","):
                item = part.strip()
                if not item:
                    continue
                if item.startswith("type "):
                    item = item[5:].strip()
                name = item.split(" as ", 1)[0].strip()
                if re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", name):
                    bucket.add(name)
    all_text = "\n".join(all_chunks)

    lines = [
        "type __G1UiProps = {",
        "  [key: `on${string}`]: ((...args: any[]) => any) | null | undefined;",
        "  fmt?: (...args: any[]) => any;",
        "  [key: string]: any;",
        "};",
        "type __G1UiComponent = {",
        "  (props: __G1UiProps): React.ReactElement;",
        "  [key: string]: any;",
        "};",
        "type __G1HostCallable = {",
        "  <T = any, U = any, V = any>(...args: any[]): any;",
        "  new <T = any, U = any, V = any>(...args: any[]): any;",
        "  [key: string]: any;",
        "};",
    ]
    for mod_name in sorted(by_mod):
        lines.append(f'declare module "{mod_name}" {{')
        if mod_name == "@soiadeck/plugin-api-ts":
            lines.extend(
                [
                    "  export interface PluginRouteView {",
                    '    readonly space: "desk" | "works";',
                    "    readonly page: string;",
                    "    readonly sub?: string;",
                    "    readonly arg?: string;",
                    "  }",
                    "  export interface PluginNavigationTarget {",
                    '    readonly space?: "desk" | "works";',
                    "    readonly page: string;",
                    "    readonly sub?: string;",
                    "    readonly arg?: string;",
                    "  }",
                    "  export interface PluginCacheFacade {",
                    "    readonly read: <T = any>(key: any) => Promise<{ status: 'hit' | 'miss'; value?: T }>;",
                    "    readonly peek?: <T = any>(key: any) => { status: 'hit' | 'miss'; value?: T };",
                    "    readonly load: <T = any>(request: { key: any; path: string; query?: Record<string, any> }) => Promise<T>;",
                    "    readonly write: (key: any, value: any) => Promise<void>;",
                    "    readonly invalidate: (keyPrefix?: any) => Promise<void>;",
                    "  }",
                    "  export interface PluginHostContext {",
                    "    readonly cache: PluginCacheFacade;",
                    "    readonly [key: string]: any;",
                    "  }",
                    "  export interface PluginRouteProps {",
                    "    readonly pluginId: string;",
                    "    readonly view: PluginRouteView;",
                    "    readonly navigate: (target: PluginNavigationTarget, options?: any) => void;",
                    "    readonly go: (page: string, sub?: string, arg?: string) => void;",
                    "    readonly host: PluginHostContext;",
                    "  }",
                ]
            )
            skip = {
                "PluginRouteView",
                "PluginNavigationTarget",
                "PluginCacheFacade",
                "PluginHostContext",
                "PluginRouteProps",
            }
        elif mod_name == "@soiadeck/client-sdk-ts":
            lines.extend(
                [
                    "  export class ApiError extends Error {",
                    "    readonly status?: number;",
                    "    readonly code?: string;",
                    "    readonly details?: any;",
                    "    readonly [key: string]: any;",
                    "    constructor(...args: any[]);",
                    "  }",
                ]
            )
            skip = {"ApiError"}
        elif mod_name == "@soiadeck/client-sdk-ts/types":
            lines.extend(
                [
                    "  export interface RouterBindings {",
                    "    readonly rows: readonly any[];",
                    "    readonly scan_ports: readonly number[];",
                    "    readonly [key: string]: any;",
                    "  }",
                    "  export interface RouterInfo {",
                    "    readonly bindings?: RouterBindings;",
                    "    readonly upstreams: { readonly alive: Record<string, readonly string[]>; readonly scan_ports: readonly number[]; readonly [key: string]: any };",
                    "    readonly [key: string]: any;",
                    "  }",
                ]
            )
            skip = {"RouterBindings", "RouterInfo"}
        elif mod_name == "@soiadeck/cache-core-ts":
            lines.extend(
                [
                    "  export interface Store<T = any> {",
                    "    readonly getSnapshot: () => T;",
                    "    readonly [key: string]: any;",
                    "  }",
                    "  export function createStore<T = any>(...args: any[]): Store<T>;",
                    "  export function useStore<T = any>(store: Store<T>, ...args: any[]): T;",
                    "  export function createLatestRequest<T = any>(...args: any[]): { readonly run: (fn: (...a: any[]) => any, onOutcome?: (outcome: any) => void) => any; readonly cancel: () => void; readonly [key: string]: any };",
                ]
            )
            skip = {"Store", "createStore", "useStore", "createLatestRequest"}
        else:
            skip = set()
        for sym in sorted(by_mod[mod_name]):
            if sym in skip:
                continue
            lines.append(f"  export type {sym}<T = any, U = any, V = any> = any;")
            if mod_name == "@soiadeck/ui-system-ts" and sym[0].isupper():
                lines.append(f"  export const {sym}: __G1UiComponent;")
            elif re.search(rf"\b{re.escape(sym)}\s*<", all_text):
                lines.append(f"  export const {sym}: __G1HostCallable;")
            else:
                lines.append(f"  export const {sym}: any;")
        lines.append("  const _default: any;")
        lines.append("  export default _default;")
        lines.append("}")
    lines.append('declare module "@soiadeck/*";')
    return "\n".join(lines) + "\n"


def discover_web_plugins(repo_root: Path) -> list[Path]:
    plugins_dir = repo_root / "plugins"
    if not plugins_dir.is_dir():
        return []
    return [
        child
        for child in sorted(plugins_dir.iterdir())
        if child.is_dir() and (child / "web" / "src" / "index.ts").is_file()
    ]


def check_plugin_g1_static(plugin_dir: Path, errors: list[str]) -> None:
    label = f"plugins/{plugin_dir.name}"
    web_dir = plugin_dir / "web"
    for rel in ("tsconfig.json", "src/index.ts"):
        path = web_dir / rel
        if not path.is_file():
            errors.append(f"{label} missing web/{rel}")
        elif path.suffix == ".json":
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                errors.append(f"{label} invalid JSON in web/{rel}: {exc}")
    pkg_json = web_dir / "package.json"
    if pkg_json.is_file():
        try:
            json.loads(pkg_json.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"{label} invalid JSON in web/package.json: {exc}")

    try:
        lock = read_lock_doc(plugin_dir)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        errors.append(f"{label} {exc}")
        lock = None

    info_path = web_dir / RELEASED_BUILD_INFO
    if not info_path.is_file():
        errors.append(f"{label} missing web/{RELEASED_BUILD_INFO}")
    else:
        try:
            info = json.loads(info_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"{label} invalid web/{RELEASED_BUILD_INFO}: {exc}")
        else:
            files = info.get("files")
            if not isinstance(files, dict) or set(files) != set(WEB_DIST_FILES):
                errors.append(f"{label} web/{RELEASED_BUILD_INFO} files mismatch")
            else:
                for fname, digest in files.items():
                    if not isinstance(digest, str) or not SHA256_HEX_RE.fullmatch(digest):
                        errors.append(f"{label} web/{RELEASED_BUILD_INFO} invalid sha256 for {fname}")
            if info.get("source_digest") != source_digest(plugin_dir):
                errors.append(
                    f"{label} web/{RELEASED_BUILD_INFO} source_digest is stale; rebuild web/dist and sync"
                )
            if lock is not None:
                if info.get("host_commit") != lock.get("host_commit"):
                    errors.append(f"{label} web/{RELEASED_BUILD_INFO} host_commit differs from host-sdk.lock.json")
                if "sdk_digest" in lock and info.get("sdk_digest") != lock.get("sdk_digest"):
                    errors.append(f"{label} web/{RELEASED_BUILD_INFO} sdk_digest differs from host-sdk.lock.json")

    _check_web_host_packages(plugin_dir, errors)

    for src_file in sorted((web_dir / "src").rglob("*")):
        if not src_file.is_file() or src_file.suffix.lower() not in {".ts", ".tsx", ".js", ".jsx", ".mjs"}:
            continue
        if "generated" in src_file.relative_to(web_dir / "src").parts:
            continue
        text = src_file.read_text(encoding="utf-8")
        rel = src_file.relative_to(plugin_dir).as_posix()
        for desc, pattern in FORBIDDEN_WEB_PATTERNS:
            if pattern.search(text):
                errors.append(f"{label} {rel} contains forbidden {desc}")

    i18n_dir = web_dir / "src" / "i18n"
    for stem in ("messages", "error-messages"):
        ref_path = i18n_dir / f"{stem}.en-US.json"
        if not ref_path.is_file():
            continue
        ref_doc = json.loads(ref_path.read_text(encoding="utf-8"))
        ref_keys = set((ref_doc.get("messages") or {}).keys())
        for locale in WEB_LOCALES:
            loc_path = i18n_dir / f"{stem}.{locale}.json"
            if not loc_path.is_file():
                errors.append(f"{label} missing web i18n catalog {loc_path.relative_to(plugin_dir).as_posix()}")
                continue
            loc_doc = json.loads(loc_path.read_text(encoding="utf-8"))
            loc_keys = set((loc_doc.get("messages") or {}).keys())
            if loc_keys != ref_keys:
                errors.append(f"{label} web i18n key mismatch in {loc_path.name}")


def _write_i18n_generated_stubs(staged_web: Path) -> None:
    i18n_dir = staged_web / "src" / "i18n"
    if not (i18n_dir / "index.ts").is_file():
        return
    gen_dir = i18n_dir / "generated"
    gen_dir.mkdir(parents=True, exist_ok=True)
    # Inspect messages.en-US.json / error-messages.en-US.json to generate matching typed stubs.
    msg_file = i18n_dir / "messages.en-US.json"
    keys: list[str] = []
    if msg_file.is_file():
        doc = json.loads(msg_file.read_text(encoding="utf-8"))
        msgs = doc.get("messages")
        if isinstance(msgs, dict):
            keys = sorted(str(k) for k in msgs)
    key_union = " | ".join(json.dumps(k) for k in keys) if keys else "string"
    (gen_dir / "messages.ts").write_text(
        f"export type MessageKey = {key_union};\n"
        "export type MessageArgs = Record<string, string | number>;\n"
        "export const messages: Record<string, Record<string, string>> = {};\n",
        encoding="utf-8",
    )
    (gen_dir / "lazy-messages.ts").write_text(
        "export const MESSAGES: any = {};\n"
        "export async function loadLocaleMessages(_locale: string): Promise<void> {}\n",
        encoding="utf-8",
    )
    (gen_dir / "error-messages.ts").write_text(
        "export const errorMessages: ReadonlyArray<{ readonly key: string; readonly messages: Record<string, string> }> = [];\n",
        encoding="utf-8",
    )


def run_standalone_tsc(plugin_dirs: list[Path], tsc_bin: str, errors: list[str]) -> None:
    with tempfile.TemporaryDirectory(prefix="sd-web-g1-tsc-") as tmp:
        stage_root = Path(tmp)
        for plugin_dir in plugin_dirs:
            staged_web = stage_root / plugin_dir.name / "web"
            shutil.copytree(
                plugin_dir / "web" / "src",
                staged_web / "src",
                ignore=shutil.ignore_patterns("generated"),
            )
            _write_i18n_generated_stubs(staged_web)
            ambient = STANDALONE_AMBIENT_DTS + "\n" + _generate_host_module_stubs(staged_web / "src")
            (staged_web / "src" / "__g1_ambient.d.ts").write_text(ambient, encoding="utf-8")
            tsconfig = json.loads((plugin_dir / "web" / "tsconfig.json").read_text(encoding="utf-8"))
            opts = dict(tsconfig.get("compilerOptions") or {})
            # Standalone CI checks all plugin source files under strict mode with ambient host stubs.
            opts["types"] = []
            opts["noEmit"] = True
            opts["skipLibCheck"] = True
            tsconfig["compilerOptions"] = opts
            (staged_web / "tsconfig.json").write_text(json.dumps(tsconfig, indent=2) + "\n", encoding="utf-8")
            done = subprocess.run(
                [tsc_bin, "-p", str(staged_web / "tsconfig.json"), "--noEmit"],
                capture_output=True,
                text=True,
                check=False,
            )
            if done.returncode != 0:
                detail = (done.stdout + "\n" + done.stderr).strip()
                errors.append(f"plugins/{plugin_dir.name} tsc --noEmit failed:\n{detail}")
            else:
                print(f"WEB_G1_TSC_OK: {plugin_dir.name}")


def run_host_tsc(plugin_dirs: list[Path], host_repo: Path, errors: list[str]) -> None:
    tsc_bin = host_repo / "apps" / "web" / "node_modules" / ".bin" / "tsc"
    stage_script = host_repo / "packages" / "ts" / "soiadeck-plugin-ui-runtime-ts" / "bundler" / "stage_messages.py"
    if not tsc_bin.is_file() or not stage_script.is_file():
        errors.append("--host-repo missing apps/web/node_modules/.bin/tsc or stage_messages.py")
        return
    venv_py = host_repo / ".venv-soiadeck" / "bin" / "python3"
    py_bin = str(venv_py) if venv_py.is_file() else sys.executable
    with tempfile.TemporaryDirectory(prefix="sd-web-g1-host-tsc-") as tmp:
        stage_root = Path(tmp)
        for plugin_dir in plugin_dirs:
            stage = stage_root / plugin_dir.name
            staged_web = stage / "plugins" / plugin_dir.name / "web"
            staged_web.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(
                plugin_dir / "web" / "src",
                staged_web / "src",
                ignore=shutil.ignore_patterns("generated"),
            )
            shutil.copy2(plugin_dir / "web" / "tsconfig.json", staged_web / "tsconfig.json")
            (staged_web / "node_modules").symlink_to(host_repo / "apps" / "web" / "node_modules")
            staged = subprocess.run(
                [py_bin, str(stage_script), str(host_repo), str(stage), plugin_dir.name],
                capture_output=True,
                text=True,
                check=False,
            )
            if staged.returncode != 0:
                errors.append(f"plugins/{plugin_dir.name} stage_messages failed: {staged.stderr or staged.stdout}")
                continue
            done = subprocess.run(
                [str(tsc_bin), "-p", str(staged_web / "tsconfig.json"), "--noEmit"],
                capture_output=True,
                text=True,
                check=False,
            )
            if done.returncode != 0:
                detail = (done.stdout + "\n" + done.stderr).strip()
                errors.append(f"plugins/{plugin_dir.name} host tsc --noEmit failed:\n{detail}")
            else:
                print(f"WEB_G1_HOST_TSC_OK: {plugin_dir.name}")


def run_self_test() -> None:
    with tempfile.TemporaryDirectory(prefix="sd-web-g1-test-") as tmp:
        root = Path(tmp)
        pdir = root / "plugins" / "demo"
        (pdir / "web" / "src").mkdir(parents=True)
        (pdir / "web" / "src" / "index.ts").write_text(
            'window.parent.postMessage("hi", "*");\nexport const x = "https://unpkg.com/pkg";\n',
            encoding="utf-8",
        )
        (pdir / "web" / "tsconfig.json").write_text('{"compilerOptions": {"strict": true}}\n', encoding="utf-8")
        (pdir / "web" / "package.json").write_text('{"name": "demo"}\n', encoding="utf-8")
        (pdir / "web" / "host-sdk.lock.json").write_text(
            json.dumps({"schema": "soiadeck.plugin-host-sdk-lock/v1", "host_commit": "a" * 40}) + "\n",
            encoding="utf-8",
        )
        errors: list[str] = []
        check_plugin_g1_static(pdir, errors)
        assert any("released-build-info.json" in err for err in errors), errors
        assert any("window.parent.postMessage" in err for err in errors), errors
        assert any("external CDN URL" in err for err in errors), errors
    print("WEB_G1_SELF_TEST: OK")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Enforce G1 static contracts and tsc --noEmit for plugin web UIs.")
    parser.add_argument("--host-repo", type=Path, help="Optional SoiaDeck host repo checkout for full host-typed tsc")
    parser.add_argument("--tsc-bin", type=str, help="Explicit path to tsc executable for standalone --noEmit check")
    parser.add_argument("--skip-tsc", action="store_true", help="Skip tsc --noEmit (run static G1 checks only)")
    parser.add_argument("--self-test", action="store_true", help="Run built-in self-tests")
    args = parser.parse_args(argv)

    if args.self_test:
        run_self_test()
        return 0

    plugin_dirs = discover_web_plugins(REPO_ROOT)
    if not plugin_dirs:
        print("ERROR: no web plugins found", file=sys.stderr)
        return 1

    errors: list[str] = []
    # Enforce tightened UI ratchet baseline (no regressions and no loose slack).
    baseline_doc = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    ratchet_errs, ratchet_notes = evaluate_ratchet(scan_repo_web(REPO_ROOT), baseline_doc.get("plugins", {}))
    errors.extend(ratchet_errs)
    errors.extend(ratchet_notes)

    for plugin_dir in plugin_dirs:
        check_plugin_g1_static(plugin_dir, errors)

    if not args.skip_tsc:
        if args.host_repo is not None:
            run_host_tsc(plugin_dirs, args.host_repo.resolve(), errors)
        else:
            tsc_bin = args.tsc_bin or shutil.which("tsc")
            if not tsc_bin:
                errors.append("tsc executable not found; pass --tsc-bin, install typescript, or set --host-repo")
            else:
                run_standalone_tsc(plugin_dirs, tsc_bin, errors)

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print(f"WEB_G1: OK (plugins={len(plugin_dirs)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
