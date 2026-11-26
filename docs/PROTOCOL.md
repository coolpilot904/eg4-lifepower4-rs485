# The LifePower4 comm chain

Worked out by listening to a real bank of EG4 LifePower4 48 V 100 Ah rack
batteries, then polling it for two months. Nothing here comes from a vendor
document. Each part says whether it is **verified** (seen again and again on
clean frames and in step with what the system was doing: the inverter's own
battery voltage, charging and discharging, the packs' age), **inferred** (fits
what we saw, not confirmed) or **not understood**.

- [The bus](#the-bus)
- [Frames](#frames)
- [The data poll](#the-data-poll)
- [The data reply](#the-data-reply)
- [The master's broadcast](#the-masters-broadcast)
- [Addresses and the master](#addresses-and-the-master)
- [Traps](#traps)

## The bus

RS485, two wires, 8 data bits, no parity, 1 stop bit. The packs are daisy
chained with patch cables between their comm ports. A pack that is switched
off or asleep still passes the bus on to the next one.

**Baud.** Use **9600**. Every pack we have met answers there. Our first packs
also answered at 19200 (they ran about 3% fast: 19750 decoded them best, and
that is what we used for weeks). Packs added later from another rack answered
at 9600 and not at 19200. Verified on our bank; your firmware may differ.

**Which pins.** The pack's RJ45 carries more than one bus, and the vendor's
guides and forum posts do not agree with each other about the pin pairs, so we
are not going to state one here. Take the pair your pack's manual gives for
battery-to-battery communication, and if nothing answers, swap A and B before
you doubt anything else.

**Adapter.** Any USB RS485 adapter. Ours is a plain FT232R one.

## Frames

Everything on the wire is ASCII text, in the style of the PACE / Pylontech
family of battery protocols:

```
~ VER ADR CID1 CID2 LENGTH INFO CHKSUM <CR>
```

| Part | Chars | Meaning |
|---|---|---|
| `~` | 1 | start |
| VER | 2 | always `20` |
| ADR | 2 | pack address in hex, `01` to `0F`; `FF` on the master's broadcast |
| CID1 | 2 | always `4A` |
| CID2 | 2 | the command; a reply repeats it |
| LENGTH | 4 | one check digit, then the number of INFO characters as 3 hex digits |
| INFO | varies | the data, as hex characters |
| CHKSUM | 4 | see below |
| CR | 1 | carriage return, `0x0D` |

Every value is hex written out as text, most significant digit first.

**CHKSUM** (verified): add up the ASCII codes of every character after `~`
and before the checksum, take the two's complement, keep 16 bits, write as 4
hex digits.

```python
def checksum(body):
    return "%04X" % ((~sum(body.encode("ascii")) + 1) & 0xFFFF)
```

**LENGTH** (verified on the two lengths we have seen): the last three digits
are the count of INFO characters. The first digit is a check on those three:
add the three digits, take the two's complement, keep 4 bits. An INFO of 2
characters is `E002`; an INFO of 90 characters is `105A`.

## The data poll

Verified. This is the request the batteries use between themselves: with a
battery acting as master, you can see it go by for each address in turn.

```
~20014A88E00200FD21<CR>        address 1
~200F4A88E00200FD0C<CR>        address 15
```

CID2 `88`, INFO `00`. It is the only thing `lifepower4.py` ever sends.

A pack answers inside the 0.35 seconds we wait. An address with no pack stays
silent.

## The data reply

A reply is `~`, 106 characters, CR. A real one, from address 1:

```
~20014A88105A00149500C20BA50BA500CF03DE400000000000000000000000001826AC01270325040CE10E0CD9000BA5030B9BEABD
```

Header `2001 4A88 105A`, then 90 characters of INFO, then the checksum. The
offsets below count characters from the start of INFO.

| Offset | Chars | Example | Value | Meaning | Status |
|---|---|---|---|---|---|
| 0 | 2 | `00` | | a flag byte; `00` on every healthy pack | not understood |
| 2 | 4 | `1495` | 52.69 V | pack voltage, ×0.01 V | verified |
| 6 | 4 | `00C2` | +1.94 A | current, signed 16 bit, ×0.01 A. Positive is charging. | verified sign, scale inferred |
| 10 | 4 | `0BA5` | 25.0 °C | a temperature, 0.1 K | inferred |
| 14 | 4 | `0BA5` | 25.0 °C | a temperature, 0.1 K | inferred |
| 18 | 4 | `00CF` | 20.7 Ah | remaining capacity, ×0.1 Ah | verified |
| 22 | 4 | `03DE` | 99.0 Ah | full capacity, ×0.1 Ah | verified |
| 26 | 4 | `4000` | | `0000` on most packs, `4000` on one | not understood |
| 30 | 20 | `0000…` | | always zero so far | not understood |
| 50 | 4 | `0018` | 24 | the same on every pack | not understood |
| 54 | 4 | `26AC` | 99.00 Ah | full capacity again, ×0.01 Ah | verified |
| 58 | 4 | `0127` | 295 | cycle count | inferred |
| 62 | 4 | `0325` | 3.37 | firmware version: first byte, then second byte as two digits | inferred |
| 66 | 2 | `04` | cell 4 | which cell is highest, counted from 0 | verified |
| 68 | 4 | `0CE1` | 3297 mV | highest cell | verified |
| 72 | 2 | `0E` | cell 14 | which cell is lowest, counted from 0 | verified |
| 74 | 4 | `0CD9` | 3289 mV | lowest cell | verified |
| 78 | 2 | `00` | sensor 0 | which temperature sensor is hottest | inferred |
| 80 | 4 | `0BA5` | 25.0 °C | highest temperature, 0.1 K | verified |
| 84 | 2 | `03` | sensor 3 | which temperature sensor is coldest | inferred |
| 86 | 4 | `0B9B` | 24.0 °C | lowest temperature, 0.1 K | verified |

Notes:

- **State of charge** is not sent as its own figure. It is remaining divided
  by full (offsets 18 and 22).
- **Temperatures** are tenths of a kelvin: `°C = value / 10 - 273.1`.
- **Cycle count** runs 129 to 325 across our packs, in line with their age,
  and rises slowly. We have not matched it to a display.
- **Firmware** at offset 62 is our reading of the bytes: our packs show 3.15,
  3.17, 3.37 and 3.40, which are plausible LifePower4 firmware numbers, and
  the packs that behave alike share a value. Treat it as a good guess.
- **Current scale.** ×0.01 A fits everything we measured, but only part of
  our bank is on the chain, so we could not check the sum against the
  inverter's battery current exactly.
- Individual cell voltages are not in this reply, only the highest and the
  lowest and which cells they are.

## The master's broadcast

Seen only while a battery is acting as master (see below). Between its polls
it sends a frame to address `FF` with CID2 `B0`:

```
~20FF4AB0 LENGTH INFO CHKSUM
```

Offsets in INFO, all inferred from one bank of six:

| Offset | Chars | Meaning |
|---|---|---|
| 0 | 2 | number of batteries the master counts |
| 2 | 4 | highest cell in the bank, mV |
| 6 | 4 | lowest cell in the bank, mV |
| 10 | 4 | looks like state of charge, ×0.1 % |
| 14 | 4 | zero |
| 18 | 4 | total current, signed, ×0.01 A |
| 22 | 4 | highest pack voltage, ×0.01 V |
| 26 | 4 | lowest pack voltage, ×0.01 V |
| 30 | rest | not understood |

## Addresses and the master

Each pack has DIP switches that set its address.

- **Addresses 1 to 15** make a pack a slave: it answers the data poll for its
  own address and is otherwise silent. Verified.
- **Address 0** makes a pack the master. It polls addresses 1 to 15 over and
  over and sends the broadcast. It never answers a poll for itself, so its own
  figures do not appear on the wire. Verified.
- **With no pack at address 0 the bus is silent** until something polls. That
  is the arrangement this reader is written for: every pack at 1 to 15, and
  your computer is the only thing asking. Verified.
- **So one chain holds 15 packs you can read.** A larger bank needs more than
  one chain and more than one adapter.

Do not poll a chain that has a master on it. Two things asking at once
collide. In a test with a pack at address 0 and our reader running, the
master flooded the bus, the other packs dropped to one good reply in five or
none, and the master never answered for itself. If an inverter or a comm hub
needs a master on that chain, use `listen` and never `scan`.

## Traps

**Packs fresh out of the box all have the same address.** Ours had never had
their DIP switches set. Several acted as master at once and every one
answered as address 1. On the wire that is replies landing on top of each
other: in 90 seconds, not one frame with a good checksum, and a stream of
short error frames. The fix is physical: give every pack on a chain its own
address.

**A pack that is not on the DC bus still answers.** With its breaker open, or
after its own protection has cut it off, a pack keeps answering on the comm
chain for days. It shows 0 A and a voltage that drifts away from the others.
If you average state of charge over every pack that answers, a disconnected
pack at 1% drags the figure down and hides that part of the bank is gone.
`off_bus()` picks these out: no current, and a volt or more away from the
packs that are carrying current. After a deep discharge two of ours sat like
this, sagging about 0.3 V a day, and stopped answering a few days later.

**Some firmware reports 0.00 A at light load.** Our packs that report
firmware 3.15 and 3.17 show exactly 0.00 A while their remaining capacity
visibly falls; the others report currents down to hundredths of an amp. Do
not treat 0.00 A as "idle" on its own, and do not use the sum of pack
currents as the bank current.

**A few packs do not stand in for the bank's current.** With part of a bank
on the chain, the read packs' share of the current swings from nothing to
well over a fair share within a day. Their state of charge does follow the
bank's (ours stayed within a few points of it over a night). Scale state of
charge to the whole bank if you must; take power from the inverter.

**RS485 adapters often hear themselves.** The reply buffer may start with
your own request. `Bus.ask()` drops it.

**Low voltage is the one to watch.** Not a protocol matter, but the reason to
read the packs at all: the lowest cell (offset 74) tells you about a pack
heading for its cut-off long before the pack voltage does.
