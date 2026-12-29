"""Build only from these three local sources. Requires neither npm nor a registry."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "extension"
PKG = json.loads((SOURCE / "package.json").read_text(encoding="utf-8"))
EXTENSION_ID = PKG["publisher"] + "." + PKG["name"]


def build(dest):
    manifest = f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">
<Metadata><Identity Language="en-US" Id="{PKG["name"]}" Version="{PKG["version"]}" Publisher="{PKG["publisher"]}"/>
<DisplayName>{PKG["displayName"]}</DisplayName><Description xml:space="preserve">{PKG["description"]}</Description>
<Categories>Other</Categories><Properties>
<Property Id="Microsoft.VisualStudio.Code.Engine" Value="{PKG["engines"]["vscode"]}"/>
<Property Id="Microsoft.VisualStudio.Code.ExtensionDependencies" Value=""/>
<Property Id="Microsoft.VisualStudio.Code.ExtensionPack" Value=""/>
<Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="ui"/></Properties></Metadata>
<Installation><InstallationTarget Id="Microsoft.VisualStudio.Code"/></Installation>
<Dependencies/><Assets><Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true"/></Assets></PackageManifest>"""
    types = """<?xml version="1.0" encoding="utf-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="json" ContentType="application/json"/><Default Extension="js" ContentType="application/javascript"/><Default Extension="vsixmanifest" ContentType="text/xml"/></Types>"""
    with ZipFile(dest, "w", ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("extension.vsixmanifest", manifest)
        for name in ("package.json", "extension.js", "dispatch.js"):
            z.write(SOURCE / name, "extension/" + name)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--uninstall", action="store_true")
    p.add_argument("--build-only", type=Path)
    args = p.parse_args()
    if args.build_only:
        return build(args.build_only)
    exe = shutil.which("code.cmd" if os.name == "nt" else "code")
    if not exe:
        p.error("Falta la CLI code de Visual Studio Code.")
    if args.uninstall:
        return subprocess.run([exe, "--uninstall-extension", EXTENSION_ID], check=True)
    with tempfile.TemporaryDirectory() as d:
        file = Path(d) / "codex-thread-bridge.vsix"
        build(file)
        subprocess.run([exe, "--install-extension", str(file)], check=True)


if __name__ == "__main__":
    main()
