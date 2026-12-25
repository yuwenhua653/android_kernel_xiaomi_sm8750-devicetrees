# SPDX-License-Identifier: GPL-2.0-only
"""Verify merged Annibale memory ownership, VM routing and USB-C devices."""
from annibale_dt_equivalence import phandles, require
from annibale_fdt import cells


def active(nodes, path):
    while True:
        if nodes[path].get('status', b'okay\0') not in (b'okay\0', b'ok\0'):
            return False
        if path == '/':
            return True
        path = path.rpartition('/')[0] or '/'


def fixed_regions(tree):
    nodes = tree.nodes
    base = '/reserved-memory'
    props = nodes[base]
    require(active(nodes, base) and cells(props['#address-cells']) == [2] and
            cells(props['#size-cells']) == [2] and props.get('ranges') == b'',
            'unexpected reserved-memory layout')
    fixed = []
    for path in tree.children(base):
        if not active(nodes, path) or 'reg' not in nodes[path]:
            continue
        raw = nodes[path]['reg']
        require(raw and len(raw) % 16 == 0, 'malformed reserved-memory reg: ' + path)
        for i in range(0, len(raw), 16):
            start = int.from_bytes(raw[i:i+8], 'big')
            size = int.from_bytes(raw[i+8:i+16], 'big')
            if size:  # Bootloader placeholders have zero length.
                require(start + size <= 1 << 64, 'address overflow: ' + path)
                fixed.append((start, start + size, path))
    fixed.sort()
    for left, right in zip(fixed, fixed[1:]):
        require(left[1] <= right[0], f'overlapping reservations: {left[2]} and {right[2]}')
    return fixed


def check_memory(tree):
    nodes = tree.nodes
    fixed = fixed_regions(tree)
    base = '/reserved-memory/'
    ui = base + 'trust_ui_vm_region@f3800000'
    oem = base + 'oem_vm_region@f8800000'
    shm = base + 'shm@fc000000'
    comm = base + 'vm_comm_mem_region'
    dump = base + 'dump_display_region@81cf4000'
    dsp = base + 'adspslpi_region@9ee00000'
    xbl = base + 'xbl_ramdump_region@b8000000'
    log = base + 'ramoops@a3500000'
    expected = ((ui, 0xf3800000, 0x5000000), (oem, 0xf8800000, 0x3800000),
                (shm, 0xfc000000, 0x400000), (dump, 0x81cf4000, 0x800),
                (dsp, 0x9ee00000, 0x4580000), (xbl, 0xb8000000, 0x200000),
                (log, 0xa3500000, 0x400000))
    for path, start, size in expected:
        require([r for r in fixed if r[2] == path] == [(start, start + size, path)],
                'incorrect reserved range: ' + path)
    require(len(fixed) == 47, 'unexpected fixed reservation count')
    for path in (oem, shm, dump, dsp, xbl):
        n = nodes[path]
        require(n.get('no-map') == b'' and 'reusable' not in n and
                b'shared-dma-pool' not in n.get('compatible', b'').split(b'\0'),
                'unsafe reservation: ' + path)
    for path in (ui, comm):
        n = nodes[path]
        require(active(nodes, path) and n.get('reusable') == b'' and 'no-map' not in n and
                b'shared-dma-pool' in n.get('compatible', b'').split(b'\0'),
                'missing reusable pool: ' + path)
    for path in (ui, oem, comm):
        require(cells(nodes[path]['alignment']) == [0, 0x400000], 'unexpected alignment: ' + path)
    require('reg' not in nodes[comm] and cells(nodes[comm]['size']) == [0, 0x800000] and
            cells(nodes[comm]['alloc-ranges']) == [0, 0, 0, 0xffffffff], 'incorrect VM pool')
    display = base + 'non_secure_display_region'
    require(active(nodes, display) and cells(nodes[display]['size']) == [0, 0xfc00000],
            'incorrect display heap')
    backends = [p for p, n in nodes.items() if
                {b'ramoops', b'qcom,ramoops'}.intersection(n.get('compatible', b'').split(b'\0'))
                and active(nodes, p)]
    require(backends == [log] and nodes[log]['compatible'] == b'ramoops\0' and
            'no-map' not in nodes[log] and
            cells(nodes[log]['pmsg-size']) == cells(nodes[log]['console-size']) == [0x200000],
            'invalid or competing persistent log backend')
    ph = phandles(tree)
    for index, region in enumerate((ui, oem)):
        path = '/soc/gh-secure-vm-loader@' + str(index)
        n = nodes[path]
        require(active(nodes, path) and b'qcom,gh-secure-vm-loader' in n['compatible'].split(b'\0')
                and [ph.get(x) for x in cells(n['memory-region'])] == [region, comm],
                'invalid Gunyah loader: ' + path)
        if index:
            require('virtio-backends' not in n, 'unexpected OEMVM virtio backend')
        else:
            wanted = [tree.symbol(f'trust_ui_vm_virt_be{i}') for i in range(3)]
            require([ph.get(x) for x in cells(n['virtio-backends'])] == wanted,
                    'incorrect trustedvm virtio backends')
    channels = [p for p, n in nodes.items() if
                b'xiaomi,mitee-hlos-ipc' in n.get('compatible', b'').split(b'\0') and active(nodes, p)]
    require(len(channels) == 1, 'expected one MiTEE channel')
    n = nodes[channels[0]]
    require([ph.get(x) for x in cells(n['shared-buffer'])] == [shm] and
            cells(n['gunyah-shm-label']) == cells(nodes[shm]['gunyah-label']) == [3] and
            cells(n['peer-name']) == [4] and n.get('xiaomi,master') == b'', 'invalid MiTEE channel')


