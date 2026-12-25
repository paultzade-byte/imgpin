"""Which file to show, and whether it has changed."""
from fnmatch import fnmatch
from pathlib import Path

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}


def newest(directory, patterns=()):
    """Most recently modified image in `directory` (not recursive), or None."""
    found = []
    for path in Path(directory).iterdir():
        if path.suffix.lower() not in IMAGE_SUFFIXES:
            continue
        if patterns and not any(fnmatch(path.name, p) for p in patterns):
            continue
        try:
            if path.is_file():
                found.append((path.stat().st_mtime_ns, str(path)))
        except OSError:      # vanished between listing and stat
            continue
    return Path(max(found)[1]) if found else None


def signature(path):
    """Changes whenever the file is rewritten or replaced by another one."""
    st = Path(path).stat()
    return str(path), st.st_mtime_ns, st.st_size, st.st_ino
