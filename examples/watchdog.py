#!/usr/bin/env python3
"""Say so when a cell runs low, a pack drops off the DC bus, or a pack stops answering.

    python3 examples/watchdog.py /dev/ttyUSB0

Prints a line when something changes. Put your own alert where it prints.
A pack is only called silent after it has missed three rounds in a row: one
missed reply is ordinary on a long chain.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from lifepower4 import Bus, off_bus

LOW_CELL_MV = 3000        # a resting LiFePO4 cell under this is nearly empty
MISSES = 3


def main():
    bus = Bus(sys.argv[1] if len(sys.argv) > 1 else "/dev/ttyUSB0")
    seen, missed, said = set(), {}, set()

    def say(key, on, text):
        if on and key not in said:
            said.add(key)
            print(time.strftime("%H:%M:%S"), text, flush=True)
        elif not on and key in said:
            said.discard(key)
            print(time.strftime("%H:%M:%S"), "cleared:", text, flush=True)

    while True:
        packs = bus.scan()
        ids = {p["id"] for p in packs}
        seen |= ids
        for i in sorted(seen):
            missed[i] = 0 if i in ids else missed.get(i, 0) + 1
            say(("silent", i), missed[i] >= MISSES, "pack %d has stopped answering" % i)
        off = off_bus(packs)
        for p in packs:
            say(("off", p["id"]), p["id"] in off,
                "pack %d is not on the DC bus (%.2f V, no current)" % (p["id"], p["v"]))
            say(("low", p["id"]), p["cell_min_mv"] < LOW_CELL_MV,
                "pack %d cell %d is at %d mV" % (p["id"], p["cell_min_no"], p["cell_min_mv"]))
        time.sleep(30)


if __name__ == "__main__":
    main()
