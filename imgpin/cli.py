"""Command line: open, list and close pins."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import registry
from .source import newest

START_TIMEOUT = 15


class Error(Exception):
    pass


def _size(text):
    m = re.fullmatch(r"(\d+)x(\d+)", text)
    if not m or not int(m[1]) or not int(m[2]):
        raise argparse.ArgumentTypeError("expected WIDTHxHEIGHT, e.g. 700x800")
    return [int(m[1]), int(m[2])]


def _position(text):
    m = re.fullmatch(r"(\d+),(\d+)", text)
    if not m:
        raise argparse.ArgumentTypeError("expected X,Y, e.g. 800,800")
    return [int(m[1]), int(m[2])]


def open_parser():
    p = argparse.ArgumentParser(
        prog="imgpin",
        description="Pin an image to the desktop: above all windows, or below them (--bg).",
        epilog="Other commands: 'imgpin list', 'imgpin close ID... | --all'. "
               "In a pin: right click closes, left drag moves, Ctrl+C copies the image.")
    p.add_argument("image", nargs="?", help="image file")
    p.add_argument("--latest", metavar="DIR", help="show the newest image in DIR instead")
    p.add_argument("--match", metavar="GLOB", action="append", default=[],
                   help="with --latest: only these file names (repeatable)")
    p.add_argument("--watch", action="store_true",
                   help="reload when the file changes; with --latest, follow the newest file")
    p.add_argument("--bg", action="store_true", help="full screen, below all windows")
    p.add_argument("-w", "--workspace", type=int, metavar="N",
                   help="only on workspace N, counted from 1 (default: all)")
    how = p.add_mutually_exclusive_group()
    how.add_argument("--fit", dest="mode", action="store_const", const="fit",
                     help="with --bg: show the whole image, with margins")
    how.add_argument("--fill", dest="mode", action="store_const", const="fill",
                     help="with --bg: fill the screen, cropping the image "
                          "(default: fill if the proportions are close, else fit)")
    p.add_argument("--size", type=_size, metavar="WxH", help="largest size of a floating pin")
    p.add_argument("--at", type=_position, metavar="X,Y", help="position of a floating pin")
    return p


def _workspace_count():
    out = subprocess.run(["wmctrl", "-d"], capture_output=True, text=True)
    if out.returncode:
        raise Error("the window manager does not report its workspaces")
    return len(out.stdout.splitlines())


def build_spec(p, args):
    if bool(args.image) == bool(args.latest):
        p.error("give either an image or --latest DIR")
    if args.match and not args.latest:
        p.error("--match needs --latest")
    if args.mode and not args.bg:
        p.error("--fit and --fill need --bg")
    if args.bg and (args.size or args.at):
        p.error("--size and --at are for floating pins, not --bg")
    if not os.environ.get("DISPLAY"):
        raise Error("no X11 display (DISPLAY is not set)")
    if args.bg or args.workspace is not None:
        if not shutil.which("wmctrl"):
            raise Error("--bg and -w need wmctrl (e.g. sudo apt install wmctrl)")
    if args.workspace is not None:
        count = _workspace_count()
        if not 1 <= args.workspace <= count:
            raise Error(f"no workspace {args.workspace}: there are {count}")

    if args.latest:
        if not Path(args.latest).is_dir():
            raise Error(f"not a directory: {args.latest}")
        path = newest(args.latest, args.match)
        if path is None:
            raise Error(f"no matching images in {args.latest}")
    else:
        path = Path(args.image)
        if not path.is_file():
            raise Error(f"no such file: {path}")
    return {
        "path": str(path.absolute()),
        "latest": str(Path(args.latest).absolute()) if args.latest else None,
        "match": args.match, "watch": args.watch, "bg": args.bg,
        "workspace": args.workspace, "mode": args.mode or "auto",
        "size": args.size or [700, 800], "at": args.at or [800, 800],
    }


def start(spec):
    """Launch a detached viewer; return its id once the window is up."""
    # The viewer may outlive this directory and terminal, so it keeps neither.
    env = dict(os.environ)
    root = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [root, env.get("PYTHONPATH")]))
    with tempfile.TemporaryFile("w+") as err:
        proc = subprocess.Popen(
            [sys.executable, "-m", "imgpin.viewer", json.dumps(spec)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
            start_new_session=True, cwd="/", env=env)
        end = time.monotonic() + START_TIMEOUT
        while time.monotonic() < end:
            for pin_id, record in registry.pins().items():
                if record["pid"] == proc.pid:
                    return pin_id
            if proc.poll() is not None:
                err.seek(0)
                lines = err.read().strip().splitlines()
                raise Error(lines[-1] if lines else "the viewer exited")
            time.sleep(0.03)
        proc.terminate()
    raise Error("the viewer did not start in time")


def cmd_open(argv):
    p = open_parser()
    spec = build_spec(p, p.parse_args(argv))
    pin_id = start(spec)
    print(f"{pin_id}\t{spec['path']}")
    return 0


def cmd_list(argv):
    argparse.ArgumentParser(prog="imgpin list", description="Show open pins.").parse_args(argv)
    for pin_id, r in registry.pins().items():
        where = "all" if r["workspace"] is None else str(r["workspace"])
        flags = ("bg" if r["bg"] else "float") + (",watch" if r["watch"] else "")
        print(f"{pin_id}\t{flags}\tworkspace {where}\t{r['path']}")
    return 0


def cmd_close(argv):
    p = argparse.ArgumentParser(prog="imgpin close", description="Close pins.")
    p.add_argument("ids", nargs="*", type=int, metavar="ID")
    p.add_argument("--all", action="store_true")
    args = p.parse_args(argv)
    if bool(args.ids) == args.all:
        p.error("give pin ids (see 'imgpin list') or --all")
    live = registry.pins()
    status = 0
    for pin_id in (list(live) if args.all else args.ids):
        if pin_id not in live:
            print(f"imgpin: no pin {pin_id}", file=sys.stderr)
            status = 1
        elif not registry.close(pin_id, live[pin_id]):
            print(f"imgpin: pin {pin_id} did not close", file=sys.stderr)
            status = 1
    return status


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    commands = {"list": cmd_list, "close": cmd_close}
    try:
        if argv and argv[0] in commands:     # a file called "list": use ./list
            return commands[argv[0]](argv[1:])
        return cmd_open(argv)
    except Error as exc:
        print(f"imgpin: {exc}", file=sys.stderr)
        return 1
