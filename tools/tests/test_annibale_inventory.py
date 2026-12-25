# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from annibale_board import check_inventory
from annibale_fdt import Fdt


class InventoryTests(unittest.TestCase):
    ufs = '/soc/ufshc@1d84000'
    stats = '/soc/ram@c3f0000'
    aoss = '/soc/power-controller@c300000'

    def setUp(self):
        self.t = Fdt.__new__(Fdt)
        self.t.nodes = {
            '/': {}, '/soc': {}, '/memory': {'device_type': b'memory\0'},
            self.ufs: {'compatible': b'qcom,ufshc\0', 'status': b'ok\0',
                       'reg': bytes.fromhex('01d84000 00003000'), 'phandle': bytes.fromhex('00000021')},
            self.stats: {'compatible': b'qcom,rpmh-stats-v4\0', 'reg': bytes.fromhex('0c3f0000 00000400'),
                         'ss-name': b'modem\0adsp\0adsp_island\0cdsp\0apss\0',
                         'qcom,qmp': bytes.fromhex('00001234')},
            self.aoss: {'compatible': b'qcom,aoss-qmp\0', 'reg': bytes.fromhex('0c300000 00000400'),
                        'phandle': bytes.fromhex('00001234')},
        }

    def test_primary_and_optional_bootloader_fields(self):
        nodes = self.t.nodes
        check_inventory(self.t)
        nodes['/memory']['ddr_size'] = bytes.fromhex('00000010')
        other = nodes['/soc/ufshc@2'] = {'compatible': b'qcom,ufshc\0', 'status': b'disabled\0'}
        check_inventory(self.t)
        other['status'] = b'okay\0'
        with self.assertRaisesRegex(ValueError, 'primary UFS'):
            check_inventory(self.t)
        other['secondary-storage'] = b''
        check_inventory(self.t)

    def test_reject_inactive_parent_and_wrong_provider_data(self):
        for path, key, bad in [
                ('/soc', 'status', b'disabled\0'), ('/memory', 'device_type', b'other\0'),
                (self.ufs, 'reg', bytes(4)), (self.ufs, 'secondary-storage', b''),
                (self.stats, 'ss-name', b'modem\0'), (self.stats, 'reg', bytes(8)),
                (self.stats, 'compatible', b'qcom,rpmh-stats-v3\0'), (self.aoss, 'reg', bytes(8)),
                (self.aoss, 'compatible', b'qcom,qmp-mbox\0'), (self.aoss, 'status', b'disabled\0')]:
            with self.subTest(path=path, key=key):
                original = self.t.nodes[path]
                self.t.nodes[path] = {**original, key: bad}
                with self.assertRaises(ValueError):
                    check_inventory(self.t)
                self.t.nodes[path] = original

    def test_qmp_uses_the_typed_phandle(self):
        props = self.t.nodes[self.stats]
        for ref in (b'', bytes(3), bytes(4), bytes(8), self.t.nodes[self.ufs]['phandle']):
            props['qcom,qmp'] = ref
            with self.assertRaises(ValueError):
                check_inventory(self.t)
        props['qcom,qmp'] = self.t.nodes[self.aoss]['phandle'] = bytes.fromhex('0000004a')
        check_inventory(self.t)
