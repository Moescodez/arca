#!/usr/bin/env bash
# Install the Arca Command Portal VS Code launcher (zero dependencies).
#   bash tools/vscode-arca-portal/install.sh
# 1. Packs this folder into dist/arca-portal-0.1.0.vsix (python3 zipfile; records the repo path in repo.json inside it).
# 2. Installs it with the `code` CLI (PATH, or the VS Code app bundle). Without the CLI it symlinks this folder into
#    ~/.vscode/extensions instead.
# 3. Adds .vscode/tasks.json ("Arca Portal: start") if the repo has none. An existing tasks.json is never overwritten.
# Then reload VS Code (Cmd-Shift-P → "Developer: Reload Window").
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
VERSION="0.1.0"
VSIX="$HERE/dist/arca-portal-$VERSION.vsix"

mkdir -p "$HERE/dist"
python3 - "$HERE" "$REPO" "$VSIX" "$VERSION" <<'PY'
import json, sys, zipfile
here, repo, vsix, version = sys.argv[1:5]
manifest = f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">
  <Metadata>
    <Identity Language="en-US" Id="arca-portal" Version="{version}" Publisher="arca" />
    <DisplayName>Arca Command Portal</DisplayName>
    <Description xml:space="preserve">One-click launcher for the read-only Arca Command Portal.</Description>
    <Categories>Other</Categories>
    <GalleryFlags>Public</GalleryFlags>
    <Properties><Property Id="Microsoft.VisualStudio.Code.Engine" Value="^1.80.0" /></Properties>
  </Metadata>
  <Installation><InstallationTarget Id="Microsoft.VisualStudio.Code" /></Installation>
  <Dependencies />
  <Assets><Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true" /></Assets>
</PackageManifest>
"""
types = """<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension=".json" ContentType="application/json" /><Default Extension=".vsixmanifest" ContentType="text/xml" /><Default Extension=".js" ContentType="application/javascript" /><Default Extension=".svg" ContentType="image/svg+xml" /><Default Extension=".md" ContentType="text/markdown" /></Types>
"""
with zipfile.ZipFile(vsix, "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("extension.vsixmanifest", manifest)
    z.writestr("[Content_Types].xml", types)
    for f in ("package.json", "extension.js", "README.md", "media/arca.svg"):
        z.write(f"{here}/{f}", f"extension/{f}")
    z.writestr("extension/repo.json", json.dumps({"repo": repo}))
print(f"packed {vsix}")
PY

CODE="$(command -v code || true)"
for c in "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code" \
         "$HOME/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"; do
  [ -z "$CODE" ] && [ -x "$c" ] && CODE="$c"
done
if [ -n "$CODE" ]; then
  "$CODE" --install-extension "$VSIX" --force
else
  mkdir -p "$HOME/.vscode/extensions"
  ln -sfn "$HERE" "$HOME/.vscode/extensions/arca.arca-portal-$VERSION"
  echo "code CLI not found: linked $HERE into ~/.vscode/extensions"
fi

if [ ! -f "$REPO/.vscode/tasks.json" ]; then
  mkdir -p "$REPO/.vscode"
  cp "$HERE/tasks.json" "$REPO/.vscode/tasks.json"
  echo "added .vscode/tasks.json (task: Arca Portal: start)"
else
  echo ".vscode/tasks.json exists: left unchanged (copy the task from tools/vscode-arca-portal/tasks.json if wanted)"
fi
echo "Done. Reload VS Code (Cmd-Shift-P → Developer: Reload Window); then click 'Arca' in the status bar or the Arca icon in the Activity Bar."
