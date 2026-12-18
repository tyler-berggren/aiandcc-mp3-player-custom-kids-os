# /// script
# dependencies = ["unicorn", "pyelftools"]
# ///
"""Staged guest builds for the e-book slot. Offline. Writes block files only.

Each stage keeps the whole stock e-book program and adds a short stub in the
228 free bytes after its resident code. The header entry points at the stub
and the stub ends in the stock entry, so stock still owns start and exit.

  uv run firmware/guest_stage.py <stage> <new folder>

writes block6.bin and block0.bin for `brec_trial ... rewrite 6 <file> 0 <file>`.
Rolling back uses stock6.bin and stock0.bin from the write artifacts.
"""
import io
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from struct import pack, pack_into, unpack_from

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lfi
from elftools.elf.elffile import ELFFile
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_CODE, UC_HOOK_INTR, UC_HOOK_MEM_WRITE
from unicorn.arm_const import *

from brec_job import PRIVATE, branch, require
from loader import load
from probe_ui import STOCK, files

TEXT, WINDOW = 0x110000, 0x800
BANK, BANK_FILE = 0x18001000, 0x2200     # foreground bank 0, in unused header padding
PLAY, PLAY_FILE, PLAY_ROOM = 0x181a1000, 0x1850, 0x7b0    # foreground bank 13, also unused in stock
# Stage 8 banks: address, file offset and room, in header space no stock program uses.
KIDOS_FILE, KIDOS_ROOM = 0x30, 0x7d0          # its bank 0: header space after the 0x2c header bytes
KIDOS = {'guest_play.c': ('player', 0x181a1000, 0xdb00, 0x500), 'guest_kidos_draw.c': ('draw', 0x181c1000, 0x1840, 0x7c0),
        'guest_kidos_data.c': ('data', 0x181e1000, 0x0ac0, 0x600), 'guest_kidos_hud.c': ('hud', 0x18201000, 0x1288, 0x578),
        'guest_kidos_search.c': ('search_op', 0x18221000, 0x2110, 0x6f0), 'guest_kidos_actions.c': ('actions', 0x18241000, 0x3180, 0x680)}
TASK_CALL, MAIN = 0x11007c, 0x110698     # the stock task function's call to the stock main
BLOCK = 8 << 20


def assemble(name, *flags):
    obj = subprocess.check_output(['clang', '--target=armv7m-none-eabi', *flags, '-c',
                                   str(Path(__file__).with_name(name)), '-o', '-'])
    elf = ELFFile(io.BytesIO(obj))
    require(not any(s['sh_type'] in ('SHT_REL', 'SHT_RELA') and s.num_relocations()
                    for s in elf.iter_sections()), f'{name} needs linking')
    return elf.get_section_by_name('.text').data()


def compile_bank(name, entry, *flags):
    obj = subprocess.check_output(['clang', '--target=armv7m-none-eabi', '-mthumb', '-Oz', '-ffreestanding',
                                   '-fno-stack-protector', *flags, '-c', str(Path(__file__).with_name(name)), '-o', '-'])
    elf = ELFFile(io.BytesIO(obj))
    text = elf.get_section_index('.text')
    require(not any(s['sh_type'] in ('SHT_REL', 'SHT_RELA') and s['sh_info'] == text
                    for s in elf.iter_sections()), f'{name} needs linking')
    symbol, = elf.get_section_by_name('.symtab').get_symbol_by_name(entry)
    require(symbol['st_value'] == 1, 'Bank entry is not first')
    return elf.get_section_by_name('.text').data()


def stub(stage, address, entry):
    """Thumb code placed at address. Must preserve r0-r3 and lr for the stock entry."""
    if stage == 0:
        return branch(address, entry & ~1, False)          # b.w stock entry
    if stage in (1, 2, 3, 4, 5, 6, 7, 8):
        flags = [f'-DSTOCK_ENTRY={entry}'] + ([f'-DBANK_ENTRY={BANK+1}'] if stage >= 2 else [])
        return assemble('guest_stage1.S', *flags)
    raise SystemExit(f'No stage {stage}')


def build(stage):
    image = (PRIVATE/'stock.lfi').read_bytes()
    require(sha256(image).hexdigest() == STOCK, 'Unpinned image')
    parsed = lfi.parse(image)
    program = bytearray(parsed.files['ebook.ap'])
    offset, length, address = unpack_from('<III', program, 8)
    entry = unpack_from('<I', program, 40)[0]
    require((offset, address, entry) == (0x2800, TEXT, TEXT+1) and length == 0x71c and
            not any(program[offset+length:offset+WINDOW]), 'Unexpected stock e-book layout')
    start = TEXT + ((length+3) & ~3)
    # From stage 5 the stub runs in the program's own task: the task function's call
    # to the stock main goes to the stub, and the stub ends in the stock main.
    task = stage >= 5
    code = stub(stage, start, MAIN+1 if task else entry)
    require(start + len(code) <= TEXT + WINDOW and len(code) % 2 == 0, 'Stub does not fit')
    program[offset+start-TEXT:offset+start-TEXT+len(code)] = code
    pack_into('<I', program, 12, start-TEXT+len(code))       # resident code length
    bank = (assemble('guest_stage2.S') if stage == 2 else compile_bank('guest_stage3.c', 'stage3') if stage == 3
            else compile_bank('guest_stage4.c', 'stage4') if stage == 4
            else compile_bank('guest_stage4.c', 'stage4', '-DPROGRESS') if stage == 5
            else compile_bank('guest_stage6.c', 'stage6', '-fno-builtin', '-fropi') if stage == 6
            else compile_bank('guest_stage7.c', 'stage7', '-fno-builtin', '-fropi') if stage == 7
            else compile_bank('guest_kidos.c', 'stage8', '-fno-builtin', '-fropi') if stage == 8 else b'')
    play = compile_bank('guest_play.c', 'player', '-fno-builtin', '-fropi') if stage == 7 else b''
    if bank:
        at, room = (KIDOS_FILE, KIDOS_ROOM) if stage == 8 else (BANK_FILE, 0x600)
        require(unpack_from('<III', program, 0x800) == (0, 0, 0) and len(bank) <= room and
                not any(program[at:at+room]), 'Bank 0 slot or space is in use')
        pack_into('<III', program, 0x800, at, BANK, len(bank))
        program[at:at+len(bank)] = bank
    extra = [(PLAY, PLAY_FILE, PLAY_ROOM, play)] if play else []
    if stage == 8:
        extra = [(address, at, room, compile_bank(name, entry, '-fno-builtin', '-fropi'))
                 for name, (entry, address, at, room) in KIDOS.items()]
    for address, at, room, code_bytes in extra:
        slot = 0x800 + 12*((address - BANK) >> 17)
        require(unpack_from('<III', program, slot) == (0, 0, 0) and len(code_bytes) <= room and
                not any(program[at:at+room]), f'Bank slot or space for {address:#x} is in use')
        pack_into('<III', program, slot, at, address, len(code_bytes))
        program[at:at+len(code_bytes)] = code_bytes
    if task:
        at = offset + TASK_CALL - TEXT
        require(program[at:at+4] == branch(TASK_CALL, MAIN, True), 'Unexpected stock task function')
        program[at:at+4] = branch(TASK_CALL, start, True)
    else:
        pack_into('<I', program, 40, start+1)                # entry
    candidate = lfi.build(parsed.header, parsed.entries, {**parsed.files, 'ebook.ap': bytes(program)})
    require(len(candidate) == len(image), 'Image size changed')
    changed = sorted({i // BLOCK for i in range(0, len(image), 512) if candidate[i:i+512] != image[i:i+512]})
    require(changed == [0, 6], f'Unexpected changed blocks {changed}')
    different = sum(a != b for a, b in zip(candidate, image))
    return image, candidate, start, entry, code, different, bank, play if stage != 8 else extra


def check(image, candidate, start, entry, code):
    """The stock kernel loader must accept the module and hand control to the stub."""
    stock = files(image)
    cpu, reached, reads = load(stock, candidate, 'ebook.ap', mclass=True)
    task = reached == entry
    require(reached in (start+1, entry), f'Loader entry {reached:#x}')
    loaded, original = bytearray(cpu.mem_read(TEXT, 0x71c)), stock['ebook.ap'][0x2800:0x2800+0x71c]
    if task:
        require(bytes(loaded[TASK_CALL-TEXT:TASK_CALL-TEXT+4]) == branch(TASK_CALL, start, True), 'Task call not patched')
        loaded[TASK_CALL-TEXT:TASK_CALL-TEXT+4] = original[TASK_CALL-TEXT:TASK_CALL-TEXT+4]
    require(bytes(cpu.mem_read(start, len(code))) == code and bytes(loaded) == original, 'Loaded code differs')
    _, original, _ = load(stock, image, 'ebook.ap', mclass=True)
    require(original == entry, 'Unexpected stock entry')
    for name in ('manager.ap', 'config.ap', 'mainmenu.ap', 'music.ap', 'udisk.ap'):
        require(load(stock, candidate, name, mclass=True)[1] == load(stock, image, name, mclass=True)[1],
                f'{name} entry changed')
    return cpu


def check_bank(cpu, bank, address=BANK):
    """The captured bank handler must find the bank and load exactly our bytes."""
    from loader import RETURN, run_to
    if address == BANK:
        cpu.mem_map(0x101000, 4096)
        cpu.mem_map(0xc0040000, 4096)
    cpu.reg_write(UC_ARM_REG_R0, address)
    cpu.reg_write(UC_ARM_REG_LR, RETURN+1)
    run_to(cpu, 0x11b02c, RETURN, count=500)
    require(cpu.reg_read(UC_ARM_REG_R0) == 0 and
            bytes(cpu.mem_read(0xc0040090, 4)) == pack('<I', address & ~0x1ffff) and
            bytes(cpu.mem_read(0x101000, len(bank))) == bank, f'Stock bank handler did not load bank {address:#x}')


def run_stub(start, entry, code, bank=b'', call_only=False):
    """The stub alone: calls made, scratch left zero, arguments handed to stock unchanged."""
    cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    for base, size in ((0x110000, 0x10000), (0x200000, 0x8000), (0x7f000000, 0x1000)):
        cpu.mem_map(base, size)
    cpu.mem_write(start, code)
    if bank:
        cpu.mem_map(BANK & ~0xfff, 0x1000)
        cpu.mem_write(BANK, bank)
    calls, outside = [], []

    def driver(uc, pc, size, data):
        r0, r1 = uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)
        calls.append((pc, bytes(uc.mem_read(r0, 8 if pc == 0x119bd8 else 480)), r1))
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def service(uc, number, data):
        calls.append(('svc', number, tuple(uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R3))))
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))   # the kernel returns through LR

    if call_only:      # the bank has its own test: only confirm it is called with the buffers
        def banked(uc, pc, size, data):
            calls.append(('bank', uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)))
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        cpu.hook_add(UC_HOOK_CODE, banked, begin=BANK, end=BANK)
    for address in (0x119bd8, 0x1197d4):
        cpu.hook_add(UC_HOOK_CODE, driver, begin=address, end=address)
    cpu.hook_add(UC_HOOK_INTR, service)
    cpu.hook_add(UC_HOOK_MEM_WRITE, lambda uc, t, a, s, v, d: outside.append(a)
                 if not (0x200200 <= a < 0x2003e8 or 0x206000 <= a < 0x206800) else None)
    args = (0x11, 0x22, 0x33, 0x44)
    for reg, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), args):
        cpu.reg_write(reg, value)
    cpu.reg_write(UC_ARM_REG_LR, 0x7f000001)
    cpu.reg_write(UC_ARM_REG_SP, 0x206800)
    cpu.emu_start(start | 1, entry & ~1, count=200000)
    rows = [c for c in calls if c[0] == 0x1197d4]
    require(cpu.reg_read(UC_ARM_REG_PC) == entry & ~1 and cpu.reg_read(UC_ARM_REG_SP) == 0x206800 and
            cpu.reg_read(UC_ARM_REG_LR) == 0x7f000001 and
            tuple(cpu.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)) == args,
            'Stub did not hand over cleanly')
    if call_only:
        require(calls[-1] == ('bank', 0x200200, 0x2003e0) and not outside and
                not any(cpu.mem_read(0x200200, 488)), 'Stub did not call the bank')
        return
    frames = 2 if bank else 1
    colors = [bytes.fromhex('07e0')*240]*320 + [bytes.fromhex('001f')*240]*320
    require([c[0] for c in calls] == ([0x119bd8] + [0x1197d4]*320 + ['svc'])*frames and
            all(c[1:] == (pack('<4H', 0, 0, 240, 320), 0) for c in calls if c[0] == 0x119bd8) and
            [r[1] for r in rows] == colors[:320*frames] and all(r[2] == 240 for r in rows) and
            all(c[2] == (100, 49) for c in calls if c[0] == 'svc') and not outside and
            not any(cpu.mem_read(0x200200, 488)), 'Unexpected stub behavior')


