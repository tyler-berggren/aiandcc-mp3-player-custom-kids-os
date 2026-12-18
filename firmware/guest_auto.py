# /// script
# dependencies = ["unicorn", "pyelftools", "pillow"]
# ///
"""Unattended test image: a hook in the post-USB scan program. Offline builder.

  uv run firmware/guest_auto.py <new folder> [experiment.c]

The image is stock except PLAYLIST.AP, whose task calls our bank 0 before its
stock main. See guest_auto.c for what the bank does and guest.md for the loop.
"""
import sys
from hashlib import sha256
from pathlib import Path
from struct import pack, pack_into, unpack_from

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lfi
from brec_job import PRIVATE, branch, require
from guest_stage import ART, BANK, BLOCK, assemble, check_bank, compile_bank
from loader import load
from probe_ui import STOCK, files
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_CODE, UC_HOOK_INTR, UC_HOOK_MEM_WRITE
from unicorn.arm_const import *

TEXT, LENGTH, TASK_CALL, MAIN, SCRATCH = 0x110000, 0x680, 0x11007c, 0x11063c, 0x200200
BANK_FILE, BANK_ROOM = 0x30, 0x7d0        # header space after the 0x2c header bytes, zero in every stock program
VERSION = 2


def build(experiment=None, defines=()):
    image = (PRIVATE/'stock.lfi').read_bytes()
    require(sha256(image).hexdigest() == STOCK, 'Unpinned image')
    parsed = lfi.parse(image)
    program = bytearray(parsed.files['playlist.ap'])
    offset, length, address = unpack_from('<III', program, 8)
    data_end = sum(unpack_from('<II', program, 32)[::-1])            # zeroed data address plus length
    require((offset, length, address) == (0x2800, LENGTH, TEXT) and
            not any(program[offset+length:offset+0x800]) and SCRATCH + 512 <= data_end and
            unpack_from('<I', program, 36)[0] <= SCRATCH, 'Unexpected stock scan program layout')
    start = TEXT + length
    after_main = 'AFTER_MAIN' in defines
    stub_flags = [f'-DSCRATCH={SCRATCH}', f'-DBANK_ENTRY={BANK+1}', f'-DSTOCK_MAIN={MAIN+1}']
    if after_main:
        stub_flags.append('-DAFTER_MAIN')
    code = assemble('guest_auto.S', *stub_flags)
    flags = [f'-DVERSION={VERSION}', '-fno-builtin', '-fropi', *(f'-D{d}' for d in defines)] + ([f'-DEXPERIMENT="{experiment}"'] if experiment else [])
    bank = compile_bank('guest_auto.c', 'auto_test', *flags)
    at = offset + TASK_CALL - TEXT
    require(program[at:at+4] == branch(TASK_CALL, MAIN, True) and len(code) <= 0x800 - length and
            unpack_from('<III', program, 0x800) == (0, 0, 0) and len(bank) <= BANK_ROOM and
            not any(program[BANK_FILE:BANK_FILE+BANK_ROOM]), 'Unexpected stock task function or bank space')
    program[at:at+4] = branch(TASK_CALL, start, True)
    program[offset+length:offset+length+len(code)] = code
    pack_into('<I', program, 12, length+len(code))
    pack_into('<III', program, 0x800, BANK_FILE, BANK, len(bank))
    program[BANK_FILE:BANK_FILE+len(bank)] = bank
    replaced = {'playlist.ap': bytes(program)}
    stage = next((int(d.split('=')[1]) for d in defines if d.startswith('EBOOK_STAGE=')), None)
    ebook_info = None
    if stage is not None:            # also carry a hand-tested e-book stage in the same image
        import guest_stage
        _, other, e_start, e_entry, e_code, _, e_bank, e_extra = guest_stage.build(stage)
        replaced['ebook.ap'] = lfi.parse(other).files['ebook.ap']
        ebook_info = (stage, e_start, e_entry, e_code, e_bank, e_extra)
    if 'THEME_MENU' in defines:
        import theme_menu
        themed = theme_menu.patch_files({**parsed.files, **replaced})
        for k in ('common.sty', 'cm_blue.sty', 'mainmenu.sty'):
            replaced[k] = themed[k]
    candidate = lfi.build(parsed.header, parsed.entries, {**parsed.files, **replaced})
    changed = sorted({i // BLOCK for i in range(0, len(image), 512) if candidate[i:i+512] != image[i:i+512]})
    expected_blocks = [0, 3, 6] if 'THEME_MENU' in defines else [0, 6]
    require(len(candidate) == len(image) and changed == expected_blocks, f'Unexpected changed blocks {changed}')
    return image, candidate, start, code, bank, ebook_info


def check_load(image, candidate, start, code, bank, ebook_info=None):
    stock = files(image)
    cpu, reached, _ = load(stock, candidate, 'playlist.ap', mclass=True)
    loaded, original = bytearray(cpu.mem_read(TEXT, LENGTH)), stock['playlist.ap'][0x2800:0x2800+LENGTH]
    require(reached == unpack_from('<I', stock['playlist.ap'], 40)[0] and
            bytes(loaded[TASK_CALL-TEXT:TASK_CALL-TEXT+4]) == branch(TASK_CALL, start, True), 'Hook not loaded')
    loaded[TASK_CALL-TEXT:TASK_CALL-TEXT+4] = original[TASK_CALL-TEXT:TASK_CALL-TEXT+4]
    require(bytes(loaded) == original and bytes(cpu.mem_read(start, len(code))) == code, 'Loaded code differs')
    for name in ('manager.ap', 'config.ap', 'mainmenu.ap', 'music.ap', 'udisk.ap'):
        require(load(stock, candidate, name, mclass=True)[1] == load(stock, image, name, mclass=True)[1],
                f'{name} entry changed')
    check_bank(cpu, bank)
    if ebook_info is not None:
        import guest_stage
        stage, e_start, e_entry, e_code, e_bank, e_extra = ebook_info
        e_cpu = guest_stage.check(image, candidate, e_start, e_entry, e_code)
        if e_bank:
            check_bank(e_cpu, e_bank)
        if stage == 7 and e_extra:
            check_bank(e_cpu, e_extra, guest_stage.PLAY)
        elif stage == 8:
            for address, _, _, code_bytes in e_extra:
                check_bank(e_cpu, code_bytes, address)


def run(code, bank, start, *, power=1, log=True, pack_present=True, experiment=False, after_main=False):
    """Stub and bank against a model of the services. Returns the record written, if any."""
    art = ART.read_bytes()
    cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    for base, size in ((BANK & ~0xfff, 0x1000), (0x110000, 0x10000), (0x200000, 0x8000), (0x7f000000, 0x1000),
                       (0xc01c0000, 0x1000)):           # pad registers, which an experiment may read and write
        cpu.mem_map(base, size)
    cpu.mem_write(BANK, bank)
    cpu.mem_write(start, code)
    cpu.mem_write(0x202f8c, pack('<HBB8x', 0x1201, 0, 0))     # only the manager is registered
    calls, written, state = [], [], {'pos': {}}
    marker = b'KIDSYNC BIN' if after_main else b'KIDLOG  BIN'
    names = {marker: 0x201220, b'KIDOS   ART': 0x201248}

    def service(uc, number, context):
        which = uc.mem_read(uc.reg_read(UC_ARM_REG_PC)-2, 1)[0]
        r0, r1, r2, r3 = (uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
        result = 0
        if which == 15:
            calls.append(r3)
            result = {0x4f: power, 0x29: 5}.get(r3, 0)
            require(experiment or r3 in (0x4f, 8, 0x29, 0x2a, 9, 0x12), 'Unexpected system service')
            require(r3 != 0x12 or (r1, r2) == (0x200000, 512), 'Bad settings read')
            require(r3 != 0x29 or (r0, r1) == (0, 7), 'Bad mount')
        elif which in (16, 11, 9):
            require(experiment, 'Unexpected kernel or driver service')
            calls.append(('kernel' if which == 16 else 'driver', r3))
        else:
            op = unpack_from('<I', bytes(uc.mem_read(uc.reg_read(UC_ARM_REG_SP), 4)))[0]
            calls.append(('file', op))
            require(which == 17 and r0 == 5, 'Bad file service')
            if op == 0:
                result = 1
            elif op == 5:
                name = bytes(uc.mem_read(r1, 11))
                present = {marker: log, b'KIDOS   ART': pack_present}.get(name, bool(experiment))
                require(r2 == (2 if name == marker else 0), 'Wrong open mode')
                result = names.get(name, 0x201270) if present else 0
            elif op == 0xb:
                state['pos'][r3], result = r1, 1
            elif op == 0xd:
                require(r3 in (0x201248, 0x201270), 'Read of the wrong file')
                uc.mem_write(r1, art[state['pos'][r3]:state['pos'][r3]+r2] if r3 == 0x201248 else bytes(r2))
                result = r2
            elif op == 0xe:
                require(r3 == 0x201220 and (state['pos'][r3] in (0, 512) and r2 == 512 or experiment), 'Bad log write')
                if state['pos'][r3] == 0:
                    written.append(bytes(uc.mem_read(r1, r2)))
                result = r2
            else:
                require(op == 7, 'Unexpected file operation')
                result = 1
        uc.reg_write(UC_ARM_REG_R0, result)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    cpu.hook_add(UC_HOOK_INTR, service)
    for address in (0x119bd8, 0x1197d4, 0x119700, 0x119726, 0x119b70, 0x119b9e):      # screen driver routines: return at once
        cpu.hook_add(UC_HOOK_CODE, lambda uc, pc, size, data: uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR)),
                     begin=address, end=address)
    args = (0x55, 0)
    if after_main:
        def stock_main_hook(uc, pc, size, data):
            require((uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)) == args, 'Stock main args clobbered')
            calls.append('stock_main')
            uc.reg_write(UC_ARM_REG_R0, 0x42)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        cpu.hook_add(UC_HOOK_CODE, stock_main_hook, begin=MAIN, end=MAIN)
    cpu.reg_write(UC_ARM_REG_R0, args[0])
    cpu.reg_write(UC_ARM_REG_R1, args[1])
    cpu.reg_write(UC_ARM_REG_LR, 0x7f000001)
    cpu.reg_write(UC_ARM_REG_SP, 0x206800)
    cpu.emu_start(start | 1, 0x7f000000 if after_main else MAIN, count=4_000_000)
    pc = cpu.reg_read(UC_ARM_REG_PC)
    require(not any(cpu.mem_read(SCRATCH, 512)), 'Scratch not cleared')
    if after_main and pc == 0x7f000000:
        require(cpu.reg_read(UC_ARM_REG_SP) == 0x206800 and cpu.reg_read(UC_ARM_REG_R0) == 0x42 and
                calls[0] == 'stock_main', 'Post-scan hook did not return stock main result cleanly')
        return 'stock', calls, written
    if not after_main and pc == MAIN:
        require(cpu.reg_read(UC_ARM_REG_SP) == 0x206800 and cpu.reg_read(UC_ARM_REG_LR) == 0x7f000001 and
                (cpu.reg_read(UC_ARM_REG_R0), cpu.reg_read(UC_ARM_REG_R1)) == args, 'Stock main entered wrongly')
        return 'stock', calls, written
    require(BANK <= pc < BANK+len(bank) and cpu.reg_read(UC_ARM_REG_PRIMASK) & 1, 'Stopped without masking interrupts')
    if after_main:
        require(calls[0] == 'stock_main', 'Stock main did not run before restart')
    return 'restart', calls, written


