"""Stage only Pi documentation and native examples alongside the compiled program."""
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "bin" / "pi-docs"


def install(destination=DOCS):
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