def check_inventory(tree):
    """Resolve the UFS and RPMh providers used by mi_memory and mi_power."""
    nodes = tree.nodes

    def enabled(compatible):
        return [p for p, props in nodes.items()
                if compatible in props.get('compatible', b'').split(b'\0') and active(nodes, p)]

    # The driver ignores secondary controllers and does not use a fixed instance ID.
    primary = [p for p in enabled(b'qcom,ufshc') if 'secondary-storage' not in nodes[p]]
    require(primary == ['/soc/ufshc@1d84000'], 'expected one primary UFS controller')
    require(nodes[primary[0]].get('reg', b'')[:8] == bytes.fromhex('01d84000 00003000'),
            'unexpected UFS host window')
    # DDR identity and size are optional bootloader additions to /memory.
    require(nodes.get('/memory', {}).get('device_type') == b'memory\0', 'missing memory node')

    stats = enabled(b'qcom,rpmh-stats-v4')
    require(stats == ['/soc/ram@c3f0000'], 'unexpected RPMh statistics provider')
    record = nodes[stats[0]]
    require(record.get('reg') == bytes.fromhex('0c3f0000 00000400'),
            'unexpected RPMh statistics window')
    require(record.get('ss-name') == b'modem\0adsp\0adsp_island\0cdsp\0apss\0',
            'unexpected RPMh subsystem list')
    ref = record.get('qcom,qmp', b'')
    require(len(ref) == 4, 'invalid statistics QMP reference')
    supplier = phandles(tree).get(cells(ref)[0])
    require(supplier == '/soc/power-controller@c300000' and
            supplier in enabled(b'qcom,aoss-qmp') and
            nodes[supplier].get('reg', b'')[:8] == bytes.fromhex('0c300000 00000400'),
            'statistics QMP must resolve to the active AOSS controller')


AVDD = '/soc/display_gpio_regulator@1'
VDDD = '/soc/display_panel_vddd'


def check_panel_supplies(tree):
    nodes = tree.nodes
    tlmm = '/soc/pinctrl@f000000'
    ids = phandles(tree)

    def rail(path, name, compatible, uv):
        props = nodes.get(path, {})
        require(props and active(nodes, path) and props.get('regulator-name') == name and
                props.get('compatible') == compatible and 'regulator-boot-on' in props and
                'enable-active-high' in props and
                props.get('regulator-min-microvolt') == props.get('regulator-max-microvolt') ==
                uv.to_bytes(4, 'big'), 'wrong panel rail: ' + path)
        return props

    avdd = rail(AVDD, b'display_panel_avdd\0', b'qti-regulator-fixed\0', 5500000)
    proxy = avdd.get('proxy-supply', b'')
    require(len(proxy) == 4 and ids.get(cells(proxy)[0]) == AVDD and
            'qcom,proxy-consumer-enable' in avdd and
            not {'gpio', 'gpios', 'enable-gpios', 'enable-gpio'}.intersection(avdd),
            'invalid AVDD proxy or unexpected enable GPIO')
    vddd = rail(VDDD, b'display_panel_vddd\0', b'regulator-fixed\0', 1100000)
    gpio = vddd.get('gpio', b'')
    require(len(gpio) == 12 and ids.get(cells(gpio)[0]) == tlmm and active(nodes, tlmm) and
            cells(gpio)[1:] == [120, 0] and
            not {'gpios', 'enable-gpios', 'enable-gpio'}.intersection(vddd),
            'invalid VDDD enable GPIO')