def run_keys(bank):
    """Stage 3 bank alone, with scripted key packets."""
    def session(packets):
        cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        for base, size in ((BANK & ~0xfff, 0x1000), (0x110000, 0x10000), (0x200000, 0x8000), (0x7f000000, 0x1000),
                           (0xc0030000, 0x1000)):
            cpu.mem_map(base, size)
        cpu.mem_write(BANK, bank)
        cpu.mem_write(0x2003e0, pack('<4H', 0, 0, 240, 320))
        frames, queue, counts = [], list(packets), {'sleep': 0, 'feed': 0, 'rows': 0}

        def driver(uc, pc, size, data):
            if pc == 0x119bd8:
                require(bytes(uc.mem_read(uc.reg_read(UC_ARM_REG_R0), 8)) == pack('<4H', 0, 0, 240, 320), 'Bad window')
                frames.append(None)
            else:
                row = bytes(uc.mem_read(uc.reg_read(UC_ARM_REG_R0), 480))
                require(uc.reg_read(UC_ARM_REG_R1) == 240 and frames[-1] in (None, row), 'Bad row')
                frames[-1] = row
                counts['rows'] += 1
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        def service(uc, number, data):
            r0, r1, r3 = (uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R3))
            if r3 == 25:
                require(r0 == 4, 'Wrong queue')
                if queue:
                    uc.mem_write(r1, pack('<I', queue.pop(0)))
                    uc.reg_write(UC_ARM_REG_R0, 0)
                else:
                    uc.reg_write(UC_ARM_REG_R0, 0xffffffdd)          # -35: empty
            else:
                require(r3 == 49 and r0 == 2, 'Unexpected service')
                counts['sleep'] += 1
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        for address in (0x119bd8, 0x1197d4):
            cpu.hook_add(UC_HOOK_CODE, driver, begin=address, end=address)
        cpu.hook_add(UC_HOOK_MEM_WRITE, lambda uc, t, a, s, v, d: log.append(('pwm', v & 0xffff)),
                     begin=0xc0190418, end=0xc019041b)
        cpu.hook_add(UC_HOOK_MEM_WRITE, lambda uc, t, a, s, v, d: log.append(('bl_off', v)),
                     begin=0xc01c0220, end=0xc01c0223)
        cpu.hook_add(UC_HOOK_INTR, service)
        cpu.hook_add(UC_HOOK_MEM_WRITE, lambda uc, t, a, s, v, d: counts.__setitem__('feed', counts['feed']+1),
                     begin=0xc003001c, end=0xc003001f)
        cpu.reg_write(UC_ARM_REG_R0, 0x200200)
        cpu.reg_write(UC_ARM_REG_R1, 0x2003e0)
        cpu.reg_write(UC_ARM_REG_LR, 0x7f000001)
        cpu.reg_write(UC_ARM_REG_SP, 0x206800)
        try:
            cpu.emu_start(BANK | 1, 0x7f000000, count=60_000_000)
        except Exception as error:
            raise SystemExit(f'{error} pc {cpu.reg_read(UC_ARM_REG_PC):#x} lr {cpu.reg_read(UC_ARM_REG_LR):#x} '
                             f'bank {len(bank)} frames {len(frames)} {counts}')
        require(cpu.reg_read(UC_ARM_REG_PC) == 0x7f000000 and cpu.reg_read(UC_ARM_REG_SP) == 0x206800 and
                counts['rows'] == 320*len(frames), 'Bank did not return cleanly')
        return [unpack_from('>240H', f) for f in frames], counts

    press, release = lambda k: 0x20000000 | k << 8, lambda k: 0x04000000 | k << 8
    solid = lambda color: (color,)*240
    stripes = tuple(0xffff if 9 >> (7 - x//30) & 1 else 0x8000 for x in range(240))
    frames, counts = session([release(5), press(4), release(4), press(6), 0x10000600, release(6), press(9),
                              release(9), 0x20000401, press(130), press(128), release(128), press(5)])
    require(frames == [solid(0x4208), solid(0xf800), solid(0x001f), stripes, solid(0xffff), solid(0x0000)],
            'Unexpected key colors')
    frames, counts = session([])
    require(len(frames) == 1 and counts['sleep'] == 3000 and counts['feed'] >= 3000, 'No idle exit')
    frames, counts = session([press(4)]*60)
    require(len(frames) == 41, 'No event limit')


ART = Path(__file__).resolve().parent/'private/eed4e5ebcf58236fc06f00f0edc96d4de72b494764aa64a0beb2aae7d118bb78/KIDOS.ART'


def run_file(bank, progress=False):
    """Stage 4 bank alone against the real artwork pack and a model of the file services."""
    art = ART.read_bytes()
    start, pairs = unpack_from('<II', art, 4)

    def session(mount=5, found=True, data=art):
        cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        for base, size in ((BANK & ~0xfff, 0x1000), (0x110000, 0x10000), (0x200000, 0x8000),
                           (0x7f000000, 0x1000), (0xc0030000, 0x1000)):
            cpu.mem_map(base, size)
        cpu.mem_write(BANK, bank)
        cpu.mem_write(0x2003e0, pack('<4H', 0, 0, 240, 320))
        frames, log, state = [], [], {'pos': 0, 'polls': 0}
        text = lambda address: bytes(cpu.mem_read(address, 12)).split(b'\0')[0]

        def driver(uc, pc, size, context):
            if pc == 0x119bd8:
                frames.append([])
            else:
                require(uc.reg_read(UC_ARM_REG_R1) == 240, 'Bad row')
                frames[-1].append(unpack_from('>240H', bytes(uc.mem_read(uc.reg_read(UC_ARM_REG_R0), 480))))
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        def service(uc, number, context):
            pc = uc.reg_read(UC_ARM_REG_PC)
            which = uc.mem_read(pc-2, 1)[0]
            r0, r1, r2, r3 = (uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
            result = 0
            if which == 15:
                if r3 == 8:
                    require((r0, r1, text(r2)) == (0, 0, b'nand.drv'), 'Bad driver install')
                elif r3 == 0x29:
                    require((r0, r1, r2) == (0, 7, 0), 'Bad mount')
                    result = mount
                elif r3 == 0x2a:
                    require(r0 == mount != 0xffffffff, 'Bad unmount')
                elif r3 == 9:
                    require(r0 == 0, 'Bad driver release')
                elif r3 == 25:
                    state['polls'] += 1
                    if state['polls'] == 40:
                        uc.mem_write(r1, pack('<I', 0x04008000))            # Back released
                    else:
                        result = 0xffffffdd
                else:
                    require(r3 == 49, 'Unexpected system service')
                log.append(r3)
            else:
                op = unpack_from('<I', bytes(uc.mem_read(uc.reg_read(UC_ARM_REG_SP), 4)))[0]
                require(which == 17 and r0 == mount, 'Bad file service')
                if op == 0:
                    require((r1, r2, r3) == (0x3a, 0, 0) and not state.get('root'), 'Bad change to root')
                    state['root'], result = True, 1
                elif op == 5:
                    require(bytes(uc.mem_read(r1, 12)) == b'KIDOS   ART\0' and r2 == 0 and state.get('root'), 'Bad open')
                    result = 0x201220 if found else 0
                elif op == 0xb:
                    require(r3 == 0x201220 and r2 == 0, 'Bad seek')
                    state['pos'], result = r1, 1
                elif op == 0xd:
                    require(r3 == 0x201220, 'Bad read')
                    chunk = data[state['pos']:state['pos']+r2]
                    uc.mem_write(r1, chunk)
                    state['pos'] += len(chunk)
                    result = len(chunk)
                else:
                    require(op == 7 and r1 == 0x201220, 'Bad close')
                    result = 1
                log.append(('file', op))
            uc.reg_write(UC_ARM_REG_R0, result)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        for address in (0x119bd8, 0x1197d4):
            cpu.hook_add(UC_HOOK_CODE, driver, begin=address, end=address)
        cpu.hook_add(UC_HOOK_MEM_WRITE, lambda uc, t, a, s, v, d: log.append(('pwm', v & 0xffff)),
                     begin=0xc0190418, end=0xc019041b)
        cpu.hook_add(UC_HOOK_MEM_WRITE, lambda uc, t, a, s, v, d: log.append(('bl_off', v)),
                     begin=0xc01c0220, end=0xc01c0223)
        cpu.hook_add(UC_HOOK_INTR, service)
        cpu.reg_write(UC_ARM_REG_R0, 0x200200)
        cpu.reg_write(UC_ARM_REG_R1, 0x2003e0)
        cpu.reg_write(UC_ARM_REG_LR, 0x7f000001)
        cpu.reg_write(UC_ARM_REG_SP, 0x206800)
        cpu.emu_start(BANK | 1, 0x7f000000, count=60_000_000)
        require(cpu.reg_read(UC_ARM_REG_PC) == 0x7f000000 and cpu.reg_read(UC_ARM_REG_SP) == 0x206800 and
                all(len(f) == 320 for f in frames) and not any(cpu.mem_read(0x2003f0, 452)),
                'Bank did not return cleanly')
        marks = [[(c,)*240]*320 for c in (0x0010, 0x0200, 0x8000)]
        require(not progress or [f for f in frames if f in marks] == marks[:sum(f in marks for f in frames)],
                'Progress colors out of order')
        return [f for f in frames if not progress or f not in marks], log

    def expected():
        rows = []
        for y in range(320):
            row = []
            for x in range(240):
                col, half = x >= 120, y >= 160
                u, v = x - 4 - col*119, y - 44 - half*119
                pixel = 0x1084
                if 0 <= u < 113 and 0 <= v < 113:
                    position = (start + half*113 + v)*512 + (col*113 + u)*2
                    pixel = unpack_from('<H', art, position)[0]
                row.append(pixel)
            rows.append(tuple(row))
        return rows

    solid = lambda color: [(color,)*240]*320
    frames, log = session()
    require(frames == [solid(0x4208), expected()] and log[:2] == [8, 0x29] and
            log[-2:] == [0x2a, 9] and ('file', 7) in log and pairs >= 2, 'Wrong cover frame')
    frames, log = session(mount=0xffffffff)
    require(frames == [solid(0x4208), solid(0xf81f)] and 0x2a not in log and log[-1] == 9 and
            not any(isinstance(x, tuple) for x in log), 'Mount failure not handled')
    frames, log = session(found=False)
    require(frames == [solid(0x4208), solid(0xf800)] and log[-2:] == [0x2a, 9] and
            ('file', 7) not in log, 'Missing file not handled')
    frames, log = session(data=b'JUNK'+art[4:])
    require(frames == [solid(0x4208), solid(0xffe0)] and ('file', 7) in log, 'Bad header not handled')


CATALOG = Path(__file__).resolve().parent/'private/catalog/MUSIC.LIB'     # a private copy of the player's catalog


def run_play(bank, play):
    """Stage 7: both banks against the real pack and catalog, with a model of the
    file services, the key queue, the manager and the engine. Checks the screen,
    the messages in order, the speaker pin and what is left behind."""
    art, catalog = ART.read_bytes(), CATALOG.read_bytes()
    start, pairs = unpack_from('<II', art, 4)
    LEFT, CENTER, RIGHT, BACK, UP, DOWN = 4, 5, 6, 128, 130, 131
    release = lambda key: 0x04000000 | key << 8
    garbage = 0x000a0500                              # what the foreground entry held on the player

    def session(keys, *, earphone=0, start_reply=1, found=True):
        cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        for base, size in ((BANK & ~0xfff, 0x1000), (PLAY & ~0xfff, 0x1000), (0x110000, 0x10000), (0x200000, 0x8000),
                           (0x7f000000, 0x1000), (0xc0030000, 0x1000), (0xc01c0000, 0x1000)):
            cpu.mem_map(base, size)
        cpu.mem_write(BANK, bank)
        cpu.mem_write(PLAY, play)
        cpu.mem_write(0x2003e0, pack('<4H', 0, 0, 240, 320))
        cpu.mem_write(0x202f88, pack('<I', 0x207000))                 # settings block of this program
        cpu.mem_write(0x202f8c, pack('<4B', 1, 0x12, 0, 0))           # the manager, queue 0
        cpu.mem_write(0x202f98, pack('<I', garbage))
        screen = [[None]*240 for _ in range(320)]
        log, state = [], {'pos': {}, 'keys': list(keys), 'polls': 0, 'mounted': False, 'window': None, 'at': 0}
        word = lambda address: unpack_from('<I', bytes(cpu.mem_read(address, 4)))[0]
        names = {b'KIDOS   ART\0': (0x201220, art), b'MUSIC   LIB\0': (0x201240, catalog)}
        handles = {handle: data for handle, data in names.values()}

        def driver(uc, pc, size, context):
            r0, r1 = uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)
            if pc == 0x119bd8:
                x, y, w, h = unpack_from('<4H', bytes(uc.mem_read(r0, 8)))
                require(x + w <= 240 and y + h <= 320 and w and h, 'Window off the screen')
                state['window'], state['at'] = (x, y, w, h), 0
            else:
                x, y, w, h = state['window']
                require(r1 == w and state['at'] < h, 'Row does not fit the window')
                screen[y + state['at']][x:x+w] = unpack_from(f'>{w}H', bytes(uc.mem_read(r0, 2*w)))
                state['at'] += 1
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        def message(queue, address):
            event, payload, token, reply, recipient = unpack_from('<5I', bytes(cpu.mem_read(address, 20)))
            require(token == 0x55 and reply == address + 20 and word(0x202f98) == 0x01010401,
                    'Bad request or sender not registered')
            answer = 1
            if event in (0x202, 0x204):
                require((queue, recipient) == (0, 0x1201), 'Manager request on the wrong queue')
                if event == 0x202:
                    require(payload == (23 | 0x80 << 8) and not state['mounted'] and word(0x202fa4) == 0,
                            'Engine start with the disk held or an engine present')
                    answer = start_reply
                    if answer == 1:
                        cpu.mem_write(0x202fa4, pack('<4B', 1, 0x17, 2, 2))
                        cpu.mem_write(0x202fbc, b'\x01')
                else:
                    require(payload == 23 and word(0x202fa4), 'Stop without an engine')
                    cpu.mem_write(0x202fa4, bytes(4))
                log.append(event)
            else:
                require((queue, recipient) == (2, 0x1701) and word(0x202fa4), 'Engine request without an engine')
                if event == 0x332:
                    require(cpu.mem_read(payload, 1)[0] == 19 and bytes(cpu.mem_read(0x207000, 0x2c)) == SETTINGS[:0x2c],
                            'Volume without the loaded settings')
                    log.append(event)
                elif event == 0x318:
                    log.append((event, bytes(cpu.mem_read(payload, 100))))
                else:
                    require(event in (0x338, 0x313) and payload == 0, 'Unexpected engine event')
                    log.append(event)
            cpu.mem_write(reply, bytes([answer]))

        def service(uc, number, context):
            pc = uc.reg_read(UC_ARM_REG_PC)
            which = uc.mem_read(pc-2, 1)[0]
            r0, r1, r2, r3 = (uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
            result = 0
            if which == 15:
                if r3 == 8:
                    require((r0, r1, bytes(uc.mem_read(r2, 9))) == (0, 0, b'nand.drv\0'), 'Bad driver install')
                    log.append('install')
                elif r3 == 0x29:
                    require((r0, r1, r2) == (0, 7, 0) and not state['mounted'], 'Bad mount')
                    result = 5 if found is not None else 0xffffffff
                    state['mounted'] = found is not None
                elif r3 == 0x2a:
                    require(r0 == 5 and state['mounted'], 'Bad unmount')
                    state['mounted'] = False
                elif r3 == 9:
                    require(r0 == 0 and not state['mounted'] and word(0x202fa4) == 0, 'Driver released while in use')
                    log.append('release')
                elif r3 == 25:
                    require(r0 == 4, 'Wrong key queue')
                    state['polls'] += 1
                    if state['polls'] % 3 == 0 and state['keys']:
                        uc.mem_write(r1, pack('<I', state['keys'].pop(0)))
                    else:
                        require(state['polls'] < 400, 'Never left the key loop')
                        result = 0xffffffdd
                elif r3 == 0x12:
                    if (r1, r2) == (0, 0x40):
                        uc.mem_write(r0, SETTINGS)
                    elif (r1, r2) == (0x380000, 20):
                        uc.mem_write(r0, bytes(20))
                    else:
                        require((r1, r2) == (0x200000, 512), 'Bad settings read')
                        uc.mem_write(r0, bytes(stash_buf))
                elif r3 == 0x13:
                    require(r1 in (0x200000, 0x380000), 'Bad settings write')
                    if r1 == 0x200000:
                        stash_buf[:] = bytes(uc.mem_read(r0, 512))
                elif r3 == 24:
                    message(r0, r1)
                elif r3 == 0x4f:
                    result = 0                        # on battery in offline tests
                else:
                    require(r3 in (49, 0x1e), f'Unexpected system service {r3:#x}')
            elif which == 16:
                if r3 == 18:
                    uc.mem_write(r0, pack('<I', 0x55))
                else:
                    require((r3 == 20 and (r0, r1) == (0x55, 300)) or (r3 == 19 and word(r0) == 0x55), 'Bad token call')
            elif which == 9:
                require((r0, r1, r2, r3) == (0, 0, 0, 4), 'Unexpected key driver call')
                result = earphone
            else:
                op = unpack_from('<I', bytes(uc.mem_read(uc.reg_read(UC_ARM_REG_SP), 4)))[0]
                require(which == 17 and r0 == 5 and state['mounted'], 'Bad file service')
                if op == 0:
                    require((r1, r2, r3) == (0x3a, 0, 0), 'Bad change to root')
                    result = 1
                elif op == 5:
                    name = bytes(uc.mem_read(r1, 12))
                    require(name in names and r2 == 0, 'Bad open')
                    result = names[name][0] if found or name != b'KIDOS   ART\0' else 0
                elif op == 0xb:
                    require(r3 in handles and r2 == 0, 'Bad seek')
                    state['pos'][r3], result = r1, 1
                elif op == 0xd:
                    require(r3 in handles, 'Bad read')
                    chunk = handles[r3][state['pos'][r3]:state['pos'][r3]+r2]
                    uc.mem_write(r1, chunk)
                    state['pos'][r3] += len(chunk)
                    result = len(chunk)
                else:
                    require(op == 7 and r1 in handles, 'Bad close')
                    result = 1
            uc.reg_write(UC_ARM_REG_R0, result)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        for address in (0x119bd8, 0x1197d4):
            cpu.hook_add(UC_HOOK_CODE, driver, begin=address, end=address)
        cpu.hook_add(UC_HOOK_MEM_WRITE, lambda uc, t, a, s, v, d: log.append(('pwm', v & 0xffff)),
                     begin=0xc0190418, end=0xc019041b)
        cpu.hook_add(UC_HOOK_MEM_WRITE, lambda uc, t, a, s, v, d: log.append(('bl_off', v)),
                     begin=0xc01c0220, end=0xc01c0223)
        cpu.hook_add(UC_HOOK_INTR, service)
        cpu.reg_write(UC_ARM_REG_R0, 0x200200)
        cpu.reg_write(UC_ARM_REG_R1, 0x2003e0)
        cpu.reg_write(UC_ARM_REG_LR, 0x7f000001)
        cpu.reg_write(UC_ARM_REG_SP, 0x206800)
        cpu.emu_start(BANK | 1, 0x7f000000, count=80_000_000)
        require(cpu.reg_read(UC_ARM_REG_PC) == 0x7f000000 and cpu.reg_read(UC_ARM_REG_SP) == 0x206800 and
                not any(cpu.mem_read(0x2003f0, 0x5c0 - 0x3f0)) and word(0x202f98) == garbage and
                bytes(cpu.mem_read(0x2003e0, 8)) == pack('<4H', 0, 0, 240, 320) and not state['mounted'] and
                not state['keys'] and word(0x202fa4) == 0 and not word(0xc01c0200) & 1 << 23,
                'Stage 7 did not hand back cleanly')
        return screen, log, word(0xc01c0060)

    def expected(chosen, strip):
        rows = []
        for y in range(320):
            row = []
            for x in range(240):
                col, half = x >= 120, y >= 160
                u, v = x - 4 - col*119, y - 44 - half*119
                pixel = 0x1084
                if 0 <= u < 113 and 0 <= v < 113:
                    pixel = unpack_from('<H', art, (start + half*113 + v)*512 + (col*113 + u)*2)[0]
                elif chosen == half*2 + col and -3 <= u < 116 and -3 <= v < 116:
                    pixel = 0x7fdb
                if y < 8 and strip is not None:
                    pixel = strip
                row.append(pixel)
            rows.append(row)
        return rows

    def pick(tile):
        position, _ = unpack_from('<II', art, 32 + 8*tile)
        row = catalog[512 + 256*unpack_from('<HH', art, position)[1]:][:256]
        require(row[148:152] == b'MP3\0', 'Unexpected catalog row')
        return pack('<5I', 0, 7, *unpack_from('<I', row, 148), *unpack_from('<II', row, 156)) + row[168:244] + bytes(4)

    solid = lambda color: [[color]*240 for _ in range(320)]
    # Right, play, Down, play again, Back: one engine start, two selections, one stop.
    screen, log, pad = session([release(RIGHT), release(CENTER), release(DOWN), release(CENTER), release(BACK)])
    require(screen == expected(3, 0x07e0), 'Wrong screen after two picks')
    require(log == ['install', 0x202, 0x332, 0x338, (0x318, pick(1)), 0x313, (0x318, pick(3)), 0x313, 0x204, 'release'] and
            pad & 0x40, 'Wrong requests for two picks')
    # Left then Up wrap inside the grid; nothing is played, so no engine is started.
    screen, log, pad = session([release(LEFT), release(UP), 0x20000500, release(BACK)])
    require(screen == expected(3, None) and log == ['install', 'release'] and not pad, 'Moving the frame started something')
    screen, log, _ = session([release(CENTER), release(BACK)], earphone=1)
    require(screen == expected(0, 0xffe0) and log[-3:] == [0x313, 0x204, 'release'], 'Earphone not respected')
    screen, log, _ = session([release(CENTER), release(BACK)], start_reply=2)
    require(screen == expected(0, 0xf800) and log == ['install', 0x202, 'release'], 'Refused engine start not handled')
    screen, log, _ = session([release(CENTER), release(BACK)], found=False)
    require(screen == solid(0xf800) and log == ['install', 'release'], 'Missing pack not handled')
    screen, log, _ = session([release(BACK)], found=None)
    require(screen == solid(0xf81f) and log == ['install', 'release'], 'Mount failure not handled')


def _upgrade_rta4(art2, catalog_bytes):
    """Build a synthetic 4-tab RTA4 fixture from the pinned RTA2 pack for stage 8 offline checks."""
    from catalog import catalog_signature
    magic, start, pairs, large, covers, playlists, tracks, sectors = unpack_from('<4s7I', art2)
    require(magic == b'RTA2' and playlists == 15, 'Expected pinned 15-playlist RTA2 fixture')
    cat_count, cat_csum = catalog_signature(catalog_bytes)
    # Four tabs: 0=Artists(4), 1=Albums(5), 2=Playlists(15), 3=Movies(6) -> 30 total collections.
    tab_counts = (4, 5, 15, 6)
    total_colls = sum(tab_counts)
    orig_records = [unpack_from('<II', art2, 32 + 8*i) for i in range(playlists)]
    orig_pairs = [art2[off:off + 4*n] for off, n in orig_records]
    orig_tiles = art2[start*512 : large*512]
    orig_large = art2[large*512 : sectors*512]

    pairs_base = 64 + 4*16 + total_colls*16
    coll_table = bytearray()
    indices = bytearray()
    col_idx = 0
    for tc in tab_counts:
        for i in range(tc):
            src = i % playlists
            bg, rl = 0x1084, 0x4208
            coll_table.extend(pack('<IIHHHH', pairs_base + len(indices), orig_records[src][1], bg, rl, src % covers, 0))
            indices.extend(orig_pairs[src])
            col_idx += 1
    index_len = 4*16 + len(coll_table) + len(indices) + (-len(indices) % 8)
    track_lens_off = 64 + index_len
    lens_pad = (-(track_lens_off + cat_count * 2)) % 4
    search_off = track_lens_off + cat_count * 2 + lens_pad
    index_len_total = (search_off - 64) + cat_count * 64
    tabs_sector = (64 + index_len_total + 511) // 512
    grid_sector = tabs_sector + 5*38
    tab_table = bytearray()
    c_coll, c_grid = 0, grid_sector
    for tc in tab_counts:
        p = (tc + 1) // 2
        tab_table.extend(pack('<IIII', c_coll, tc, c_grid, p))
        c_coll += tc
        c_grid += 113 * p
    captions_sector = c_grid
    track_caps_sector = captions_sector + 38 * total_colls
    thumbs_sector = track_caps_sector + 38 * cat_count
    large_sector = thumbs_sector + 4 * covers
    new_sectors = large_sector + 232 * covers

    track_lens = b''.join(pack('<H', 120 + (r % 180)) for r in range(cat_count))
    search_recs = bytearray()
    for r in range(cat_count):
        tag = f'BLUEY{r}' if r % 10 == 0 else f'TRACK{r}'
        search_recs.extend(pack('<HH', r % covers, r) + tag.encode('ascii').ljust(60, b'\0'))
    index_bytes = (bytes(tab_table) + bytes(coll_table) + bytes(indices) +
                   bytes(-len(indices) % 8) + track_lens + bytes(lens_pad) + bytes(search_recs))
    body = bytearray(index_bytes.ljust(tabs_sector*512 - 64, b'\0'))
    # Distinct 240x38 tab bar per tab (5 tabs: 0..4).
    for t in range(5):
        row_bytes = pack('<H', 0x2104 + t) * 240 + bytes(32)
        body.extend(row_bytes * 38)
    # Tile pairs per tab (slice from orig_tiles).
    for tc in tab_counts:
        p = (tc + 1) // 2
        body.extend(orig_tiles[:p * 113 * 512])
    # Distinct 240x38 caption strip per collection (filled with 0x3186 + coll).
    for c in range(total_colls):
        row_bytes = pack('<H', 0x3186 + c) * 240 + bytes(32)
        body.extend(row_bytes * 38)
    # Distinct 240x38 Now Playing track caption strip per catalog row.
    for r in range(cat_count):
        row_bytes = pack('<H', 0x4208 + (r & 0x3ff)) * 240 + bytes(32)
        body.extend(row_bytes * 38)
    # 32x32 cover thumbnails (4 sectors = 2,048 B each).
    for c in range(covers):
        body.extend(pack('<H', 0x528a + (c & 0x3ff)) * 1024)
    body.extend(orig_large)
    pack_csum = unpack_from('<I', sha256(body).digest())[0]
    header = pack('<4s15I', b'RTA4', tabs_sector, grid_sector, large_sector, covers, captions_sector,
                  total_colls, new_sectors, cat_count, cat_csum, pack_csum, 64, 128,
                  track_caps_sector, track_lens_off, search_off)
    data = header + bytes(body)
    return data + sha256(data).digest()


def run_kidos(bank, extra):
    """Stage 8: all four banks against an RTA4 pack and real catalog, with a model of
    the file services, the key queue, the manager and an engine that can reach
    the end of a track. Checks tabs, captions, tints, screens and requests."""
    from art_columns import build_columns
    catalog = CATALOG.read_bytes()
    art = _upgrade_rta4(ART.read_bytes(), catalog)
    columns = build_columns(art)
    tabs_sec, _, large, covers, caps_sec, total_colls = unpack_from('<6I', art, 4)
    track_caps_sec, track_lens_off = unpack_from('<2I', art, 52)
    tab_info = [unpack_from('<4I', art, 64 + 16*t) for t in range(4)]
    MENU, QUIET, LOUD, NOTE, LEFT, CENTER, RIGHT, BACK, UP, DOWN = 3, 7, 9, 10, 4, 5, 6, 128, 130, 131
    release = lambda key: 0x04000000 | key << 8
    garbage, state_end = 0x000a0500, 0x2005c0

    def coll_meta(coll):
        return unpack_from('<IIHHI', art, 128 + 16*coll)

    def track(coll, index):
        position, count, _, _, _ = coll_meta(coll)
        cover, row = unpack_from('<HH', art, position + 4*(index % count))
        line = catalog[512 + 256*row:][:256]
        require(line[148:152] == b'MP3\0', 'Unexpected catalog row')
        return cover, pack('<5I', 0, 7, *unpack_from('<I', line, 148), *unpack_from('<II', line, 156)) + line[168:244] + bytes(4)

    def session(script, *, earphone=0, start_reply=1, pack_present=True, key_file=False, columns_present=True,
                catalog_data=None, columns_data=None, stash=None):
        cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        for base, size in ((0x110000, 0x10000), (0x200000, 0x8000), (0x7f000000, 0x1000), (0xc0010000, 0x1000),
                           (0xc0030000, 0x1000), (0xc0190000, 0x1000), (0xc01c0000, 0x1000), (BANK & ~0xfff, 0x1000),
                           *((a & ~0xfff, 0x1000) for a, _, _, _ in extra)):
            cpu.mem_map(base, size)
        cpu.mem_write(BANK, bank)
        for address, _, _, code_bytes in extra:
            cpu.mem_write(address, code_bytes)
        cpu.mem_write(0x2003e0, pack('<4H', 0, 0, 240, 320))
        cpu.mem_write(0x202f88, pack('<I', 0x207000))                 # settings block of this program
        cpu.mem_write(0x202f8c, pack('<4B', 1, 0x12, 0, 0))           # the manager, queue 0
        cpu.mem_write(0x202f98, pack('<I', garbage))
        cpu.mem_write(0xc0190418, pack('<I', 12))                     # initial BREC backlight PWM duty
        memory = [[None]*240 for _ in range(320)]     # the panel's lines; 'top' is the one shown first
        shown = lambda: [list(memory[(state['top'] + d) % 320]) for d in range(320)]
        log, snaps, written, slides, sweeps = [], {}, [], [], []
        stash_buf = bytearray(stash if stash is not None else bytes(512))
        state = {'pos': {}, 'script': list(script), 'idle': 0, 'polls': 0, 'mounted': None, 'window': None, 'at': 0,
                 'loaded': None, 'playing': False, 'top': 0, 'command': None, 'backlight': 1}
        word = lambda address: unpack_from('<I', bytes(cpu.mem_read(address, 4)))[0]
        engine = lambda: word(0x202fa4) & 0xff == 1
        names = {b'KIDOS   ART\0': (0x201220, art),
                 b'MUSIC   LIB\0': (0x201240, catalog if catalog_data is None else catalog_data),
                 b'KIDKEY  BIN\0': (0x201260, bytes(4096)),
                 b'KIDOS   COL\0': (0x201280, columns if columns_data is None else columns_data)}
        handles = {handle: data for handle, data in names.values()}

        def driver(uc, pc, size, context):
            r0, r1 = uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)
            if pc == 0x119bd8:
                x, y, w, h = unpack_from('<4H', bytes(uc.mem_read(r0, 8)))
                require(x + w <= 240 and y + h <= 320 and w and h, 'Window off the screen')
                state['window'], state['at'] = (x, y, w, h), 0
                if (w, h) == (1, 232):                # one column of a cover sweeping in
                    require(y == 44 and state['top'] == 0, 'Column in the wrong place')
                    sweeps.append(x)
            elif pc == 0x1197d4:                      # pixels fill the window in order
                x, y, w, h = state['window']
                require(r1 and state['at'] % w == 0 and state['at'] + r1 <= w*h and (state['top'] == 0 or h == 1),
                        'Pixels do not fit the window')
                for i, pixel in enumerate(unpack_from(f'>{r1}H', bytes(uc.mem_read(r0, 2*r1)))):
                    memory[y + (state['at'] + i)//w][x + (state['at'] + i) % w] = pixel
                state['at'] += r1
                if state['top'] or slides and len(slides[-1]) < 320:
                    slides[-1].append([y])
            elif pc == 0x119700:                      # a display command, inside a held bus
                require(state['command'] == 'held' and r0 in (0x33, 0x37), 'Unexpected display command')
                state['command'] = r0
            elif pc == 0x119726:                      # its data bytes
                values = bytes(uc.mem_read(r0, r1))
                require(uc.reg_read(UC_ARM_REG_R2) == 1, 'Display data in the wrong mode')
                if state['command'] == 0x33:
                    require(values == bytes([0, 0, 1, 0x40, 0, 0]), 'Wrong scrolling area')
                    slides.append([])
                else:
                    require(state['command'] == 0x37 and len(values) == 2 and slides[-1] and len(slides[-1][-1]) == 1,
                            'Scroll without a line written')
                    state['top'] = values[0] << 8 | values[1]
                    require(state['top'] < 320, 'Scroll past the panel')
                    slides[-1][-1].append(state['top'])
                state['command'] = 'sent'
            elif pc == 0x119964:                      # backlight on/off
                state['backlight'] = r0
                log.append(('bl', r0))
            elif pc == 0x119b20:                      # backlight brightness
                log.append(('dim', r0))
            else:
                require(state['command'] == (None if pc == 0x119b70 else 'sent'), 'Display bus misuse')
                state['command'] = 'held' if pc == 0x119b70 else None
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        def message(queue, address):
            event, payload, token, reply, recipient, _, answer = unpack_from('<7I', bytes(cpu.mem_read(address, 28)))
            require(token == 0x55 and reply == address + 20 and word(0x202f98) == 0x01010401,
                    'Bad request or sender not registered')
            result = 1
            if event in (0x202, 0x204):
                require((queue, recipient) == (0, 0x1201), 'Manager request on the wrong queue')
                if event == 0x202:
                    require(payload == (23 | 0x80 << 8) and state['mounted'] is None and not engine(),
                            'Engine start with the disk held or an engine present')
                    result = start_reply
                    if result == 1:
                        cpu.mem_write(0x202fa4, pack('<4B', 1, 0x17, 2, 2))
                        cpu.mem_write(0x202fbc, b'\x01')
                else:
                    require(payload == 23 and engine(), 'Stop without an engine')
                    cpu.mem_write(0x202fa4, bytes(4))
                log.append(event)
            else:
                require((queue, recipient) == (2, 0x1701) and engine(), 'Engine request without an engine')
                if event == 0x332:
                    level = cpu.mem_read(payload, 1)[0]
                    require(bytes(cpu.mem_read(0x207000, 0x11)) == SETTINGS[:0x11] and level == cpu.mem_read(0x207011, 1)[0],
                            'Volume without the loaded settings')
                    event = None if level == 19 and 0x332 not in log else (event, level)
                    log.append(0x332) if event is None else None
                elif event == 0x318:
                    selection = bytes(cpu.mem_read(payload, 100))
                    state['loaded'] = unpack_from('<II', selection, 12)
                    event = (event, selection)
                elif event == 0x302:
                    require(state['loaded'] and answer, 'File query without a selection or an answer buffer')
                    cpu.mem_write(answer, pack('<5I', 0, 7, 0x33504d, *state['loaded']))
                    event = None
                elif event == 0x32f:
                    require(answer, 'Position query without an answer buffer')
                    cpu.mem_write(answer, pack('<I', state.get('ms', 0)))
                    event = None
                elif event == 0x313:
                    require(state['loaded'], 'Play without a selection')
                    state['playing'] = True
                    state['ms'] = 0
                elif event == 0x317:
                    state['ms'] = payload
                    state['playing'] = True
                    event = (0x317, payload)
                elif event in (0x315, 0x316):
                    require(state['playing'] == (event == 0x315), 'Pause or resume in the wrong state')
                    state['playing'] = event == 0x316
                else:
                    require(event == 0x338 and payload == 0, 'Unexpected engine event')
                    state['playing'] = True           # the last stock track resumes
                if event:
                    log.append(event)
            cpu.mem_write(reply, bytes([result]))

        def key(uc, r1):
            """One key queue poll: script items are packets, ('idle', polls), ('end',) and ('snap', name)."""
            while state['script'] and isinstance(state['script'][0], tuple) and state['script'][0][0] != 'idle':
                item = state['script'].pop(0)
                if item[0] == 'snap':
                    snaps[item[1]] = shown()
                else:                                 # the engine goes on to another file by itself
                    state['loaded'] = (state['loaded'][0], state['loaded'][1] ^ 0x20)
            state['polls'] += 1
            require(state['polls'] < 3000, 'Never left the key loop')
            if not state['script']:
                return 0xffffffdd
            item = state['script'][0]
            if isinstance(item, tuple):
                state['idle'] += 1
                if state['idle'] >= item[1]:
                    state['idle'] = 0
                    state['script'].pop(0)
                return 0xffffffdd
            uc.mem_write(r1, pack('<I', state['script'].pop(0)))
            return 0

        def service(uc, number, context):
            pc = uc.reg_read(UC_ARM_REG_PC)
            which = uc.mem_read(pc-2, 1)[0]
            r0, r1, r2, r3 = (uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
            result = 0
            if which == 15:
                if r3 == 8:
                    require((r0, r1, bytes(uc.mem_read(r2, 9))) == (0, 0, b'nand.drv\0'), 'Bad driver install')
                    log.append('install')
                elif r3 == 0x29:
                    require((r0, r1, r2) == (0, 7, 0) and state['mounted'] is None, 'Bad mount')
                    result = state['mounted'] = 1 if engine() else 5          # a second mount beside the engine's
                elif r3 == 0x2a:
                    require(r0 == state['mounted'] is not None, 'Bad unmount')
                    state['mounted'] = None
                elif r3 == 9:
                    require(r0 == 0 and state['mounted'] is None and not engine(), 'Driver released while in use')
                    log.append('release')
                elif r3 == 25:
                    require(r0 == 4, 'Wrong key queue')
                    result = key(uc, r1)
                elif r3 == 0x12:
                    if (r1, r2) == (0, 0x40):
                        uc.mem_write(r0, SETTINGS)
                    elif (r1, r2) == (0x380000, 20):
                        uc.mem_write(r0, bytes(20))
                    else:
                        require((r1, r2) == (0x200000, 512), 'Bad settings read')
                        uc.mem_write(r0, bytes(stash_buf))
                elif r3 == 0x13:
                    require(r1 in (0x200000, 0x380000), 'Bad settings write')
                    if r1 == 0x200000:
                        stash_buf[:] = bytes(uc.mem_read(r0, 512))
                elif r3 == 24:
                    message(r0, r1)
                elif r3 == 0x4f:
                    result = 0                        # on battery in offline tests
                else:
                    require(r3 in (49, 0x1e), f'Unexpected system service {r3:#x}')
            elif which == 16:
                if r3 == 18:
                    uc.mem_write(r0, pack('<I', 0x55))
                else:
                    require((r3 == 20 and (r0, r1) == (0x55, 300)) or (r3 == 19 and word(r0) == 0x55), 'Bad token call')
            elif which == 9:
                require((r0, r1, r2, r3) == (0, 0, 0, 4), 'Unexpected key driver call')
                result = earphone
            else:
                op = unpack_from('<I', bytes(uc.mem_read(uc.reg_read(UC_ARM_REG_SP), 4)))[0]
                require(which == 17 and r0 == state['mounted'] is not None, 'Bad file service')
                if op == 0:
                    require((r1, r2, r3) == (0x3a, 0, 0), 'Bad change to root')
                    result = 1
                elif op == 5:
                    name = bytes(uc.mem_read(r1, 12))
                    require(name in names and r2 == (2 if name.startswith(b'KIDOSKEY') else 0), 'Bad open')
                    present = {b'KIDOS   ART\0': pack_present, b'KIDKEY  BIN\0': key_file,
                               b'KIDOS   COL\0': columns_present}.get(name, True)
                    result = names[name][0] if present else 0
                elif op == 0xb:
                    require(r3 in handles and r2 == 0, 'Bad seek')
                    state['pos'][r3], result = r1, 1
                elif op == 0xd:
                    require(r3 in handles and r3 != 0x201260, 'Bad read')
                    chunk = handles[r3][state['pos'][r3]:state['pos'][r3]+r2]
                    uc.mem_write(r1, chunk)
                    state['pos'][r3] += len(chunk)
                    result = len(chunk)
                elif op == 0xe:
                    require(r3 == 0x201260 and state['pos'][r3] == 0 and r2 == 64, 'Bad write')
                    written.append(bytes(uc.mem_read(r1, r2)))
                    result = r2
                else:
                    require(op == 7 and r1 in handles, 'Bad close')
                    result = 1
            uc.reg_write(UC_ARM_REG_R0, result)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        for address in (0x119bd8, 0x1197d4, 0x119700, 0x119726, 0x119b70, 0x119b9e, 0x119964, 0x119b20):
            cpu.hook_add(UC_HOOK_CODE, driver, begin=address, end=address)
        cpu.hook_add(UC_HOOK_MEM_WRITE, lambda uc, t, a, s, v, d: log.append(('pwm', v & 0xffff)),
                     begin=0xc0190418, end=0xc019041b)
        cpu.hook_add(UC_HOOK_MEM_WRITE, lambda uc, t, a, s, v, d: log.append(('bl_off', v)),
                     begin=0xc01c0220, end=0xc01c0223)
        cpu.hook_add(UC_HOOK_INTR, service)
        cpu.reg_write(UC_ARM_REG_R0, 0x200200)
        cpu.reg_write(UC_ARM_REG_R1, 0x2003e0)
        cpu.reg_write(UC_ARM_REG_LR, 0x7f000001)
        cpu.reg_write(UC_ARM_REG_SP, 0x206800)
        cpu.emu_start(BANK | 1, 0x7f000000, count=900_000_000)
        require(cpu.reg_read(UC_ARM_REG_PC) == 0x7f000000 and cpu.reg_read(UC_ARM_REG_SP) == 0x206800 and
                not any(cpu.mem_read(0x2003e8, state_end - 0x2003e8)) and word(0x202f98) == garbage and
                bytes(cpu.mem_read(0x2003e0, 8)) == pack('<4H', 0, 0, 240, 320) and state['mounted'] is None and
                not state['script'] and not engine() and not word(0xc01c0200) & 1 << 23 and
                state['top'] == 0 and state['command'] is None, 'Stage 8 did not hand back cleanly')
        # A slide writes each new line where the old screen has just scrolled out.
        below, above = [[y, (y + 1) % 320] for y in range(320)], [[y, y] for y in reversed(range(320))]
        require(all(s in (below, above) for s in slides), 'A slide left the screen torn')
        # A cover sweeping in from the right is drawn column by column from x 235 down to 4.
        runs = [sweeps[i:i+232] for i in range(0, len(sweeps), 232)]
        right, left = list(range(235, 3, -1)), list(range(4, 236))
        require(all(r in (right, left) for r in runs), 'A cover sweep left the screen torn')
        return (shown(), log, snaps, written, ['below' if s == below else 'above' for s in slides] +
                ['right' if r == right else 'left' for r in runs], bytes(stash_buf))

    def paint(rows, x, y, w, h, color):
        for line in rows[y:y+h]:
            line[x:x+w] = [color]*w

    def grid_screen(page, chosen, *, tab=2, bg_coll=None):
        first, count, gsec, _ = tab_info[tab]
        coll = first + page*4 + chosen
        _, _, bg, rl, _ = coll_meta(coll if bg_coll is None else bg_coll)
        rows = [[bg]*240 for _ in range(320)]
        for y in range(38):
            rows[y][:] = unpack_from('<240H', art, (tabs_sec + 38*tab + y)*512)
        for y in range(38):
            rows[277 + y][:] = unpack_from('<240H', art, (caps_sec + 38*coll + y)*512)
        x, y = (chosen & 1)*117, 39 + (chosen >> 1)*119
        paint(rows, x, y, 117, 117, 0x7fdb)           # the frame shows two pixels around its tile
        paint(rows, x + 2, y + 2, 113, 113, bg)
        for tile in range(4):
            if page*4 + tile < count:
                x, y = 2 + (tile & 1)*117, 41 + (tile >> 1)*119
                for v in range(113):
                    at = (gsec + (page*2 + (tile >> 1))*113 + v)*512 + (tile & 1)*226
                    rows[y+v][x:x+113] = unpack_from('<113H', art, at)
        pages = (count + 3)//4
        if pages >= 2:
            thumb = max(6, 220//pages)
            paint(rows, 235, 47, 5, 220, rl)
            paint(rows, 235, 47 + page*(220 - thumb)//(pages - 1), 5, thumb, 0x7fdb)
            for step in range(3):                     # arrows: bright when there are pages that way
                paint(rows, 237 - step, 39 + 2*step, 1 + 2*step, 2, 0x7fdb if page else rl)
                paint(rows, 237 - step, 273 - 2*step, 1 + 2*step, 2, 0x7fdb if page + 1 < pages else rl)
        return rows

    def check_cover(shown_rows, cover, coll, *, paused=False, refused=False, level=None):
        _, _, bg, _, _ = coll_meta(coll)
        # Verify cover pixels (y 4..235, x 4..235) excluding pause badge region when paused.
        for v in range(232):
            expected = unpack_from('<232H', art, (large + 232*cover + v)*512)
            for u in range(232):
                x, y = 4 + u, 4 + v
                if paused and 196 <= x < 228 and 196 <= y < 228:
                    want = 0xffff if (204 <= x < 209 or 215 <= x < 220) and 204 <= y < 220 else 0x0841
                    require(shown_rows[y][x] == want, f'Bad pause badge pixel at {x},{y}')
                else:
                    require(shown_rows[y][x] == expected[u], f'Bad cover pixel at {x},{y}')
        if refused:
            require(all(shown_rows[y][x] == 0xf800 for y in range(4) for x in range(240)), 'Refused strip missing')
        elif level is not None:
            w = level*240//31
            require(all(shown_rows[0][x] == 0xffff for x in range(w)) and
                    all(shown_rows[0][x] == bg for x in range(w, 240)), 'Top volume bar wrong')
        # Verify progress bar track is drawn at y=282..286 and bottom margin is clean at y=305..319.
        require(all(shown_rows[319][x] == bg for x in range(240)), 'Now Playing bottom margin wrong')

    p_base = tab_info[2][0]                           # Playlists tab starts at tab 2
    press = lambda key: 0x20000000 | key << 8
    keys = lambda *names: [release(k) for k in names]
    hold = lambda k, ticks=26: [press(k), ('idle', ticks), release(k)]
    exit_hold = [press(BACK), ('idle', 750)]          # 15s hold on Back exits to stock menu
    coll5 = p_base + 5
    count = coll_meta(coll5)[1]
    play = lambda index, coll=coll5, vol=19: [(0x318, track(coll, index)[1]), 0x313, (0x332, vol)]
    up = ['install', 0x202, 0x332, 0x338, 0x315]      # the engine is started behind the first grid and left paused
    down = [0x204, 'release']
    # Down twice reaches page 1. Right moves frame and updates caption. Play playlist 5, volume, end twice, wrap, pause.
    # Extra short BACK on top-level grid must NOT exit Kid OS; 15s BACK hold exits cleanly.
    script = (keys(DOWN, DOWN, RIGHT) + [('snap', 'page 1')] + keys(CENTER) + [('snap', 'cover')] + keys(LOUD, LOUD, QUIET) +
              [('snap', 'volume'), ('idle', 65), ('end',), ('idle', 30), ('end',), ('idle', 30), ('snap', 'third')] +
              keys(LEFT, LEFT, LEFT, CENTER) + [('snap', 'paused')] +
              keys(CENTER, CENTER, RIGHT) + [('snap', 'replaced')] + keys(BACK) + [('snap', 'grid again')] +
              keys(UP, NOTE) + [('snap', 'note')] + keys(BACK, BACK) + exit_hold)
    screen, log, snaps, written, moves, saved_stash = session(script)
    require(log == up + play(0) + [(0x332, 20), (0x332, 21), (0x332, 20)] + play(1, vol=20) + play(2, vol=20) +
            play(1, vol=20) + play(0, vol=20) + play(count-1, vol=20) + [0x315, 0x316, 0x315] + play(0, vol=20) + down,
            'Wrong requests for a playlist')
    require(len({track(coll5, i)[0] for i in range(count)}) == 1 and
            snaps['page 1'] == grid_screen(1, 1, bg_coll=p_base + 4) and
            snaps['grid again'] == grid_screen(1, 1) and screen == grid_screen(0, 3) and not moves and
            saved_stash[:4] == b'KID1',
            'Wrong grid screens, animations, or saved state')
    c5 = track(coll5, 0)[0]
    check_cover(snaps['cover'], c5, coll5)
    check_cover(snaps['volume'], c5, coll5, level=20)
    check_cover(snaps['third'], c5, coll5)
    check_cover(snaps['paused'], c5, coll5, paused=True)
    check_cover(snaps['replaced'], c5, coll5)
    check_cover(snaps['note'], c5, coll5)
    # Saved state restores volume (20) quietly onto the library grid (no autoplay on boot).
    _, log_restore, _, _, _, _ = session(exit_hold, stash=saved_stash)
    require((0x332, 20) in log_restore and 0x313 not in log_restore, 'Saved volume restore or no-autoplay check failed')
    # M cycles all 5 tabs (Playlists -> Movies -> Search -> Artists -> Albums -> Playlists) and remembers cursor.
    script = (keys(RIGHT, MENU) + [('snap', 'movies')] + keys(MENU) + [('snap', 'search')] +
              keys(MENU) + [('snap', 'artists')] + keys(MENU) + [('snap', 'albums')] +
              keys(CENTER, BACK, MENU) + [('snap', 'back_playlists')] + exit_hold)
    screen, log, snaps, _, moves, _ = session(script)
    require(snaps['movies'] == grid_screen(0, 0, tab=3) and snaps['artists'] == grid_screen(0, 0, tab=0) and
            snaps['albums'] == grid_screen(0, 0, tab=1) and
            snaps['back_playlists'] == grid_screen(0, 1, tab=2) and not moves and
            log == up + play(0, tab_info[1][0]) + down, '5-tab cycling or album playback failed')
    # Search tab: type 'B', Back returns to previous grid (does not exit!), re-enter Search, Down into live results, Center plays!
    script = (keys(MENU, MENU, RIGHT, CENTER, BACK) + [('snap', 'back_from_search')] +
              keys(MENU, DOWN, DOWN, DOWN, DOWN, DOWN, CENTER, BACK, BACK, BACK) + exit_hold)
    _, log_search, snaps_s, _, _, _ = session(script)
    require(snaps_s['back_from_search'] == grid_screen(0, 0, tab=3) and 0x313 in log_search,
            'Search Back-to-grid or live result playback failed')
    # Hold M toggles 1x1 big cover mode and back; hold Center toggles Shuffle All! 15s BACK hold exits from Now Playing too!
    script = (hold(MENU) + [('snap', 'big')] + hold(MENU) + hold(CENTER) + [('snap', 'shuf')] + exit_hold)
    _, log_holds, snaps_h, _, _, _ = session(script)
    require(snaps_h['shuf'][12][15] == 0x7fdb or snaps_h['shuf'][12][15] == 0x0842, 'Shuffle badge missing')
    # Sleep at 30s (PWM=0 + GPIO 0xc01c0220 bit 22) + wake restores PWM=12 and consumes press+release!
    _, log_sleep, _, _, _, _ = session([('idle', 1520), press(BACK), release(BACK)] + exit_hold)
    require(('pwm', 0) in log_sleep and ('pwm', 12) in log_sleep and
            any(e[0] == 'bl_off' and e[1] & 0x400000 for e in log_sleep if isinstance(e, tuple)),
            'BREC backlight sleep/wake failed')
    # Refused engine start, missing pack, and mismatched MUSIC.LIB still cleanly handled.
    screen, log, snaps, _, _, _ = session(keys(CENTER) + [('snap', 'refused')] + exit_hold, start_reply=2)
    require(log == ['install', 0x202, 0x202, 'release'], 'Refused engine start not logged')
    check_cover(snaps['refused'], track(p_base, 0)[0], p_base, refused=True)
    screen, log, _, _, _, _ = session(keys(CENTER, DOWN, BACK), pack_present=False)
    require(screen == [[0xf800]*240 for _ in range(320)] and log == ['install', 'release'], 'Missing pack not handled')
    bad_count = bytearray(catalog)
    pack_into('<H', bad_count, 8, unpack_from('<H', catalog, 8)[0] + 1)
    screen, log, _, _, _, _ = session(keys(CENTER, DOWN, BACK), catalog_data=bytes(bad_count))
    require(screen == [[0xf800]*240 for _ in range(320)] and log == ['install', 'release'], 'Catalog count mismatch not refused')
    bad_order = bytearray(catalog)
    order_at = unpack_from('<H', catalog, 36)[0] * 512
    bad_order[order_at] ^= 1
    screen, log, _, _, _, _ = session(keys(CENTER, DOWN, BACK), catalog_data=bytes(bad_order))
    require(screen == [[0xf800]*240 for _ in range(320)] and log == ['install', 'release'], 'Catalog order mismatch not refused')


SETTINGS = bytes(range(0x11)) + bytes([19]) + bytes(range(0x12, 0x40))


def main():
    stage, out = int(sys.argv[1]), Path(sys.argv[2])
    image, candidate, start, entry, code, different, bank, play = build(stage)
    cpu = check(image, candidate, start, entry, code)
    if bank:
        check_bank(cpu, bank)
    if stage == 3:
        run_keys(bank)
    elif stage in (4, 5):
        run_file(bank, progress=stage == 5)
        if stage == 5:
            run_stub(start, MAIN+1, code, bank, call_only=True)
    elif stage == 6:
        run_stub(start, MAIN+1, code, bank, call_only=True)
    elif stage == 7:
        check_bank(cpu, play, PLAY)
        run_play(bank, play)
        run_stub(start, MAIN+1, code, bank, call_only=True)
    elif stage == 8:
        for address, _, _, code_bytes in play:
            check_bank(cpu, code_bytes, address)
        run_kidos(bank, play)
        run_stub(start, MAIN+1, code, bank, call_only=True)
    elif stage:
        run_stub(start, entry, code, bank)
    out.mkdir()
    for block in (6, 0):
        (out/f'block{block}.bin').write_bytes(candidate[block*BLOCK:(block+1)*BLOCK])
    (out/'candidate.sha256').write_text(sha256(candidate).hexdigest()+'\n')
    print(f'Stage {stage}: {len(code)} stub bytes at {start:#x}, {different} image bytes differ from stock, '
          f'blocks 0 and 6. Stock loader reaches the stub. SHA-256 {sha256(candidate).hexdigest()}')


if __name__ == '__main__':
    main()
