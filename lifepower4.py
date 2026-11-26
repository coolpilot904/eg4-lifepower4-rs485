#!/usr/bin/env python3
"""lifepower4 - read EG4 LifePower4 rack batteries over their RS485 comm chain.

Each pack on the chain is asked for its data with the same request the packs
use between themselves (one battery acting as master polls the others), and
the reply is decoded: voltage, current, remaining and full capacity, state of
charge, cycle count, highest and lowest cell, temperatures.

    from lifepower4 import Bus
    bus = Bus("/dev/ttyUSB0")
    for pack in bus.scan():
        print(pack["id"], pack["soc"], pack["v"], pack["a"])

READ ONLY. The one frame this module ever sends is the data poll. Nothing in
here can change a setting or switch a pack. `listen()` sends nothing at all.

The only dependency is pyserial, and only for opening the port: anything with
write(), read() and reset_input_buffer() works (see ftdi_usbfs.py for a way to
drive an FT232R adapter with no serial-port permission at all).

Unofficial. Worked out by listening to a real bank; see docs/PROTOCOL.md for
what is known, what is inferred and what is not understood.
"""
import argparse
import json
import sys
import time

__version__ = "0.1.0"

BAUD = 9600                  # every pack we have met answers at 9600; some answer only there
MAX_ADDRESS = 15             # DIP addresses 1..15 answer; 0 makes a pack the master (see the docs)
VER = 0x20
CID1 = 0x4A
CID2_DATA = 0x88             # the pack data poll
CID2_BROADCAST = 0xB0        # the master's bank summary, sent to address FF
REPLY_CHARS = 106            # a data reply, between "~" and CR
NOMINAL_V = 51.2             # 16 cells


# ---------- frames ----------
def checksum(body):
    """The four hex characters that end a frame: the two's complement of the
    sum of the ASCII codes of everything between "~" and the checksum."""
    return "%04X" % ((~sum(body.encode("ascii")) + 1) & 0xFFFF)


def checksum_ok(txt):
    """txt is a frame without its "~" and CR."""
    if len(txt) < 5:
        return False
    try:
        return checksum(txt[:-4]) == txt[-4:].upper()
    except (ValueError, UnicodeEncodeError):
        return False


def length_field(info):
    """The four-character length: one check digit, then the number of INFO
    characters as three hex digits. The check digit is the two's complement of
    the sum of those three digits."""
    n = len(info)
    s = (n & 0xF) + ((n >> 4) & 0xF) + ((n >> 8) & 0xF)
    return "%X%03X" % ((~s + 1) & 0xF, n)


def frame(address, cid2=CID2_DATA, info="00"):
    """A complete request, as bytes. frame(1) is the data poll for address 1."""
    body = "%02X%02X%02X%02X%s%s" % (VER, address, CID1, cid2, length_field(info), info)
    return ("~%s%s\r" % (body, checksum(body))).encode("ascii")


def split(buf):
    """The frames in a run of received bytes, each without its "~" and CR.
    Anything that is not between a "~" and a CR is dropped."""
    out, i = [], 0
    while True:
        a = buf.find(b"~", i)
        if a < 0:
            return out
        b = buf.find(b"\r", a)
        if b < 0:
            return out
        out.append(buf[a + 1:b].decode("ascii", "replace"))
        i = b + 1


def _s16(v):
    return v - 65536 if v > 32767 else v


def decode(txt):
    """A data reply (without "~" and CR) -> a dict, or None if it is not one.

    Offsets are in docs/PROTOCOL.md. Fields we could not identify are not
    returned; "raw" holds the whole INFO part for anyone who wants to look."""
    if len(txt) != REPLY_CHARS or not checksum_ok(txt) or txt[4:8].upper() != "%02X%02X" % (CID1, CID2_DATA):
        return None
    inf = txt[12:-4]
    try:
        w = lambda o: int(inf[o:o + 4], 16)
        b = lambda o: int(inf[o:o + 2], 16)
        rem, full = w(18) / 10.0, w(22) / 10.0
        kelvin = lambda o: round(w(o) / 10.0 - 273.1, 1)
        return {
            "id": int(txt[2:4], 16),
            "v": w(2) / 100.0,                   # pack voltage
            "a": _s16(w(6)) / 100.0,             # + charging, - discharging
            "rem_ah": rem,
            "full_ah": full,
            "soc": round(100.0 * rem / full, 1) if full else None,
            "cycles": w(58),
            "fw": "%d.%02d" % (b(62), b(64)),    # inferred to be the firmware version (3.37 and so on)
            "cell_max_mv": w(68), "cell_max_no": b(66),
            "cell_min_mv": w(74), "cell_min_no": b(72),
            "temp_max_c": kelvin(80), "temp_max_no": b(78),
            "temp_min_c": kelvin(86), "temp_min_no": b(84),
            "flag": inf[:2],                     # meaning not known; 00 on a healthy pack
            "raw": inf,
        }
    except ValueError:
        return None