def check_services(tree):
    check_panel_supplies(tree)
    check_inventory(tree)
    nodes = tree.nodes
    bus = tree.symbol('qupv3_se3_i2c')
    slots = [p for p in tree.children(bus) if active(nodes, p) and
             cells(nodes[p].get('reg', b'')) == [0x42]]
    require(len(slots) == 1 and nodes[slots[0]]['compatible'] == b'qcom,fsa4480-i2c\0',
            'expected exactly one FSA4480 at 0x42')
    wcd = tree.symbol('wcd_usbss')
    usb = nodes[tree.symbol('usb0')]
    require(not active(nodes, wcd) and not active(nodes, tree.symbol('wcd939x_codec')) and
            usb['qcom,wcd_usbss'] == nodes[wcd]['phandle'] and cells(usb['wcd_equ']) == [192],
            'unexpected USB-C switch or codec selection')
    for name in (b'qcom,msm-mmrm', b'qcom,logbuf-vendor-hooks'):
        matches = [p for p, n in nodes.items()
                   if name in n.get('compatible', b'').split(b'\0') and active(nodes, p)]
        require(len(matches) == 1, 'expected one enabled ' + name.decode())


def check_rejections(tree, base):
    """Exercise the guards on real merged trees without changing the input."""
    from copy import copy
    from annibale_data_check import check_data

    def reject(check, path, key, value, reason):
        bad = copy(tree)
        bad.nodes = tree.nodes.copy()
        bad.nodes[path] = {**tree.nodes[path], key: value}
        try:
            check(bad)
        except ValueError as exc:
            if reason not in str(exc):
                raise
        else:
            raise ValueError('accepted invalid board binding: ' + path + ':' + key)

    def data(t):
        check_data(t, base)

    reject(check_memory, '/reserved-memory/oem_vm_region@f7c00000', 'status', b'okay\0',
           'overlapping reservations')
    other = tree.nodes['/soc/gh-secure-vm-loader@0']['memory-region']
    reject(check_memory, '/soc/gh-secure-vm-loader@1', 'memory-region', other, 'invalid Gunyah')
    reject(check_memory, '/soc/gh-secure-vm-loader@1', 'virtio-backends',
           tree.nodes['/soc/gh-secure-vm-loader@0']['virtio-backends'], 'unexpected OEMVM')
    reject(check_inventory, '/soc/ufshc@1d84000', 'secondary-storage', b'', 'primary UFS')
    reject(check_inventory, '/soc/ram@c3f0000', 'reg', bytes.fromhex('0c3f0000 00000100'),
           'statistics window')
    reject(check_inventory, '/soc/ram@c3f0000', 'qcom,qmp', bytes(4), 'active AOSS')
    reject(check_inventory, '/soc/power-controller@c300000', 'status', b'disabled\0', 'active AOSS')
    reject(check_panel_supplies, AVDD, 'gpio', bytes(12), 'AVDD proxy')
    reject(check_panel_supplies, AVDD, 'proxy-supply', bytes(4), 'AVDD proxy')
    reject(check_panel_supplies, VDDD, 'gpio', bytes(12), 'VDDD enable')
    reject(check_panel_supplies, VDDD, 'regulator-min-microvolt', bytes(4), 'wrong panel rail')
    reject(check_services, tree.symbol('wcd_usbss'), 'status', b'okay\0', 'USB-C switch')
    reject(data, '/soc/ipclite/cam/ipclite_signal_2', 'interrupts', bytes(12), 'IPCLite signal')
    if not base.startswith('sunp'):
        sid = tree.nodes['/soc/qcom,ipa@3e00000/ipa_smmu_wlan']['iommus']
        reject(data, '/soc/qcom,rmnet-ipa', 'iommus', sid, 'conflicting IPA SID')