def main():
    out = Path(sys.argv[1])
    arg2 = sys.argv[2] if len(sys.argv) > 2 else None
    experiment = Path(arg2).resolve() if arg2 and arg2 != '-' else None
    defines = sys.argv[3:] if len(sys.argv) > 3 else []
    after_main = 'AFTER_MAIN' in defines
    image, candidate, start, code, bank, ebook_info = build(experiment, defines)
    check_load(image, candidate, start, code, bank, ebook_info)
    end, calls, written = run(code, bank, start, power=0, experiment=bool(experiment), after_main=after_main)
    expected_battery = ['stock_main', 0x4f] if after_main else [0x4f]
    require((end, calls, written) == ('stock', expected_battery, []), 'Battery case touched the system')
    end, calls, written = run(code, bank, start, log=False, experiment=bool(experiment), after_main=after_main)
    require(end == 'stock' and not written and calls[-2:] == [0x2a, 9], 'No-request case did not return to stock')
    end, calls, written = run(code, bank, start, experiment=bool(experiment), after_main=after_main)
    record = unpack_from('<16I', written[0]) if written else ()
    magic = 0x4e595352 if after_main else 0x474f4c52
    require(end == 'restart' and len(written) == 1 and record[0] == magic and record[1] == VERSION and
            record[3] == 5 and record[5] == 0x201220 and record[11] == 0x454e4f44 and calls[-2:] == [0x2a, 9] and
            (after_main or experiment or record[6] == 0x201248 and written[0][64:68] == b'RTA2'), 'Wrong record')
    if not experiment and not after_main:
        end, calls, written = run(code, bank, start, pack_present=False)
        require(end == 'restart' and unpack_from('<16I', written[0])[6] == 0, 'Missing pack not recorded')
    out.mkdir()
    blocks_out = (6, 3, 0) if 'THEME_MENU' in defines else (6, 0)
    for block in blocks_out:
        (out/f'block{block}.bin').write_bytes(candidate[block*BLOCK:(block+1)*BLOCK])
    (out/'candidate.sha256').write_text(sha256(candidate).hexdigest()+'\n')
    mode = 'Post-scan sync' if after_main else 'Unattended test'
    extra = f' + Stage {ebook_info[0]} EBOOK.AP' if ebook_info else ''
    print(f'{mode} image{extra}: {len(code)} stub bytes, {len(bank)} bank bytes in PLAYLIST.AP. '
          f'Battery and no-request cases enter stock untouched. SHA-256 {sha256(candidate).hexdigest()}')


if __name__ == '__main__':
    main()
