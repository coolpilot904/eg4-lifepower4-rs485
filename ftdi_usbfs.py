"""Tiny userspace FT232R driver over Linux usbfs (no root, no libusb, no pip).

For a machine where you cannot open /dev/ttyUSB0 (not in the dialout group,
no sudo) or cannot install pyserial. On most Linux systems the raw USB node of
the adapter is group plugdev, so a plugdev member can drive the chip directly.
The kernel's ftdi_sio driver is detached while the adapter is open and
re-attached on close().

    from ftdi_usbfs import Ftdi
    port = Ftdi(9600)                  # or Ftdi(9600, "A50XXXXX") to pick one adapter by its USB serial number

The object has write(), read(), reset_input_buffer() and close(), which is all
lifepower4.Bus needs. FT232R only (USB id 0403:6001), 8N1, no flow control.
"""
import ctypes
import errno
import fcntl
import glob
import os

VID, PID = "0403", "6001"
EP_IN, EP_OUT = 0x81, 0x02


class _Ctrl(ctypes.Structure):
    _fields_ = [("bRequestType", ctypes.c_uint8), ("bRequest", ctypes.c_uint8),
                ("wValue", ctypes.c_uint16), ("wIndex", ctypes.c_uint16),
                ("wLength", ctypes.c_uint16), ("timeout", ctypes.c_uint32),
                ("data", ctypes.c_void_p)]


class _Bulk(ctypes.Structure):
    _fields_ = [("ep", ctypes.c_uint), ("len", ctypes.c_uint),
                ("timeout", ctypes.c_uint), ("data", ctypes.c_void_p)]


class _Ioctl(ctypes.Structure):
    _fields_ = [("ifno", ctypes.c_int), ("ioctl_code", ctypes.c_int),
                ("data", ctypes.c_void_p)]


def _ioc(direction, nr, size):
    return (direction << 30) | (size << 16) | (ord("U") << 8) | nr


USBDEVFS_CONTROL = _ioc(3, 0, ctypes.sizeof(_Ctrl))
USBDEVFS_BULK = _ioc(3, 2, ctypes.sizeof(_Bulk))
USBDEVFS_CLAIMINTERFACE = _ioc(2, 15, 4)
USBDEVFS_RELEASEINTERFACE = _ioc(2, 16, 4)
USBDEVFS_IOCTL = _ioc(3, 18, ctypes.sizeof(_Ioctl))
USBDEVFS_DISCONNECT = _ioc(0, 22, 0)
USBDEVFS_CONNECT = _ioc(0, 23, 0)

_FRAC = {0: 0, 4: 1, 2: 2, 1: 3, 3: 4, 5: 5, 6: 6, 7: 7}


def _adapters():
    """Every FT232R plugged in, as (serial, usbfs node), in a steady order."""
    out = []
    for d in sorted(glob.glob("/sys/bus/usb/devices/*")):
        try:
            if (open(d + "/idVendor").read().strip() == VID
                    and open(d + "/idProduct").read().strip() == PID):
                bus = int(open(d + "/busnum").read())
                dev = int(open(d + "/devnum").read())
                try:
                    serial = open(d + "/serial").read().strip()
                except OSError:
                    serial = ""
                out.append((serial, "/dev/bus/usb/%03d/%03d" % (bus, dev)))
        except (OSError, ValueError):
            continue
    return out


def _find_node(serial=None):
    """The adapter to open. With `serial` (the adapter's USB serial number) it is
    that adapter; if that one is not plugged in, the only adapter there is, and
    with several to choose from none at all: a second adapter is wired to
    something else and must never be taken for this one. Without `serial`,
    the first adapter found (as before)."""
    found = _adapters()
    if not found:
        raise RuntimeError("FT232R adapter not found")
    if serial:
        for s, node in found:
            if s == serial:
                return node
        if len(found) > 1:
            raise RuntimeError("FT232R adapter %s not found among %d adapters" % (serial, len(found)))
    return found[0][1]


class Ftdi:
    def __init__(self, baud=9600, serial=None):
        self.fd = os.open(_find_node(serial), os.O_RDWR)
        try:
            try:
                fcntl.ioctl(self.fd, USBDEVFS_IOCTL, _Ioctl(0, USBDEVFS_DISCONNECT, None))
            except OSError as e:
                if e.errno != errno.ENODATA:
                    raise
            fcntl.ioctl(self.fd, USBDEVFS_CLAIMINTERFACE, ctypes.c_uint(0))
            self._ctrl(0, 0)          # reset
            self.set_baud(baud)
            self._ctrl(4, 0x0008)     # 8N1
            self._ctrl(2, 0)          # no flow control
            self._ctrl(9, 4)          # latency timer ms
            self.reset_input_buffer()
        except Exception:
            os.close(self.fd)         # don't leak the handle when a long-running caller retries
            raise

    def _ctrl(self, request, value, index=0):
        fcntl.ioctl(self.fd, USBDEVFS_CONTROL,
                    _Ctrl(0x40, request, value, index, 0, 1000, None))

    def set_baud(self, baud):
        div8 = int(round(3000000 * 8 / baud))
        enc = (div8 >> 3) | (_FRAC[div8 & 7] << 14)
        self._ctrl(3, enc & 0xFFFF, enc >> 16)

    def write(self, data):
        buf = ctypes.create_string_buffer(bytes(data), len(data))
        fcntl.ioctl(self.fd, USBDEVFS_BULK,
                    _Bulk(EP_OUT, len(data), 1000, ctypes.addressof(buf)))

    def flush(self):
        pass

    def read(self, size=62):
        buf = ctypes.create_string_buffer(64)
        try:
            n = fcntl.ioctl(self.fd, USBDEVFS_BULK,
                            _Bulk(EP_IN, 64, 60, ctypes.addressof(buf)))
        except OSError as e:
            if e.errno == errno.ETIMEDOUT:
                return b""
            raise
        return buf.raw[2:n] if n > 2 else b""

    def reset_input_buffer(self):
        self._ctrl(0, 1)          # purge rx
        for _ in range(3):
            self.read()

    def close(self):
        try:
            fcntl.ioctl(self.fd, USBDEVFS_RELEASEINTERFACE, ctypes.c_uint(0))
            fcntl.ioctl(self.fd, USBDEVFS_IOCTL, _Ioctl(0, USBDEVFS_CONNECT, None))
        finally:
            os.close(self.fd)
