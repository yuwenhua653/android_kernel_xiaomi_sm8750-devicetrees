# SPDX-License-Identifier: GPL-2.0-only
"""Validate Annibale thermal selectors, cooling routes and the battery monitor."""
from copy import copy
from struct import pack

from annibale_board import active
from annibale_dt_equivalence import phandles, require
from annibale_fdt import cells


ZONES = '/soc/thermal-zones/'
BCL_SOC = '/soc/qcom,spmi@c42d000/qcom,pmih010x@7/bcl-soc'
GPU = '/soc/qcom,kgsl-3d0@3d00000'
TSENS = ('/soc/tsens0@c228000', '/soc/tsens1@c229000', '/soc/tsens2@c22a000')
NO_LIMIT = 0xffffffff


def check_thermal(tree, base):
    """Check final FDTs by resolved node identity, independent of phandle numbering."""
    nodes = tree.nodes
    handles = phandles(tree)
    children = {}
    for path in nodes:
        if path.startswith(ZONES):
            parent, _, name = path.rpartition('/')
            children.setdefault(parent, []).append(name)

    def node(path):
        require(path in nodes and active(nodes, path), 'missing or disabled thermal node: ' + path)
        return nodes[path]

    def values(path, key):
        raw = node(path).get(key)
        require(raw and len(raw) % 4 == 0, f'missing or malformed {path}:{key}')
        return cells(raw)

    def check(path, key, *expected):
        require(values(path, key) == list(expected), f'thermal value mismatch: {path}:{key}')

    def link(path, key, target, *args):
        refs = values(path, key)
        require(handles.get(refs[0]) == target and refs[1:] == list(args),
                f'thermal reference mismatch: {path}:{key}')
        node(target)

    def zone(name, sensor, args, delay):
        path = ZONES + name
        check(path, 'polling-delay', 0)
        check(path, 'polling-delay-passive', delay)
        require('thermal-governor' not in node(path), 'unexpected thermal governor: ' + path)
        link(path, 'thermal-sensors', sensor, *args)
        check(sensor, '#thermal-sensor-cells', len(args))
        return path

    def trips(path, entries):
        parent = path + '/trips'
        node(parent)
        require(children.get(parent) == [t[0] for t in entries], 'thermal trip list: ' + path)
        for name, temp, hyst, kind in entries:
            trip = parent + '/' + name
            check(trip, 'temperature', temp)
            check(trip, 'hysteresis', hyst)
            require(node(trip).get('type') == kind + b'\0', 'thermal trip type: ' + trip)

    def maps(path, entries):
        parent = path + '/cooling-maps'
        require(set(children.get(parent, ())) == {m[0] for m in entries},
                'thermal map list: ' + path)
        for name, trip, target, low, high in entries:
            mapping = parent + '/' + name
            link(mapping, 'trip', path + '/trips/' + trip)
            link(mapping, 'cooling-device', target, low, high)
            check(target, '#cooling-cells', 2)

    # Stock and ordinary Kbuild expose a single pair. The revision overlay
    # declares all four SoC IDs, with the selected base choosing the TP bit.
    tp = '-tp' in base
    revision = 0x20000 if base.endswith('-v2') else 0x10000
    require(base in ('sun', 'sun-v2', 'sun-tp', 'sun-tp-v2',
                     'sunp', 'sunp-v2', 'sunp-tp', 'sunp-tp-v2'),
            'unknown thermal selector')
    soc = (639 if base.startswith('sunp') else 618) | (0x1000000 if tp else 0)
    ids = values('/', 'qcom,msm-id')
    group = {(s, revision) for s in (618, 639, 0x100026a, 0x100027f)}
    require(ids == [soc, revision] or
            (len(ids) == 8 and set(zip(ids[::2], ids[1::2])) == group),
            'thermal selector mismatch: ' + base)

    # This zone only reports depletion to userspace. There is no 90% trip
    # and no kernel cooling action for it on Annibale.
    socd = zone('socd', BCL_SOC, (), 100)
    require(node(BCL_SOC).get('compatible') == b'qcom,msm-bcl-soc\0', 'wrong SOC sensor')
    trips(socd, [('thermal-hal-trip', 100, 0, b'passive'),
                 ('thermal-engine-trip', 100, 0, b'passive')])
    maps(socd, [])

    for sensor in TSENS:
        require(node(sensor).get('compatible') == b'qcom,tsens-v2\0', 'wrong TSENS: ' + sensor)
    engine = ('thermal-engine-config', 135000, 5000, b'passive')
    hal = ('thermal-hal-config', 105000 if tp else 95000, 5000, b'passive')
    reset = ('reset-mon-cfg', 125000 if tp else 115000, 0, b'hot')

    # Nine channels throttle the cluster. The other seven still pause
    # individual cores. Every channel has a separate hotplug stage.
    for cpu in range(8):
        cluster, core = (0, cpu) if cpu < 6 else (1, cpu - 6)
        first = '/cpus/cpu@10000' if cluster else '/cpus/cpu@0'
        cpu_node = f'/cpus/cpu@{cluster * 0x10000 + core * 0x100:x}'
        link(cpu_node, 'clocks', '/soc/qcom,scmi/protocol@13', cluster)
        hotplug = f'/soc/qcom,cpu-hotplug/cpu{cpu}-hotplug'
        link(hotplug, 'qcom,cpu', cpu_node)
        for channel in (0, 1):
            freq = cpu in (2, 4, 6, 7) or (cpu == 0 and channel == 0)
            path = zone(f'cpu-{cluster}-{core}-{channel}', TSENS[cluster],
                        (2 * core + channel + 1,), 4 if freq else 0)
            trip = f'cpu{cpu}-emerg{channel}'
            limit = (95000 if freq else 118000) if tp else 108000
            trips(path, [engine, hal, (trip + '-cfg', limit, 8000, b'passive'),
                         (trip + '-1-cfg', 120000 if tp else 110000, 10000, b'passive'),
                         reset])
            target = first if freq else f'/soc/qcom,cpu-pause/cpu{cpu}-pause'
            if not freq:
                link(target, 'qcom,cpus', cpu_node)
            bound = NO_LIMIT if freq else 1
            name = f'cpu{cluster}{core}{channel}_cdev'
            maps(path, [(name, trip + '-cfg', target, bound, bound),
                        (name + '1', trip + '-1-cfg', hotplug, 1, 1)])

    require(b'qcom,kgsl-3d0' in node(GPU).get('compatible', b'').split(b'\0'),
            'wrong GPU cooling provider')
    for index in range(8):
        path = zone(f'gpuss-{index}', TSENS[2], (index + 1,), 4)
        trips(path, [engine, hal, ('tj_cfg', 95000, 5000, b'passive'), reset])
        maps(path, [(f'gpu{index}_cdev', 'tj_cfg', GPU, 0, NO_LIMIT)])


