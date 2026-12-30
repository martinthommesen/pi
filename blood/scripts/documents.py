"""Stage only Pi documentation and native examples alongside the compiled program."""
import json
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "bin" / "pi-docs"


def roam_manual(destination):
    # Keep documentation and display metadata only. No reference plugin runs in the Blood distribution.
    original = ROOT.parent / "apps" / "roam"
    topics = ("pi-roam", "writing-plugins", "plugins", "recipes", "names", "testing", "data", "harness",
              "page", "apps", "ui-extension-points", "things", "sessions", "target-api")
    destination.mkdir(parents=True, exist_ok=True)
    for topic in topics:
        shutil.copyfile(original / "docs" / (topic + ".md"), destination / (topic + ".md"))
    shutil.copyfile(ROOT / "README.md", destination / "blood.md")
    for manifest in sorted((original / "plugins").glob("*/plugin.json")):
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if not re.fullmatch(r"pi\.[a-z0-9.-]+", data["name"]):
            raise ValueError(f"Unexpected Roam plugin name in {manifest}")
        folder = destination / "plugins" / data["name"]
        folder.mkdir(parents=True, exist_ok=True)
        item = {key: data[key] for key in ("name", "title", "description")}
        (folder / "guide.json").write_text(json.dumps(item), encoding="utf-8")
        readme = manifest.parent / "README.md"
        if readme.is_file():
            shutil.copyfile(readme, folder / "README.md")
        for doc in (manifest.parent / "docs").glob("*.md"):
            (folder / "docs").mkdir(exist_ok=True)
            shutil.copyfile(doc, folder / "docs" / doc.name)


def install(destination=DOCS):
    roam_manual(destination / "roam")
    pages = destination / "docs"
    samples = destination / "examples"
    pages.mkdir(parents=True, exist_ok=True)
    samples.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "README.md", destination / "README.md")
    for path in (ROOT.parent / "packages" / "coding-agent" / "docs").glob("*.md"):
        note = "> This page describes the reference Pi distribution. Check the packaged Blood README for supported features and build instructions.\n\n"
        (pages / path.name).write_text(note + path.read_text(encoding="utf-8"), encoding="utf-8")
    for path in (ROOT / "docs").glob("*.md"):
        shutil.copyfile(path, pages / path.name)
    for name in ("task_tests", "parks_tests", "hooks_tests"):
        shutil.copyfile(ROOT / "packages" / "harness" / f"{name}.blood", samples / f"{name}.blood")
    return destination


if __name__ == "__main__":
    print(install())
