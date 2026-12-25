"""Run on a virtual display:  xvfb-run -a dbus-run-session python -m pytest -q"""
import os
import re
import shutil
import subprocess
import time

import pytest
from PIL import Image

from imgpin import cli, registry
from imgpin.monitors import bring_back
from imgpin.source import newest
from imgpin.viewer import compose, load, scale_to_screen


def wait(check, timeout=8):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.1)
    return False


def picture(path, color="red", size=(300, 100), mtime=None):
    Image.new("RGB", size, color).save(path)
    if mtime:
        os.utime(path, (mtime, mtime))
    return path


@pytest.fixture(autouse=True)
def runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    yield
    for pin_id, record in registry.pins().items():
        registry.close(pin_id, record)


@pytest.fixture(scope="session")
def wm(tmp_path_factory):
    if not shutil.which("xfwm4") or not shutil.which("wmctrl"):
        pytest.skip("needs xfwm4 and wmctrl")
    env = {**os.environ, "XDG_CONFIG_HOME": str(tmp_path_factory.mktemp("config"))}
    proc = subprocess.Popen(["xfwm4", "--compositor=off"], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    assert wait(lambda: subprocess.run(["wmctrl", "-m"], capture_output=True).returncode == 0)
    subprocess.run(["wmctrl", "-n", "2"], check=True)
    assert wait(lambda: cli._workspace_count() == 2)
    yield
    proc.terminate()
    proc.wait()


def only_pin():
    (item,) = registry.pins().items()
    return item


def xprop(record, name):
    return subprocess.run(["xprop", "-name", f"imgpin-{record['pid']}", name],
                          capture_output=True, text=True).stdout


def screen_colour():
    """Colour in the middle of the virtual screen."""
    from PIL import ImageGrab
    shot = ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).convert("RGB")
    return shot.getpixel((shot.width // 2, shot.height // 2))


# --- without windows -------------------------------------------------------
def test_newest(tmp_path):
    picture(tmp_path / "a_1.png", mtime=100)
    picture(tmp_path / "a_2.png", mtime=200)
    picture(tmp_path / "b.jpg", mtime=300)
    (tmp_path / "notes.txt").write_text("x")
    assert newest(tmp_path).name == "b.jpg"
    assert newest(tmp_path, ["a_*"]).name == "a_2.png"
    assert newest(tmp_path, ["zzz"]) is None


@pytest.mark.parametrize("size, mode, expected", [
    ((3000, 2000), "auto", (1920, 1080)),       # close to 16:9: fill
    ((1600, 400), "auto", (1920, 480)),         # far from it: fit
    ((1600, 400), "fill", (1920, 1080)),
    ((3000, 2000), "fit", (1620, 1080)),
])
def test_scale(size, mode, expected):
    assert scale_to_screen(Image.new("RGB", size), 1920, 1080, mode).size == expected


def test_compose_scales_to_each_monitor():
    img = Image.new("RGB", (160, 90), "red")
    canvas = compose(img, [(0, 0, 160, 90), (160, 0, 100, 200)], "fit")
    assert canvas.size == (260, 200)
    assert canvas.getpixel((80, 45)) == canvas.getpixel((210, 100)) == (255, 0, 0)


def test_bring_back():
    screen = [(0, 0, 1000, 800), (1000, 0, 500, 500)]
    assert bring_back(900, 700, 300, 200, screen) == (900, 700)
    assert bring_back(1200, 100, 300, 200, screen) == (1200, 100)
    assert bring_back(2000, 100, 300, 200, screen) == (1200, 100)
    assert bring_back(2000, 100, 300, 200, screen[:1]) == (700, 100)


def test_load_transparent(tmp_path):
    Image.new("RGBA", (4, 4), (255, 0, 0, 0)).save(tmp_path / "t.png")
    assert load(tmp_path / "t.png").getpixel((0, 0)) == (0x20, 0x23, 0x29)


def test_stale_and_foreign_records_are_dropped():
    registry.register({"pid": os.getpid()})     # alive, but not a viewer
    assert registry.pins() == {}


@pytest.mark.parametrize("argv", [
    [], ["a.png", "--latest", "."], ["a.png", "--match", "x"], ["a.png", "--fit"],
    ["a.png", "--bg", "--size", "10x10"], ["a.png", "--size", "big"], ["close"],
])
def test_usage_errors(argv):
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 2


# --- with windows ----------------------------------------------------------
def test_missing_and_broken_files(tmp_path, capsys):
    assert cli.main([str(tmp_path / "no.png")]) == 1
    bad = tmp_path / "bad.png"
    bad.write_text("not an image")
    assert cli.main([str(bad)]) == 1
    assert "cannot show" in capsys.readouterr().err
    assert registry.pins() == {}


def test_float_list_close(tmp_path, capsys):
    image = str(picture(tmp_path / "a.png"))
    assert cli.main([image]) == 0 and cli.main([image, "--watch"]) == 0
    capsys.readouterr()
    cli.main(["list"])
    out = capsys.readouterr().out.splitlines()
    assert [line.split("\t")[:2] for line in out] == [["1", "float"], ["2", "float,watch"]]
    assert cli.main(["close", "1"]) == 0
    assert list(registry.pins()) == [2]
    assert cli.main(["close", "7"]) == 1
    assert cli.main(["close", "--all"]) == 0
    assert registry.pins() == {}


def test_bg_is_below_on_one_workspace(tmp_path, wm):
    image = str(picture(tmp_path / "a.png"))
    assert cli.main([image, "--bg", "-w", "2"]) == 0
    _, record = only_pin()
    assert wait(lambda: "= 1" in xprop(record, "_NET_WM_DESKTOP"))
    state = xprop(record, "_NET_WM_STATE")
    assert "BELOW" in state and "STICKY" not in state


def test_bg_on_all_workspaces_and_covered_by_windows(tmp_path, wm):
    assert cli.main([str(picture(tmp_path / "a.png", "red")), "--bg", "--fill"]) == 0
    _, record = only_pin()
    assert wait(lambda: "STICKY" in xprop(record, "_NET_WM_STATE"))
    assert wait(lambda: screen_colour() == (255, 0, 0))
    import tkinter as tk
    root = tk.Tk()
    root.configure(bg="blue")
    root.geometry("400x400+{}+{}".format(root.winfo_screenwidth() // 2 - 200,
                                         root.winfo_screenheight() // 2 - 200))

    def covered():
        root.update()
        return screen_colour() == (0, 0, 255)
    try:
        assert wait(covered)
    finally:
        root.destroy()


def test_float_on_workspace(tmp_path, wm):
    assert cli.main([str(picture(tmp_path / "a.png")), "-w", "1"]) == 0
    _, record = only_pin()
    assert wait(lambda: "ABOVE" in xprop(record, "_NET_WM_STATE"))


def test_bad_workspace(tmp_path, wm, capsys):
    assert cli.main([str(picture(tmp_path / "a.png")), "-w", "9"]) == 1
    assert re.search("no workspace 9", capsys.readouterr().err)


def test_watch_reloads_and_survives_half_written_file(tmp_path, wm):
    image = picture(tmp_path / "a.png", "red")
    assert cli.main([str(image), "--bg", "--fill", "--watch"]) == 0
    assert wait(lambda: screen_colour() == (255, 0, 0))
    good = picture(tmp_path / "next.png", "lime").read_bytes()
    image.write_bytes(good[:len(good) // 2])
    time.sleep(1.6)
    assert screen_colour() == (255, 0, 0)
    image.write_bytes(good)
    assert wait(lambda: screen_colour() == (0, 255, 0))


def test_watch_latest_follows_new_file(tmp_path, wm):
    folder = tmp_path / "pics"
    folder.mkdir()
    picture(folder / "x_1.png", "red", mtime=100)
    assert cli.main(["--latest", str(folder), "--match", "x_*", "--bg", "--fill", "--watch"]) == 0
    picture(folder / "other.png", "blue")
    new = picture(folder / "x_2.png", "lime")
    assert wait(lambda: screen_colour() == (0, 255, 0))
    assert only_pin()[1]["path"] == str(new)


@pytest.fixture
def xrandr():
    def run(*args):
        subprocess.run(["xrandr", *args], check=True, capture_output=True)
    name = re.search(r"^(\S+) connected", subprocess.run(
        ["xrandr"], capture_output=True, text=True).stdout, re.M)[1]
    run("--newmode", "small", "30", "800", "801", "802", "803", "600", "601", "602", "603")
    run("--addmode", name, "small")
    run.output = name
    run.original = re.search(r"(\d+x\d+).*\*", subprocess.run(
        ["xrandr"], capture_output=True, text=True).stdout)[1]
    yield run
    run("--output", name, "--mode", run.original)
    run("--delmode", name, "small")
    run("--rmmode", "small")


def geometry(record):
    out = subprocess.run(["xwininfo", "-name", f"imgpin-{record['pid']}"],
                         capture_output=True, text=True).stdout
    return tuple(int(re.search(rf"{key}:\s+(-?\d+)", out)[1]) for key in
                 ("Absolute upper-left X", "Absolute upper-left Y", "Width", "Height"))


def test_bg_follows_monitor_size(tmp_path, wm, xrandr):
    assert cli.main([str(picture(tmp_path / "a.png")), "--bg", "--fill"]) == 0
    _, record = only_pin()
    w, h = map(int, xrandr.original.split("x"))
    assert wait(lambda: geometry(record) == (0, 0, w, h))
    xrandr("--output", xrandr.output, "--mode", "small")
    assert wait(lambda: geometry(record) == (0, 0, 800, 600))
    xrandr("--output", xrandr.output, "--mode", xrandr.original)
    assert wait(lambda: geometry(record) == (0, 0, w, h))
    assert wait(lambda: screen_colour() == (255, 0, 0))
    assert "BELOW" in xprop(record, "_NET_WM_STATE")


def test_floating_pin_returns_to_the_smaller_screen(tmp_path, wm, xrandr):
    assert cli.main([str(picture(tmp_path / "a.png")), "--at", "950,610"]) == 0
    _, record = only_pin()
    assert wait(lambda: geometry(record)[:2] == (950, 610))
    xrandr("--output", xrandr.output, "--mode", "small")
    assert wait(lambda: geometry(record)[:2] == (500, 500))
