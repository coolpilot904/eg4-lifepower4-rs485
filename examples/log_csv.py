#!/usr/bin/env python3
"""Log every pack to a CSV file once a minute.

    python3 examples/log_csv.py /dev/ttyUSB0 packs.csv
"""
import csv
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from lifepower4 import Bus

COLS = ["id", "v", "a", "soc", "rem_ah", "full_ah", "cycles", "cell_min_mv", "cell_max_mv", "temp_min_c", "temp_max_c"]


def main():
    port = sys.argv[1] if len(sys.argv) > 1 else "/dev/ttyUSB0"
    path = sys.argv[2] if len(sys.argv) > 2 else "packs.csv"
    bus = Bus(port)
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        out = csv.writer(f)
        if new:
            out.writerow(["time"] + COLS)
        while True:
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            for p in bus.scan():
                out.writerow([now] + [p[c] for c in COLS])
            f.flush()
            time.sleep(60)


if __name__ == "__main__":
    main()
