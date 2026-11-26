"""Tests with replies recorded from real packs and a stand-in for the serial port.

    python3 -m unittest discover -s tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import lifepower4 as lp

# The INFO part of three real data replies (90 hex characters each), read 2026-11-26.
REAL = {
    1: "00149500C20BA50BA500CF03DE400000000000000000000000001826AC01270325040CE10E0CD9000BA5030B9B",
    7: "0014A400000BA50B9B01270380000000000000000000000000001823000145030F090CEB030CE3000B9B000B9B",
    15: "00149F009D0B9B0B9B015C03E4000000000000000000000000001826E8008103280F0CE7000CE2000B9B020B91",
}


def reply(address, info):
    """A whole data reply as a pack sends it."""
    body = "%02X%02X4A88%s%s" % (0x20, address, lp.length_field(info), info)
    return ("~%s%s\r" % (body, lp.checksum(body))).encode()


class Port:
    """Packs on a wire: answers the data poll for the addresses it holds."""

    def __init__(self, packs, echo=False, garble=()):
        self.packs, self.echo, self.garble = dict(packs), echo, set(garble)
        self.out, self.sent = b"", []

    def reset_input_buffer(self):
        self.out = b""

    def write(self, data):
        self.sent.append(bytes(data))
        if self.echo:
            self.out += bytes(data)
        adr = int(data[3:5], 16)
        if adr in self.packs:
            r = reply(adr, self.packs[adr])
            if adr in self.garble:
                self.garble.discard(adr)             # the first answer is damaged, the next is fine
                r = r[:40] + b"X" + r[41:]
            self.out += r

    def read(self, size=64):
        d, self.out = self.out[:size], self.out[size:]
        return d

    def close(self):
        pass


class Frames(unittest.TestCase):
    def test_the_poll_is_the_frame_the_packs_use(self):
        self.assertEqual(lp.frame(1), b"~20014A88E00200FD21\r")
        self.assertEqual(lp.frame(15), b"~200F4A88E00200FD0C\r")

    def test_length_field(self):
        self.assertEqual(lp.length_field("00"), "E002")
        self.assertEqual(lp.length_field("0" * 90), "105A")      # what a data reply carries

    def test_checksum(self):
        self.assertTrue(lp.checksum_ok("20014A88E00200FD21"))
        self.assertFalse(lp.checksum_ok("20014A88E00200FD22"))
        self.assertFalse(lp.checksum_ok("zz"))

    def test_split_drops_noise(self):
        buf = b"\x00junk" + lp.frame(1) + b"half~2001" + lp.frame(2) + b"~tail"
        self.assertEqual(lp.split(buf), ["20014A88E00200FD21", "2001~20024A88E00200FD20"])


class Decode(unittest.TestCase):
    def pack(self, address):
        return lp.decode(reply(address, REAL[address])[1:-1].decode())

    def test_a_real_reply(self):
        p = self.pack(1)
        self.assertEqual((p["id"], p["v"], p["a"]), (1, 52.69, 1.94))
        self.assertEqual((p["rem_ah"], p["full_ah"], p["soc"]), (20.7, 99.0, 20.9))
        self.assertEqual((p["cycles"], p["fw"]), (295, "3.37"))
        self.assertEqual((p["cell_max_mv"], p["cell_max_no"], p["cell_min_mv"], p["cell_min_no"]), (3297, 4, 3289, 14))
        self.assertEqual((p["temp_max_c"], p["temp_min_c"]), (25.0, 24.0))
        self.assertEqual(p["flag"], "00")

    def test_other_firmware(self):
        self.assertEqual(self.pack(7)["fw"], "3.15")
        self.assertEqual(self.pack(15)["fw"], "3.40")
        self.assertEqual(self.pack(7)["a"], 0.0)

    def test_discharge_is_negative(self):
        info = REAL[1][:6] + "FF38" + REAL[1][10:]              # -2.00 A
        self.assertEqual(lp.decode(reply(1, info)[1:-1].decode())["a"], -2.0)

    def test_not_a_data_reply(self):
        good = reply(1, REAL[1])[1:-1].decode()
        self.assertIsNone(lp.decode(good[:-1] + ("0" if good[-1] != "0" else "1")))   # bad checksum
        self.assertIsNone(lp.decode(good[:50]))
        self.assertIsNone(lp.decode(lp.frame(1)[1:-1].decode()))

    def test_broadcast(self):
        info = "06" + "0CEB" + "0CD9" + "035C" + "0000" + "FB50" + "14A7" + "1495"
        body = "20FF4AB0" + lp.length_field(info) + info
        b = lp.decode_broadcast(body + lp.checksum(body))
        self.assertEqual((b["packs"], b["cell_max_mv"], b["cell_min_mv"], b["soc"]), (6, 3307, 3289, 86.0))
        self.assertEqual((b["a"], b["pack_max_v"], b["pack_min_v"]), (-12.0, 52.87, 52.69))


class Reading(unittest.TestCase):
    def test_scan_finds_the_packs_that_answer(self):
        port = Port(REAL)
        bus = lp.Bus(port, wait=0.01)
        self.assertEqual([p["id"] for p in bus.scan()], [1, 7, 15])
        self.assertTrue(all(s[5:9] == b"4A88" for s in port.sent))      # only ever the data poll

    def test_adapter_echo_is_ignored(self):
        self.assertEqual(lp.Bus(Port(REAL, echo=True), wait=0.01).read_pack(7)["id"], 7)

    def test_a_damaged_reply_is_asked_for_again(self):
        self.assertEqual(lp.Bus(Port(REAL, garble=[1]), wait=0.01).read_pack(1)["id"], 1)

    def test_a_silent_address(self):
        self.assertIsNone(lp.Bus(Port(REAL), wait=0.01).read_pack(2))

    def test_an_answer_from_the_wrong_address_is_not_taken(self):
        port = Port({2: REAL[1]})
        port.write = lambda data, w=port.write: w(data.replace(b"~2003", b"~2002"))
        self.assertIsNone(lp.Bus(port, wait=0.01).read_pack(3))

    def test_cli_scan(self):
        self.assertEqual(lp.main(["scan", "--json"], port=Port(REAL)), 0)
        self.assertEqual(lp.main(["scan"], port=Port({})), 1)


class OffBus(unittest.TestCase):
    def packs(self, *rows):
        return [dict(id=i, v=v, a=a, rem_ah=50.0, full_ah=100.0, soc=50.0, cell_max_mv=3300, cell_min_mv=3290,
                     temp_max_c=25.0, temp_min_c=24.0) for i, v, a in rows]

    def test_a_pack_with_no_current_and_a_stray_voltage_is_off(self):
        packs = self.packs((1, 52.8, 2.0), (2, 47.7, 0.0), (3, 52.8, 1.9))
        self.assertEqual(lp.off_bus(packs), [2])
        self.assertEqual(lp.summarize(packs)["packs_off"], [2])
        self.assertEqual(lp.summarize(packs)["full_ah"], 200.0)

    def test_resting_packs_at_bus_voltage_are_on(self):
        self.assertEqual(lp.off_bus(self.packs((1, 52.8, 2.0), (2, 52.8, 0.0))), [])

    def test_nothing_is_flagged_with_no_current_anywhere(self):
        self.assertEqual(lp.off_bus(self.packs((1, 52.8, 0.0), (2, 47.7, 0.0))), [])
        self.assertEqual(lp.off_bus(self.packs((1, 52.8, 0.0), (2, 47.7, 0.0)), bus_v=52.8), [2])

    def test_never_every_pack(self):
        self.assertEqual(lp.off_bus(self.packs((1, 47.0, 0.0), (2, 47.7, 0.0)), bus_v=52.8), [])


if __name__ == "__main__":
    unittest.main()