def check_thermal_rejections(tree, base):
    """Inject one fault per copy of a previously validated merged tree."""
    def reject(path, key, value, message):
        bad = copy(tree)
        bad.nodes = tree.nodes.copy()
        bad.nodes[path] = {**tree.nodes.get(path, {}), key: value}
        try:
            check_thermal(bad, base)
        except ValueError as exc:
            if message not in str(exc):
                raise
        else:
            raise ValueError(f'accepted invalid thermal binding: {path}:{key}')

    cpu = ZONES + 'cpu-0-0-0'
    cpu_map = cpu + '/cooling-maps/cpu000_cdev'
    gpu = ZONES + 'gpuss-7'
    soc = ZONES + 'socd'
    reject('/', 'qcom,msm-id', bytes(8), 'selector mismatch')
    reject(soc + '/trips/socd-trip', 'temperature', pack('>I', 90), 'thermal trip list')
    reject(soc + '/cooling-maps/socd_gpu0', 'cooling-device',
           tree.nodes[GPU]['phandle'] + pack('>II', 4, 4), 'thermal map list')
    reject(soc, 'thermal-sensors', tree.nodes[TSENS[0]]['phandle'], 'reference mismatch')
    reject(soc + '/trips/thermal-hal-trip', 'temperature', pack('>I', 90), 'value mismatch')
    reject(cpu, 'polling-delay-passive', bytes(4), 'value mismatch')
    reject(cpu, 'thermal-sensors', tree.nodes[TSENS[0]]['phandle'] + pack('>I', 2),
           'reference mismatch')
    reject(cpu + '/trips/cpu0-emerg0-cfg', 'temperature', pack('>I', 118000), 'value mismatch')
    reject(cpu_map, 'cooling-device', tree.nodes['/soc/qcom,cpu-pause/cpu0-pause']['phandle'] +
           pack('>II', 1, 1), 'reference mismatch')
    reject(cpu_map, 'trip', tree.nodes[cpu_map + '1']['trip'], 'reference mismatch')
    reject('/cpus/cpu@10000', 'status', b'disabled\0', 'disabled thermal node')
    reject(gpu + '/trips/tj_cfg', 'temperature', pack('>I', 105000), 'value mismatch')
    reject(gpu + '/trips/tj_cfg', 'hysteresis', bytes(4), 'value mismatch')
    reject(gpu + '/cooling-maps/gpu7_cdev', 'cooling-device',
           tree.nodes[GPU]['phandle'] + pack('>II', 1, NO_LIMIT), 'reference mismatch')
