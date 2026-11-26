# eg4-lifepower4-rs485

Read EG4 LifePower4 rack batteries straight off their RS485 comm chain, with
a USB adapter and one Python file. No comm hub, no inverter, no vendor
software.

```
$ python3 lifepower4.py --port /dev/ttyUSB0 scan
ID  1   52.69 V     1.94 A   20.9%   20.7/ 99.0 Ah  cycles 295   cells 3289..3297 mV (#14, #4)  24..25 C  flag 00
ID  3   52.79 V     2.14 A   28.8%   28.5/ 99.0 Ah  cycles 300   cells 3296..3305 mV (#2, #4)  24..25 C  flag 00
ID  4   52.79 V     1.92 A   29.2%   28.9/ 99.1 Ah  cycles 286   cells 3297..3304 mV (#15, #6)  24..24 C  flag 00
...
13 packs answered: 32.5%, 11.91 A, cells 3289..3307 mV
```

```python
from lifepower4 import Bus, summarize

bus = Bus("/dev/ttyUSB0")
packs = bus.scan()                      # every pack at addresses 1..15 that answers
for p in packs:
    print(p["id"], p["soc"], p["v"], p["a"], p["cell_min_mv"], p["cell_max_mv"])
print(summarize(packs))                 # the bank, leaving out packs that are not on the DC bus
```

## What you get from each pack

Voltage, current, remaining and full capacity, state of charge, cycle count,
the highest and lowest cell (and which cells they are), the highest and
lowest temperature, and what we believe is the firmware version.

Not in the reply: every cell's own voltage, alarms in words, settings.

## Read only

The one frame this code sends is the data poll: the same request the
batteries send each other. It cannot change a setting or switch a pack on or
off. `listen` sends nothing at all.

## Before you plug in

1. **Give every pack on the chain its own address, 1 to 15**, with its DIP
   switches. New packs all come set the same and will talk over each other.
2. **No pack at address 0** on a chain you poll. Address 0 makes a pack the
   master, and a master and your computer asking at once wreck the bus. If an
   inverter or a comm hub needs that master, use `listen` only.
3. One chain is 15 packs. A bigger bank needs a second chain and adapter.
4. 9600 baud, 8N1. If nothing answers, swap the A and B wires.

The details, and the reasons, are in [docs/PROTOCOL.md](docs/PROTOCOL.md).

## Commands

| | |
|---|---|
| `scan` | ask addresses 1 to 15 once, print each pack and the bank. `--json` for a program, `--raw` to see the undecoded reply. |
| `watch` | the same every 10 seconds (`--every N`), one line a round |
| `listen [seconds]` | send nothing; decode whatever is on the bus. For a chain with a master battery on it. |

`--port` picks the serial device, `--baud` the speed (default 9600).

`--ftdi [SERIAL]` is for Linux machines where you cannot open the serial port
(not in the `dialout` group, no sudo, no pyserial): it drives an FT232R
adapter straight over USB with the small driver in
[`ftdi_usbfs.py`](ftdi_usbfs.py). Give the adapter's USB serial number if more
than one is plugged in.

## Install

```
pip install pyserial
```

then copy `lifepower4.py` next to your script, or `pip install .` Python 3.8
or newer. With `--ftdi` not even pyserial is needed.

## What is in here

| | |
|---|---|
| [`lifepower4.py`](lifepower4.py) | the reader and the command line tool |
| [`docs/PROTOCOL.md`](docs/PROTOCOL.md) | the frame, the checksum, every field of the reply, addresses and the master, and the traps |
| [`ftdi_usbfs.py`](ftdi_usbfs.py) | optional: an FT232R driver that needs no serial-port permission |
| [`examples/`](examples) | log every pack to CSV; warn on a low cell or a pack off the bus |
| [`tests/`](tests) | tests built on replies recorded from real packs |

## What it was tested on

One bank: EG4 LifePower4 48 V 100 Ah rack batteries (the original model, we
believe, not the V2), reporting firmware 3.15, 3.17, 3.37 and 3.40. Six packs
were read every 10 seconds for about two months, thirteen on one chain since
late November 2026, through an FT232R USB adapter on a Raspberry Pi. Not tested: LifePower4 V2, EG4-LL, the 24 V and 12 V models. If
you try one, an issue with the output of `scan --raw` tells us a lot.

## Not official

This is not an EG4 product and is not supported by them. The protocol is not
documented by the vendor and a firmware update can change it. Batteries of
this size are dangerous; this code only reads, and what you do with the
readings is on you. See [LICENSE](LICENSE).
