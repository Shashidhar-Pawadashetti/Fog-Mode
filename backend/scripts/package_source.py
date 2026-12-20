"""Zip the working copies of Git-tracked source files. Stage new source files first."""
import argparse
import os
from pathlib import Path
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile


EXCLUDED = {
    ".aws", ".aws-sam", ".cache", ".git", ".pytest_cache", ".venv", "__pycache__",
    "build", "dist", "node_modules", "samconfig.toml", "venv",
}


def source_files(root):
    tracked = subprocess.check_output(["git", "ls-files", "--cached", "-z"], cwd=root)
    for raw in tracked.split(b"\0"):
        if not raw:
            continue
        name = Path(os.fsdecode(raw))
        parts = [part.lower() for part in name.parts]
        if EXCLUDED.intersection(parts):
            continue
        if any(part.startswith(".env") and part != ".env.example" for part in parts):
            continue
        if name.suffix.lower() in {".key", ".local", ".log", ".pem", ".pyc", ".pyo", ".zip"}:
            continue
        path = root / name
        if path.resolve() == path and path.is_file():
            yield name


def package(root, output):
    root = root.resolve()
    files = list(source_files(root))
    with ZipFile(output, "x", compression=ZIP_DEFLATED) as archive:
        for name in files:
            archive.write(root / name, name.as_posix())
    return len(files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", type=Path, default=Path("fog-mode-source.zip"))
    args = parser.parse_args()
    count = package(Path(__file__).parents[2], args.output)
    print(f"Wrote {count} files to {args.output}")
