"""Open pins: one JSON file per viewer process, named by a small id."""
import json
import os
import signal
import time
from pathlib import Path


def state_dir():
    base = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/imgpin-{os.getuid()}"
    path = Path(base) / "imgpin"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _is_viewer(pid):
    """Guards against pid reuse: never signal a process that is not ours."""
    try:
        return b"imgpin.viewer" in Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False


def pins():
    """{id: record} of live pins; records left by dead viewers are removed."""
    live = {}
    for file in state_dir().glob("*.json"):
        try:
            record = json.loads(file.read_text())
            pin_id = int(file.stem)
        except (OSError, ValueError):
            continue
        if _is_viewer(record["pid"]):
            live[pin_id] = record
        else:
            file.unlink(missing_ok=True)
    return dict(sorted(live.items()))


def _write(file, record):
    tmp = file.with_suffix(f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(record))
    return tmp


def register(record):
    """Store under the smallest free id. link() makes claiming the id atomic."""
    pins()      # drop stale records first
    pin_id = 1
    while True:
        file = state_dir() / f"{pin_id}.json"
        tmp = _write(file, record)
        try:
            os.link(tmp, file)
            return pin_id
        except FileExistsError:
            pin_id += 1
        finally:
            tmp.unlink()


def update(pin_id, record):
    file = state_dir() / f"{pin_id}.json"
    os.replace(_write(file, record), file)


def unregister(pin_id):
    (state_dir() / f"{pin_id}.json").unlink(missing_ok=True)


def close(pin_id, record, timeout=3):
    pid = record["pid"]
    if _is_viewer(pid):
        os.kill(pid, signal.SIGTERM)
        end = time.monotonic() + timeout
        while _is_viewer(pid):
            if time.monotonic() > end:
                return False
            time.sleep(0.02)
    unregister(pin_id)
    return True
