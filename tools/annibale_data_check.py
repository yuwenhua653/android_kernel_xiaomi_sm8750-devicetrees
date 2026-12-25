# SPDX-License-Identifier: BSD-3-Clause
"""Check SUN-only modem bindings and the common Qualcomm IPCLite channels."""
from annibale_fdt import cells
from annibale_dt_equivalence import phandles, require


def check_data(tree, base):
    nodes = tree.nodes

    def value(path, key):
        return cells(nodes[path][key])

    def handle(symbol):
        return value(tree.symbol(symbol), 'phandle')

    def enabled(path):
        while path:
            if nodes[path].get('status', b'okay\0') not in (b'ok\0', b'okay\0'):
                return False
            path = path.rpartition('/')[0]
        return True

    ipcc = tree.symbol('ipcc_compute_l0')
    require(enabled(ipcc) and enabled('/soc/ipclite'), 'IPCLite or IPCC disabled')
    require(value(ipcc, 'reg') == [0x443000, 0x1000] and
            value(ipcc, 'interrupts') == [0, 230, 4], 'invalid compute L0 controller')
    require(value('/soc/ipclite', 'memory-region') == handle('global_sync_mem') and
            value('/soc/ipclite', 'hwlocks') == handle('tcsr_mutex') + [11],
            'IPCLite memory or hwlock changed')
    for peer, pid, client in (('apss', 0, 8), ('cdsp', 5, 6), ('cvp', 6, 10), ('cam', 7, 11)):
        path = '/soc/ipclite/' + peer
        require(value(path, 'qcom,remote-pid') == [pid] and len(tree.children(path)) == 6,
                'IPCLite peer or signal count changed: ' + peer)
        for i in range(6):
            sig = path + '/ipclite_signal_' + str(i)
            target = 0xf000 if peer == 'apss' and i == 1 else client
            require(enabled(sig) and value(sig, 'index') == [i] and
                    value(sig, 'mboxes') == handle('ipcc_compute_l0') + [target, i] and
                    value(sig, 'interrupt-parent') == handle('ipcc_compute_l0') and
                    value(sig, 'interrupts') == [target, i, 1], 'IPCLite signal mismatch: ' + sig)

    sun = base in ('sun', 'sun-v2', 'sun-tp', 'sun-tp-v2')
    require(sun or base in ('sunp', 'sunp-v2', 'sunp-tp', 'sunp-tp-v2'),
            'unknown Annibale base selector')
    soc = (618 if sun else 639) | (0x1000000 if '-tp' in base else 0)
    rev = 0x20000 if base.endswith('-v2') else 0x10000
    ids = value('/', 'qcom,msm-id')
    require((soc, rev) in set(zip(ids[::2], ids[1::2])), 'base selector absent from merged tree')
    ipa = '/soc/qcom,ipa@3e00000'
    smem = '/soc/smem_mailbox'
    for path in (ipa, smem, '/soc/qcom,qbt_handler', '/soc/qcom,msm_gsi', '/soc/qcom,rmnet-ipa'):
        require((path in nodes) == sun and (not sun or enabled(path)), 'wrong variant: ' + path)
    if not sun:
        return
    require(value(smem, 'qcom,smem-states') == handle('smp2p_smem_mailbox_1_out') + [0] and
            value(smem, 'interrupts-extended') ==
            sum((handle('smp2p_smem_mailbox_1_in') + [i, 0] for i in range(4)), []),
            'SMEM mailbox routing changed')
    require(value(ipa, 'memory-regions') == handle('ipa_gsi_mem') and
            value(ipa, 'qcom,ipa-hw-ver') == [24] and
            value(ipa, 'interrupts') == [0, 655, 4, 0, 432, 4], 'invalid SUN IPA routing')
    ap = ipa + '/ipa_smmu_ap'
    require(value(ap, 'qcom,additional-mapping') == [0x14683000, 0x14683000, 0x2000] and
            value(ap, 'qcom,ipa-q6-smem-size') == [55296], 'missing SUN IPA AP overrides')
    contexts = {0x4a0: 'ap', 0x4a1: 'wlan', 0x4a2: 'uc', 0x4a4: '11ad'}
    by_handle = phandles(tree)
    for sid, name in contexts.items():
        p = ipa + '/ipa_smmu_' + name
        require(enabled(p) and value(p, 'iommus') == handle('apps_smmu') + [sid, 0],
                'IPA SMMU mismatch: ' + name)
    for path, props in nodes.items():
        if 'iommus' not in props or not enabled(path):
            continue
        stream = cells(props['iommus'])
        while stream:
            provider = by_handle[stream[0]]
            size, = value(provider, '#iommu-cells')
            require(len(stream) > size, 'truncated SMMU specifier: ' + path)
            if provider == tree.symbol('apps_smmu'):
                sid, mask = stream[1:1 + size]
                for wanted, name in contexts.items():
                    if not ((sid ^ wanted) & ~mask):
                        require(path == ipa + '/ipa_smmu_' + name, 'conflicting IPA SID: ' + path)
            stream = stream[1 + size:]


def check_fence(tree, base):
    """The SUN hardware fence is wired on the primary thermal profile only."""
    from annibale_board import active
    nodes = tree.nodes
    fence = '/soc/qcom,hw-fence'
    child = fence + '/hw_fence@1'
    expected = '-tp' not in base
    for path, kind in ((fence, b'qcom,msm-hw-fence'), (child, b'qcom,msm-hw-fence-mem')):
        matches = [p for p, n in nodes.items() if kind in n.get('compatible', b'').split(b'\0')
                   and active(nodes, p)]
        require(matches == ([path] if expected else []), 'wrong HW fence selector: ' + base)
    if not expected:
        return

    def handle(symbol):
        path = tree.symbol(symbol)
        require(active(nodes, path), 'disabled HW fence provider: ' + path)
        return cells(nodes[path]['phandle'])

    n = nodes[fence]
    require(cells(n['interrupts']) == [0, 70, 4] and
            cells(n['iommus']) == handle('apps_smmu') + [0x562, 1] and
            cells(n['soccp_controller']) == handle('soccp_pas') and 'dma-coherent' in n,
            'unexpected HW fence routing')
    pool = nodes[tree.symbol('hwfence_shbuf')]
    require(cells(nodes[child]['shared-buffer']) == handle('hwfence_shbuf') and
            'qcom,master' in nodes[child] and 'no-map' in pool and
            cells(pool['reg']) == [0, 0xd4e23000, 0, 0x2dd000], 'incorrect HW fence pool')
    require(cells(n['qcom,hw-fence-table-entries']) == [8192] and
            cells(n['qcom,hw-fence-queue-entries']) == [800], 'wrong HW fence table sizes')
