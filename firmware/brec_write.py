# /// script
# dependencies = ["unicorn", "pyelftools"]
# ///
"""Offline write rehearsals for the service-mode BREC job. No device access.

Stock BREC code runs against a NAND model built from the read-only captures
of December 17. Program and erase are modeled at the controller registers.
The model refuses any change to the boot blocks or the mirror. See writer.md.
"""
import sys
from pathlib import Path
from struct import pack, unpack_from

sys.path.insert(0, str(Path(__file__).resolve().parent))
import brec_job as job
import lfi
from brec_job import (BUF, RES, CapturedNand, Machine, PowerCut, TABLE, job_code, patched_core,
                      require, UC_HOOK_CODE)

BLOCK = 512*32                    # sectors in one 8 MiB image block
MIRROR = 7*BLOCK
SCRATCH = ((0x203200, 0x203600), (0x2037e0, 0x2037f4))


def started(nand, core, code, power=-1):
    """Stock init and table creation. They must not program or erase anything."""
    machine = Machine(core, code, nand)
    pc, result = machine.run(limit=400_000_000)
    require(pc == 0x7f000000 and result[1:5] == (2, 0, 0, 0) and not machine.events and
            not nand.unmodeled, f'Init failed {result} {machine.events[:4]} {nand.unmodeled[:4]}')
    machine.writable, machine.power = True, power
    return machine


def table(machine):
    cpu = machine.cpu
    pointer = unpack_from('<I', bytes(cpu.mem_read(0x2037b4+8, 4)))[0]
    return unpack_from('<14H', bytes(cpu.mem_read(pointer, 28)))


def write_block(machine, block, image):
    """The stock repair pattern on one primary block: page writes in order, up to the image end."""
    for page in range(min(512, 3214 - block*512)):
        position = (block*512 + page)*0x4000
        body = image[position:position+0x4000].ljust(0x4000, b'\xff')
        machine.cpu.mem_write(BUF, body)
        pc, result = machine.run(5, block*BLOCK + page*32, 32)
        require(pc == 0x7f000000 and result[1:3] == (2, 0), f'Write failed at {block}/{page} {result}')


def flush(machine):
    """Commit the image block table, then the zone map that lent the fresh block."""
    pc, result = machine.run(6)
    require(pc == 0x7f000000 and result[1:3] == (2, 0), 'Flush failed')
    pc, result = machine.run(7)
    require(pc == 0x7f000000 and result[1:3] == (2, 1), f'Zone map commit failed {result}')
    pc, result = machine.run(7)
    require(result[1:3] == (2, 2), 'Zone map still dirty')


def read_copy(machine, mirror=False):
    """Read one copy through the stock routine. Any stock log line means a retry or fallback."""
    logged, out = len(machine.log), bytearray()
    for page in range(3214):
        pc, result = machine.run(1, (MIRROR if mirror else 0) + page*32, 32)
        require(pc == 0x7f000000 and result[1:3] == (2, 0), f'Read failed at {page}')
        out += machine.cpu.mem_read(BUF, 0x4000)
    require(len(machine.log) == logged, f'Stock reported read trouble {machine.log[logged:logged+3]}')
    return bytes(out)


def boot(nand, boot_core, code, power=-1):
    """Stock main through its image check and any repair, up to the kernel load."""
    machine = Machine(boot_core, code, nand)
    machine.writable, machine.power = True, power
    reached = []
    machine.cpu.hook_add(UC_HOOK_CODE, lambda uc, *a: (reached.append('kernel'), uc.emu_stop()),
                         begin=0x10f050, end=0x10f050)
    pc, result = machine.run(limit=3_000_000_000)
    messages = [text for text, _ in machine.log]
    repair = [m for m in messages if m.startswith('restore')]
    if not reached:
        reached.append('rom' if result[1] == 0xdead else f'stalled at {pc:#x}')
    return reached[0], repair, machine