def decode_broadcast(txt):
    """The master battery's bank summary (address FF, CID2 B0) -> a dict, or None.

    Only seen while a battery is acting as master. Partly understood: see the docs."""
    if not checksum_ok(txt) or txt[:8].upper() != "%02XFF%02X%02X" % (VER, CID1, CID2_BROADCAST):
        return None
    inf = txt[12:-4]
    try:
        w = lambda o: int(inf[o:o + 4], 16)
        return {"packs": int(inf[:2], 16), "cell_max_mv": w(2), "cell_min_mv": w(6),
                "soc": w(10) / 10.0, "a": _s16(w(18)) / 100.0,
                "pack_max_v": w(22) / 100.0, "pack_min_v": w(26) / 100.0, "raw": inf}
    except ValueError:
        return None


# ---------- packs that are not on the bus ----------
def off_bus(packs, bus_v=None, min_a=0.05, dv=1.0):
    """The ids of packs that answer on the comm chain but are not connected to
    the DC bus: breaker open, or cut off by their own protection.

    Such a pack carries no current and its voltage has drifted away from the
    bus. Leave it out of any bank state of charge. `bus_v` is the bus voltage
    if you know it from elsewhere (the inverter); otherwise the middle voltage
    of the packs that are carrying current is used, and with no pack carrying
    current nothing can be told and nothing is flagged."""
    if bus_v is None:
        live = sorted(p["v"] for p in packs if abs(p["a"]) >= min_a)
        if not live:
            return []
        bus_v = live[len(live) // 2]
    off = [p["id"] for p in packs if abs(p["a"]) < min_a and abs(p["v"] - bus_v) >= dv]
    return [] if len(off) == len(packs) else off


def summarize(packs, bus_v=None):
    """Bank figures from the packs read, with off-bus packs left out."""
    out_ids = off_bus(packs, bus_v)
    on = [p for p in packs if p["id"] not in out_ids and p.get("soc") is not None]
    if not on:
        return {"packs_read": len(packs), "packs_off": out_ids, "soc": None}
    rem, full = sum(p["rem_ah"] for p in on), sum(p["full_ah"] for p in on)
    return {
        "packs_read": len(packs),
        "packs_off": out_ids,
        "soc": round(100.0 * rem / full, 1) if full else None,
        "amps": round(sum(p["a"] for p in on), 2),
        "rem_ah": round(rem, 1),
        "full_ah": round(full, 1),
        "cell_max_mv": max(p["cell_max_mv"] for p in on),
        "cell_min_mv": min(p["cell_min_mv"] for p in on),
        "temp_max_c": max(p["temp_max_c"] for p in on),
        "temp_min_c": min(p["temp_min_c"] for p in on),
    }


# ---------- the wire ----------
class Bus:
    def __init__(self, port="/dev/ttyUSB0", baud=BAUD, wait=0.35):
        """port  a serial device name, or an already open port object
        wait  seconds to wait for a reply to start (a pack answers well inside this)"""
        self.wait = wait
        if isinstance(port, str):
            import serial                        # pyserial
            self.dev = serial.Serial(port, baud, bytesize=8, parity="N", stopbits=1, timeout=0.05)
        else:
            self.dev = port

    def close(self):
        self.dev.close()

    def _read(self):
        try:
            return self.dev.read(256)
        except TypeError:                        # a port object whose read() takes no size
            return self.dev.read()

    def ask(self, request):
        """Send one request, return whatever came back (bytes), without our own echo."""
        self.dev.reset_input_buffer()
        self.dev.write(request)
        end = time.time() + self.wait
        buf = b""
        while time.time() < end:
            r = self._read()
            if r:
                buf += r
                end = max(end, time.time() + 0.08)      # keep going while bytes keep coming
        if buf.startswith(request):                     # many RS485 adapters hear themselves
            buf = buf[len(request):]
        return buf

    def read_pack(self, address, tries=2):
        """One pack's data, or None if nothing valid came back."""
        for _ in range(tries):
            for txt in split(self.ask(frame(address))):
                p = decode(txt)
                if p and p["id"] == address:
                    return p
        return None

    def scan(self, addresses=None):
        """Every pack that answers, addresses 1..15 unless told otherwise."""
        found = []
        for a in addresses or range(1, MAX_ADDRESS + 1):
            p = self.read_pack(a)
            if p:
                found.append(p)
        return found

    def listen(self, seconds=20):
        """Send nothing. Return the frames heard, for a bus where a battery is the master."""
        end = time.time() + seconds
        buf = b""
        while time.time() < end:
            buf += self._read() or b""
        return split(buf)


# ---------- command line ----------
def _line(p):
    return "ID %2d  %6.2f V  %7.2f A  %5.1f%%  %5.1f/%5.1f Ah  cycles %-4d  cells %d..%d mV (#%d, #%d)  %.0f..%.0f C  flag %s" % (
        p["id"], p["v"], p["a"], p["soc"] if p["soc"] is not None else float("nan"), p["rem_ah"], p["full_ah"],
        p["cycles"], p["cell_min_mv"], p["cell_max_mv"], p["cell_min_no"], p["cell_max_no"],
        p["temp_min_c"], p["temp_max_c"], p["flag"])


def _public(p):
    return {k: v for k, v in p.items() if k != "raw"}


def main(argv=None, port=None):
    ap = argparse.ArgumentParser(prog="lifepower4", description="Read EG4 LifePower4 packs over RS485. Read only.")
    ap.add_argument("--port", default="/dev/ttyUSB0", help="serial device (default /dev/ttyUSB0)")
    ap.add_argument("--baud", type=int, default=BAUD, help="default 9600")
    ap.add_argument("--ftdi", metavar="SERIAL", nargs="?", const="",
                    help="Linux: drive an FT232R adapter straight over USB (no serial-port permission needed); "
                         "optionally the adapter's USB serial number")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("scan", help="ask addresses 1..15 once and print each pack")
    p.add_argument("--json", action="store_true")
    p.add_argument("--raw", action="store_true", help="also print each reply's undecoded INFO part")
    p = sub.add_parser("watch", help="read the packs again and again")
    p.add_argument("--every", type=float, default=10, help="seconds between rounds (default 10)")
    p = sub.add_parser("listen", help="send nothing; print what is on the bus")
    p.add_argument("seconds", nargs="?", type=float, default=20)
    a = ap.parse_args(argv)

    if port is None:
        if a.ftdi is not None:
            import ftdi_usbfs
            port = ftdi_usbfs.Ftdi(a.baud, a.ftdi or None)
        else:
            port = a.port
    try:
        bus = Bus(port, a.baud)
    except Exception as e:
        print("lifepower4: cannot open the port: %s" % e, file=sys.stderr)
        return 2
    try:
        if a.cmd == "scan":
            packs = bus.scan()
            if a.json:
                print(json.dumps({"packs": [p if a.raw else _public(p) for p in packs],
                                  "bank": summarize(packs)}, indent=1))
            else:
                for p in packs:
                    print(_line(p))
                    if a.raw:
                        print("       " + p["raw"])
                s = summarize(packs)
                print("%d packs answered" % len(packs) + ("" if s["soc"] is None else
                      ": %.1f%%, %.2f A, cells %d..%d mV" % (s["soc"], s["amps"], s["cell_min_mv"], s["cell_max_mv"])))
                if s["packs_off"]:
                    print("not on the DC bus (no current, voltage away from the rest): %s" % s["packs_off"])
            return 0 if packs else 1
        if a.cmd == "watch":
            known, last_scan = [], 0
            while True:
                if not known or time.time() - last_scan > 300:      # look for new packs every 5 minutes
                    packs, last_scan = bus.scan(), time.time()
                    known = [p["id"] for p in packs]
                else:
                    packs = bus.scan(known)
                s = summarize(packs)
                print(time.strftime("%H:%M:%S"), "%d packs" % len(packs),
                      "" if s["soc"] is None else "%.1f%%  %.2f A  cells %d..%d mV%s" % (
                          s["soc"], s["amps"], s["cell_min_mv"], s["cell_max_mv"],
                          "  off bus: %s" % s["packs_off"] if s["packs_off"] else ""), flush=True)
                time.sleep(max(1.0, a.every))
        if a.cmd == "listen":
            frames = bus.listen(a.seconds)
            good = 0
            for txt in frames:
                p, b = decode(txt), decode_broadcast(txt)
                if p:
                    good += 1
                    print(_line(p))
                elif b:
                    good += 1
                    print("master summary: %d packs  %.1f%%  %.2f A  cells %d..%d mV" % (
                        b["packs"], b["soc"], b["a"], b["cell_min_mv"], b["cell_max_mv"]))
                elif checksum_ok(txt):
                    good += 1
                    print("frame %s" % txt)
                else:
                    print("BAD CHECKSUM (%d chars) %s" % (len(txt), txt[:60]))
            print("%d frames, %d good" % (len(frames), good))
            if not frames:
                print("Nothing heard. With no battery acting as master the bus is silent until something polls: try scan.")
            return 0
    except KeyboardInterrupt:
        return 130
    finally:
        bus.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
