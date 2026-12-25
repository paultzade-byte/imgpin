"""Current monitor layout, asked from X directly.

Tk reads the screen size once at start and never notices a monitor being
plugged in or a changed resolution.
"""
import ctypes
import ctypes.util


class _MonitorInfo(ctypes.Structure):       # XRRMonitorInfo
    _fields_ = [("name", ctypes.c_ulong), ("primary", ctypes.c_int),
                ("automatic", ctypes.c_int), ("noutput", ctypes.c_int),
                ("x", ctypes.c_int), ("y", ctypes.c_int),
                ("width", ctypes.c_int), ("height", ctypes.c_int),
                ("mwidth", ctypes.c_int), ("mheight", ctypes.c_int),
                ("outputs", ctypes.c_void_p)]


class Monitors:
    def __init__(self, fallback):
        """`fallback` is the (width, height) to report if RandR is unavailable."""
        self.fallback = [(0, 0, *fallback)]
        self.display = None
        try:
            x11 = ctypes.CDLL(ctypes.util.find_library("X11"))
            xrr = ctypes.CDLL(ctypes.util.find_library("Xrandr"))
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
            x11.XDefaultRootWindow.restype = ctypes.c_ulong
            xrr.XRRGetMonitors.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int,
                                           ctypes.POINTER(ctypes.c_int)]
            xrr.XRRGetMonitors.restype = ctypes.POINTER(_MonitorInfo)
            xrr.XRRFreeMonitors.argtypes = [ctypes.POINTER(_MonitorInfo)]
            self.xrr = xrr
            self.display = x11.XOpenDisplay(None)
            self.window = x11.XDefaultRootWindow(self.display) if self.display else None
        except (OSError, TypeError, AttributeError):
            pass

    def get(self):
        """[(x, y, width, height)]; empty while no monitor is active."""
        if not self.display:
            return self.fallback
        count = ctypes.c_int()
        info = self.xrr.XRRGetMonitors(self.display, self.window, 1, ctypes.byref(count))
        if not info:
            return []
        found = {(m.x, m.y, m.width, m.height) for m in info[:max(count.value, 0)]}
        self.xrr.XRRFreeMonitors(info)
        return sorted(m for m in found if m[2] > 0 and m[3] > 0)


def bounds(monitors):
    """(width, height) of the area from 0,0 that covers all monitors."""
    return max(x + w for x, y, w, h in monitors), max(y + h for x, y, w, h in monitors)


def bring_back(x, y, w, h, monitors, visible=40):
    """Position for a w*h window: unchanged if it can be seen and grabbed,
    otherwise moved fully onto the nearest monitor."""
    def shown(m):
        return (min(x + w, m[0] + m[2]) - max(x, m[0]) >= min(visible, w)
                and min(y + h, m[1] + m[3]) - max(y, m[1]) >= min(visible, h))

    def clamped(m):
        return (max(m[0], min(x, m[0] + m[2] - w)), max(m[1], min(y, m[1] + m[3] - h)))

    if any(shown(m) for m in monitors):
        return x, y
    return min(map(clamped, monitors), key=lambda p: (p[0] - x) ** 2 + (p[1] - y) ** 2)