def candidate_image(stock):
    """Same layout with a changed e-book program. Stands in for the guest build."""
    parsed = lfi.parse(stock)
    files = dict(parsed.files)
    body = bytearray(files['ebook.ap'])
    for index in range(0x800, len(body), 97):
        body[index] ^= 0x5a
    files['ebook.ap'] = bytes(body)
    image = lfi.build(parsed.header, parsed.entries, files)
    changed = {i // (8 << 20) for i in range(0, len(stock), 512) if image[i:i+512] != stock[i:i+512]}
    require(len(image) == len(stock) and changed == {0, 6}, f'Unexpected changed blocks {changed}')
    return image


def check_state(nand, core, code, expected, label):
    machine = started(nand, core, code)
    require(read_copy(machine) == expected, f'{label}: primary differs')
    require(read_copy(machine, True) == nand.image, f'{label}: mirror differs')
    return machine


def main():
    code, symbols = job_code()
    core = patched_core(symbols, writes=True)
    boot_core = patched_core(symbols, writes=True, boot=True)
    stock = CapturedNand().image
    wanted = candidate_image(stock)

    # 1. Stock table creation rebuilds the state captured on the player.
    nand = CapturedNand()
    machine = started(nand, core, code)
    real = (nand.folder/'windows.bin').read_bytes()
    now = bytes(machine.cpu.mem_read(0x200000, 0x8000)) + bytes(machine.cpu.mem_read(0x300000, 0x8000))
    odd = [0x200000+i for i in range(0x8000) if now[i] != real[i] and
           not any(a <= 0x200000+i < b for a, b in SCRATCH)]
    odd += [0x300000+i for i in range(0x8000) if now[0x8000+i] != real[0x8000+i]]
    require(not odd, f'Replay differs from the player at {[hex(x) for x in odd[:8]]}')
    require(table(machine) == TABLE, 'Unexpected block table')
    print('Replay: stock table creation on the captured NAND matches the player outside two scratch buffers.')

    # 2. Rewrite primary block 6 with its own stock content, as the stock repair does.
    write_block(machine, 6, stock)
    flush(machine)
    moved = table(machine)[6]
    kinds = sorted({(kind, block) for kind, chip, block, *_ in machine.events})
    require(moved not in TABLE and ('erase', 2007) in kinds and
            sum(1 for e in machine.events if e[0] == 'program' and e[2] == moved) == 142,
            f'Unexpected rewrite {kinds}')
    print(f'Rewrite: block 6 moved from 2007 to {moved}. Other writes: '
          f'{[k for k in kinds if k[1] not in (moved, 2007)]}.')
    outcome, repair, _ = boot(nand, boot_core, code)
    require(outcome == 'kernel' and not repair, f'Boot after rewrite: {outcome} {repair}')
    check_state(nand, core, code, stock, 'rewrite')
    print('Rewrite: next boot passes both checks without repair. Both copies read back as stock.')

    # 3. Install the changed image: block 6, then block 0, then flush. Then roll back.
    nand = CapturedNand()
    machine = started(nand, core, code)
    write_block(machine, 6, wanted)
    write_block(machine, 0, wanted)
    flush(machine)
    outcome, repair, _ = boot(nand, boot_core, code)
    require(outcome == 'kernel' and not repair, f'Boot after install: {outcome} {repair}')
    machine = check_state(nand, core, code, wanted, 'install')
    print('Install: next boot accepts the changed primary beside the stock mirror. Readback matches.')
    write_block(machine, 0, stock)
    write_block(machine, 6, stock)
    flush(machine)
    outcome, repair, _ = boot(nand, boot_core, code)
    require(outcome == 'kernel' and not repair, f'Boot after rollback: {outcome} {repair}')
    check_state(nand, core, code, stock, 'rollback')
    print('Rollback: writing stock blocks 0 and 6 back restores a stock primary.')

    # 4. Stock ignores a failed program status. Only a readback can catch it.
    nand = CapturedNand()
    machine = started(nand, core, code)
    machine.fail_status = 40
    write_block(machine, 6, stock)
    flush(machine)
    require(('status-fail',) in machine.events and table(machine)[6] not in TABLE, 'No injected failure')
    print('Failed program status: stock carried on without retry or report. Verify every page after writing.')

    # 5. Power cuts during the install. The next boots must end at stock or at the full install.
    # A cut leaves the zone map marked dirty, and stock then rebuilds it by scanning blocks
    # the captures do not cover. Pass program counts to try one once the model has them.
    cuts = [int(x) for x in sys.argv[1:]]
    for cut in cuts:
        nand = CapturedNand()
        machine = started(nand, core, code, power=cut)
        try:
            write_block(machine, 6, wanted)
            write_block(machine, 0, wanted)
            flush(machine)
            finished = True
        except PowerCut:
            finished = False
        outcome, repair, _ = boot(nand, boot_core, code)
        require(outcome == 'kernel', f'Cut {cut}: boot ended at {outcome} {repair}')
        final = started(nand, core, code)
        primary = read_copy(final)
        state = 'install' if primary == wanted else 'stock' if primary == stock else 'MIXED'
        require(state != 'MIXED' and read_copy(final, True) == stock, f'Cut {cut}: primary is {state}')
        print(f'Cut at program {cut}: install {"finished" if finished else "interrupted"}, '
              f'boot {"repaired " + str(repair) if repair else "accepted"}, primary is {state}.')


if __name__ == '__main__':
    main()
