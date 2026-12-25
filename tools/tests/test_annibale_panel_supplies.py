# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from annibale_board import AVDD, VDDD, check_panel_supplies
from annibale_fdt import Fdt


def words(*args):
    return struct.pack('>' + 'I' * len(args), *args)


class PanelSupplyTest(unittest.TestCase):
    def setUp(self):
        tree = Fdt.__new__(Fdt)
        tree.nodes = {'/': {}, '/soc': {}, '/soc/pinctrl@f000000': {'phandle': words(2)}}
        for path, name, compatible, uv in [
                (AVDD, b'display_panel_avdd\0', b'qti-regulator-fixed\0', 5500000),
                (VDDD, b'display_panel_vddd\0', b'regulator-fixed\0', 1100000)]:
            tree.nodes[path] = {'regulator-name': name, 'compatible': compatible,
                                'regulator-min-microvolt': words(uv), 'regulator-max-microvolt': words(uv),
                                'regulator-boot-on': b'', 'enable-active-high': b''}
        tree.nodes[AVDD].update({'phandle': words(1), 'proxy-supply': words(1),
                                 'qcom,proxy-consumer-enable': b''})
        tree.nodes[VDDD]['gpio'] = words(2, 120, 0)
        self.tree = tree

    def test_reject_gpio_on_proxy(self):
        check_panel_supplies(self.tree)
        for key in ('gpio', 'gpios', 'enable-gpio', 'enable-gpios'):
            self.tree.nodes[AVDD][key] = words(3, 11, 0)
            with self.assertRaisesRegex(ValueError, 'AVDD'):
                check_panel_supplies(self.tree)
            del self.tree.nodes[AVDD][key]

    def test_reject_wrong_ref_and_pin(self):
        self.tree.nodes[AVDD]['proxy-supply'] = words(2)
        with self.assertRaisesRegex(ValueError, 'AVDD'):
            check_panel_supplies(self.tree)
        self.tree.nodes[AVDD]['proxy-supply'] = words(1)
        for wrong in (words(1, 120, 0), words(2, 11, 0), words(2, 120, 1), words(2)):
            self.tree.nodes[VDDD]['gpio'] = wrong
            with self.assertRaisesRegex(ValueError, 'VDDD'):
                check_panel_supplies(self.tree)
