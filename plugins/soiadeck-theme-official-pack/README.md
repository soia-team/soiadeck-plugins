# `soiadeck-theme-official-pack`

Official SoiaDeck theme and wallpaper pack plugin providing the Solstice Spruce (`冬至 · 云杉`) dual-mode preset and vector wallpaper scenes as pure UI contributions.

## Classification & Market Metadata

| Field | Current Value (`soiadeck-plugin.json`) |
|---|---|
| `plugin_id` | `soiadeck-theme-official-pack` |
| `version` | `0.1.1` |
| `kind` | `product` |
| `category` | `themes` |
| `trust_tier` | `verified-market` |
| `runtime` | `none` (pure UI contribution, no backend process) |
| `api_version` / `host_api` | `soiadeck.plugin/v2` / `>=0.18.0 <1.0.0` |
| `entrypoints` | `backend`: `""`; `web`: `""` |
| `storage.namespace` / `blob_classes` | `soiadeck-theme-official-pack` / `[]` |
| `display_name_key` | `plugins.theme_pack_official.title` |
| `description_key` | `plugins.theme_pack_official.description` |
| `display_name` | `zh-CN`: 官方外观主题与壁纸包; `en-US`: Official Theme & Wallpaper Pack |
| `summary` | `zh-CN`: 提供「冬至 · 云杉」双模式官方主题预设与矢量壁纸景图，纯界面贡献无后端进程。; `en-US`: Adds the Solstice Spruce dual-mode theme preset and vector wallpapers as pure UI contributions. |
| `contributions` | `soiadeck-theme-official-pack.theme.solstice` (`theme_pack`, `resource_id`: `soiadeck-theme-official-pack.official-solstice`) |
| Capabilities & interfaces | `provides`: `[]`; `required_platform_capabilities`: `[]`; `interfaces`: `[]`; `settings_schema`: empty object |
| Release status | `0.1.0` released in `registry.json`; `0.1.1` source update pending release signing |

## Theme Assets & Prerequisites

- No runtime dependencies, backend process, credentials, or external network access required.
- Theme asset directory: `themes/official-solstice/`
  - `soiadeck-theme.json` (`schema`: `soiadeck.theme-pack/v1`, `theme_id`: `official-solstice`, `version`: `0.1.0`, `modes`: `["light", "dark"]`, localized names/hints in `zh-CN`, `en-US`, `ja-JP`, `zh-TW`, `de-DE`)
  - `scene.svg` (light mode vector wallpaper)
  - `scene-dark.svg` (dark mode vector wallpaper)
  - `LICENSE`

## Security & Locale Notes

- Pure static asset contribution (`runtime: "none"`, `interfaces: []`).
- SVG wallpaper assets are checked by `tools/verify_repo.py` for zero `<script>`, `<foreignObject>`, `javascript:`, inline `on*=` handlers, or external URL references.
- Package manifest bundles five locale files (`zh-CN`, `zh-TW`, `en-US`, `ja-JP`, `de-DE`); legacy keys `plugins.theme_pack_official.*` remain intact as the current host compatibility contract.

## Usage & Lifecycle

1. **Install**: Extract the verified package archive (`soiadeck-theme-official-pack-<version>.zip`) into the isolated plugin directory; no subprocess or external runtime is started (`runtime: "none"`).
2. **Enable & Switch Theme**: When enabled, SoiaDeck loads the `theme_pack` contribution (`themes/official-solstice/soiadeck-theme.json`) and exposes the Solstice Spruce preset with both `light` (`scene.svg`) and `dark` (`scene-dark.svg`) wallpaper scenes in five locales.
3. **Disable & Uninstall**: Disabling detaches the theme preset contribution with no background process to stop. Removing the plugin directory leaves zero files, credentials, or state residue.

## Local Verification

```bash
python3 -m unittest discover -s plugins/soiadeck-theme-official-pack/tests -p "test_*.py" -v
python3 tools/build_package.py --plugin plugins/soiadeck-theme-official-pack --output-dir dist
```
