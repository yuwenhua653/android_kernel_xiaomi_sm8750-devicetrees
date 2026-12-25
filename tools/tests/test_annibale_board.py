# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from annibale_board import fixed_regions
from annibale_fdt import Fdt, board_source
from build_annibale_dt_images import BASES


class BoardTests(unittest.TestCase):
    def setUp(self):
        self.t = Fdt.__new__(Fdt)
        two = struct.pack('>I', 2)
        self.t.nodes = {'/': {}, '/reserved-memory': {
            '#address-cells': two, '#size-cells': two, 'ranges': b''}}
        self.a = '/reserved-memory/a'
        self.b = '/reserved-memory/b'
        self.t.nodes[self.a] = {'reg': struct.pack('>QQ', 0xf8800000, 0x3800000)}
        self.t.nodes[self.b] = {'reg': struct.pack('>QQ', 0xfc000000, 0x400000)}

    def test_adjacent(self):
        self.assertEqual(len(fixed_regions(self.t)), 2)

    def test_overlap_in_second_tuple(self):
        self.t.nodes[self.b]['reg'] += struct.pack('>QQ', 0xfbffffff, 1)
        with self.assertRaisesRegex(ValueError, 'overlapping'):
            fixed_regions(self.t)

    def test_inactive_region(self):
        self.t.nodes[self.b] = dict(self.t.nodes[self.a], status=b'disabled\0')
        self.assertEqual(len(fixed_regions(self.t)), 1)
        self.t.nodes[self.b]['status'] = b'ok\0'
        with self.assertRaisesRegex(ValueError, 'overlapping'):
            fixed_regions(self.t)

    def test_high_addresses_and_placeholders(self):
        self.t.nodes[self.b]['reg'] = struct.pack('>QQQQ', 0, 0, 0x1f8800000, 0x3800000)
        self.assertEqual(fixed_regions(self.t)[1][0], 0x1f8800000)

    def test_malformed_and_overflow(self):
        for raw in (b'', bytes(8), struct.pack('>QQ', (1 << 64) - 1, 2)):
            self.t.nodes[self.b]['reg'] = raw
            with self.assertRaises(ValueError):
                fixed_regions(self.t)

    def test_modem_wrappers_are_sun_only(self):
        for name, (soc, _) in BASES.items():
            source = board_source(name)
            self.assertEqual(source, 'annibale-' + name + '.dts')
            text = (Path(__file__).resolve().parents[2] / 'qcom' / source).read_text()
            self.assertIn('"annibale-vm.dtsi"', text)
            self.assertEqual('"mm/hw_fence/sun-hw-fence.dtsi"' in text, "-tp" not in name)
            self.assertEqual('"annibale-sun-peripherals.dtsi"' in text, soc in (618, 0x100026a))
        self.assertEqual(board_source('audio/sun-audio'), 'audio/sun-audio.dts')
