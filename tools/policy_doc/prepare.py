"""Build the small BSD Word 97 reader for Windows server packages (build machine only)."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import os
import shutil
import subprocess
from urllib.request import urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "build/policy-doc-legacy"
DEST = ROOT / "build/server-package-deps/jimi_word_converter"
REV = "90d05a6589706cf177a245fcb74e9cba4b6264ae"
SOURCE = ("https://codeload.github.com/EvolutionJobs/b2xtranslator/zip/" + REV,
          "ca4a8066290565480e8ed5c04393c7976786102a21f884d3dc0b0062cdb9dc1b")
ROSLYN = ("https://api.nuget.org/v3-flatcontainer/microsoft.net.compilers/3.11.0/"
          "microsoft.net.compilers.3.11.0.nupkg",
          "e4a540a9cb41d15e6e1cc05fa2cadb847454df9ebe49d683cded2780506ef880")


def unpack(name, pin, target, offline):
    archive = WORK / name
    if not archive.is_file():
        if offline:
            raise ValueError(f"Missing build input {archive}")
        with urlopen(pin[0], timeout=60) as response, archive.open("wb") as out:
            shutil.copyfileobj(response, out)
    with archive.open("rb") as inp:
        if hashlib.file_digest(inp, "sha256").hexdigest() != pin[1]:
            raise ValueError(f"Incorrect SHA-256 for {archive}")
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    WORK.mkdir(exist_ok=True, parents=True)
    unpack("source.zip", SOURCE, WORK, args.offline)
    unpack("roslyn.nupkg", ROSLYN, WORK / "roslyn", args.offline)
    src = WORK / ("b2xtranslator-" + REV)
    # Published policies are static. A DOC chart/object can carry both a picture
    # and an entire editable OLE payload. Keep only the stored picture; the
    # upstream OLE writer can also crash on producer-specific object streams.
    mapping = src / "Doc/WordprocessingMLMapping/DocumentMapping.cs"
    original = mapping.read_text("utf-8-sig")
    start = original.index("                            if (cpFieldSep < cpFieldEnd)")
    end = original.index("                            }", start) + len("                            }")
    if "ole.Convert(new OleObjectMapping(" not in original[start:end]:
        raise ValueError("Review the static OLE preview patch for this revision")
    original = original[:start] + original[end:]
    original = original.replace('this._writer.WriteStartElement("w", "object", OpenXmlNamespaces.WordprocessingML);',
                                'this._writer.WriteStartElement("w", "pict", OpenXmlNamespaces.WordprocessingML);')
    mapping.write_text(original, encoding="utf-8-sig")
    picture = src / "Doc/WordprocessingMLMapping/VMLPictureMapping.cs"
    before = 'CreateElement("v", "imageData", OpenXmlNamespaces.VectorML)'
    content = picture.read_text("utf-8-sig")
    if content.count(before) != 1:
        raise ValueError("Review the VML image element for this revision")
    picture.write_text(content.replace(before, before.replace("imageData", "imagedata")), encoding="utf-8-sig")
    compiler = WORK / "roslyn/tools/csc.exe"
    # Compiler is build-only. Deploy the managed helper compiled against the
    # Windows .NET Framework, without taking a second .NET runtime to the VPS.
    framework = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319"
    references = ("mscorlib", "System", "System.Core", "System.Xml", "System.Drawing",
                  "System.IO.Compression", "System.Xml.Linq")
    source_files = sorted(path for folder in ("Common", "Doc") for path in (src / folder).rglob("*.cs"))
    source_files.append(Path(__file__).with_name("Program.cs"))
    options = ["/nologo", "/nostdlib+", "/optimize+", "/deterministic", "/target:exe",
               "/platform:anycpu", "/main:LegacyPolicyConverter", f'/out:"{WORK / "doc2x.exe"}"']
    options.extend(f'/r:"{framework / (name + ".dll")}"' for name in references)
    options.extend(f'"{path}"' for path in source_files)
    response = WORK / "sources.rsp"
    response.write_text("\n".join(options), encoding="utf-8-sig")
    subprocess.run([compiler, "/noconfig", "@" + str(response)], check=True)
    DEST.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(WORK / "doc2x.exe", DEST / "doc2x.exe")
    shutil.copyfile(src / "LICENSE", DEST / "LICENSE.txt")
    shutil.copyfile(Path(__file__).with_name("NOTICE.txt"), DEST / "NOTICE.txt")
    print("Prepared the bundled Word 97 reader:", DEST)


if __name__ == "__main__":
    main()
