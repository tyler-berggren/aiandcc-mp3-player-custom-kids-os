# /// script
# dependencies = ["unicorn", "pyelftools"]
# ///
"""Offline build and emulation of the service-mode BREC job. No device access.

The job runs the stock BREC main through table creation with program and
erase replaced by counters. See writer.md. Nothing here is an installer.
"""
import io
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack_from

from elftools.elf.elffile import ELFFile
from unicorn import (Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_CODE,
                     UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE)
from unicorn.arm_const import *

HERE = Path(__file__).resolve().parent
PRIVATE = HERE.parent/'backups/m6/private/2026-12-17/firmware'
BREC, JOB, RES, BUF, STACK = 0x10e900, 0x11b000, 0x11b400, 0x11c000, 0x10e800
CORE_SHA = None


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def branch(source, target, link):
    """Thumb-2 B.W or BL."""
    offset = target - (source + 4)
    require(-(1 << 24) <= offset < (1 << 24) and not offset & 1, 'Branch out of range')
    s = offset >> 24 & 1
    i1, i2 = offset >> 23 & 1, offset >> 22 & 1
    j1, j2 = (i1 ^ 1) ^ s, (i2 ^ 1) ^ s
    high = 0xf000 | s << 10 | (offset >> 12 & 0x3ff)
    low = (0xd000 if link else 0x9000) | j1 << 13 | j2 << 11 | (offset >> 1 & 0x7ff)
    return pack('<HH', high, low)


def job_code():
    obj = subprocess.check_output(['clang', '--target=armv7m-none-eabi', '-c',
                                   str(HERE/'brec_job.S'), '-o', '-'])
    elf = ELFFile(io.BytesIO(obj))
    text = elf.get_section_by_name('.text')
    require(not any(s['sh_type'] in ('SHT_REL', 'SHT_RELA') and s.num_relocations()
                    for s in elf.iter_sections()), 'Job needs linking')
    symbols = {s.name: s['st_value'] & ~1 for s in elf.get_section_by_name('.symtab').iter_symbols()}
    return text.data(), symbols


def stock_core():
    data = (PRIVATE/'brec0.bin').read_bytes()[:47104]
    require(data == (PRIVATE/'brec1.bin').read_bytes()[:47104], 'Boot cores differ')
    return data


def patched_core(symbols, writes=False, boot=False):
    """writes leaves stock program and erase in place. boot lets main go on to its image check."""
    core = bytearray(stock_core())

    def put(address, expected, new):
        at = address - BREC
        require(core[at:at+len(expected)] == expected, f'Unexpected stock bytes at {address:#x}')
        core[at:at+len(new)] = new

    put(0x10ee00, bytes.fromhex('9847'), bytes.fromhex('00bf'))          # no welcome, no ROM handoff
    if not boot:
        put(0x10ee2a, bytes.fromhex('00221146'), branch(0x10ee2a, JOB+symbols['resume'], True))
    put(0x115216, bytes.fromhex('2de9f74f'), branch(0x115216, JOB+symbols['log_stub'], False))
    put(0x117d94, bytes.fromhex('2de9f041'), bytes.fromhex('704700bf'))  # keep the ROM's clocks for USB
    put(0x119496, bytes.fromhex('0861'), bytes.fromhex('00bf'))          # keep the NAND clock as found
    if not writes:
        put(0x114c44, bytes.fromhex('70b53f4d'), branch(0x114c44, JOB+symbols['program_stub'], False))
        put(0x114698, bytes.fromhex('f0b587b0'), branch(0x114698, JOB+symbols['erase_stub'], False))
    return bytes(core)


class PowerCut(Exception):
    pass


TABLE = (2000, 2002, 2003, 2004, 2005, 2006, 2007, 2013, 2014, 2015, 2016, 2017, 2018, 2019)


READER, REGS, REGS_OUT = 0x11a400, 0x11aa00, 0x11ac00
READER_SHA = '476ab711e19a737b5267b17d5c247de9802423f9d1d36469866e57c14af9d59b'


def regs_code():
    obj = subprocess.check_output([
        'clang', '--target=armv7m-none-eabi', '-mthumb', '-Oz', '-ffreestanding',
        '-fno-stack-protector', '-c', str(HERE/'brec_regs.c'), '-o', '-'])
    elf = ELFFile(io.BytesIO(obj))
    require(not any(s['sh_type'] in ('SHT_REL', 'SHT_RELA') and
                    s['sh_info'] == elf.get_section_index('.text')
                    for s in elf.iter_sections()), 'Register probe needs linking')
    symbol, = elf.get_section_by_name('.symtab').get_symbol_by_name('entry_main')
    require(symbol['st_value'] == 1, 'Unexpected probe entry')
    return elf.get_section_by_name('.text').data()


def check_regs(code):
    """The probe must only read registers and write its own result block."""
    cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    for base, size in ((0x100000, 0x40000), (0xc0000000, 0x200000), (0xe0000000, 0x100000),
                       (0x7f000000, 0x1000)):
        cpu.mem_map(base, size)
    cpu.mem_write(REGS, code)
    cpu.mem_write(0xc0001008, pack('<I', 0x603))
    writes = []
    cpu.hook_add(UC_HOOK_MEM_WRITE, lambda uc, t, a, s, v, d: writes.append(a))
    cpu.reg_write(UC_ARM_REG_SP, 0x101780)
    cpu.reg_write(UC_ARM_REG_LR, 0x7f000001)
    cpu.emu_start(REGS | 1, 0x7f000000, count=2000)
    stack = [a for a in writes if 0x101700 <= a < 0x101780]
    require(cpu.reg_read(UC_ARM_REG_PC) == 0x7f000000 and cpu.reg_read(UC_ARM_REG_R0) == REGS_OUT
            and all(REGS_OUT <= a < REGS_OUT+0x80 for a in writes if a not in stack),
            'Register probe wrote outside its result')


def reader_code():
    data = (PRIVATE/'page-status/reader.bin').read_bytes()
    require(sha256(data).hexdigest() == READER_SHA, 'Unpinned reader')
    for base in (0x118000, READER):          # position independent
        cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        for start, size in ((0x100000, 0x40000), (0xc0000000, 0x200000), (0xe0000000, 0x100000)):
            cpu.mem_map(start, size)
        cpu.mem_write(base, data)
        system, ram = {}, []
        cpu.hook_add(UC_HOOK_MEM_WRITE, lambda uc, t, a, s, v, d: system.__setitem__(a, v),
                     begin=0xe0000000, end=0xe00fffff)
        cpu.hook_add(UC_HOOK_MEM_WRITE, lambda uc, t, a, s, v, d: ram.append(a),
                     begin=0x100000, end=0x13ffff)
        cpu.reg_write(UC_ARM_REG_SP, 0x101780)
        cpu.emu_start(base | 1, 0, count=3000)
        vector = unpack_from('<I', bytes(cpu.mem_read(base+0x400+0x70, 4)))[0]
        require(system.get(0xe000ed08) == base+0x400 and vector == base+0xe9 and
                base+0x400 <= min(ram) and max(ram) < base+0x500, 'Reader is not relocatable')
    return data


class Machine:
    def __init__(self, core, code, nand=None, trace=False):
        self.cpu = cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        self.trace, self.log, self.commands, self.reads = trace, [], [], []
        self.nand = {} if nand is None else nand
        cpu.mem_map(0x100000, 0x80000)         # the erase path reads into 0x148000
        cpu.mem_map(0x200000, 0x8000)
        cpu.mem_map(0x300000, 0x8000)
        cpu.mem_map(0xc0000000, 0x200000)
        cpu.mem_map(0xe0000000, 0x100000)
        cpu.mem_map(0x7f000000, 0x1000)
        snapshot = PRIVATE/'ram-state/ram.bin'
        if snapshot.exists():
            cpu.mem_write(0x100000, snapshot.read_bytes())
        cpu.mem_write(BREC, core)
        cpu.mem_write(JOB, code)
        cpu.mem_write(RES, bytes(0xc00))
        cpu.mem_write(RES, pack('<II', RES+0x10, 0x3f0))
        cpu.mem_write(RES+0x10, b'RJOB')
        cpu.hook_add(UC_HOOK_CODE, self.logger, begin=0x115216, end=0x115216)
        cpu.hook_add(UC_HOOK_CODE, self.page_read, begin=0x114af6, end=0x114af6)
        cpu.hook_add(UC_HOOK_CODE, self.select, begin=0x1150e8, end=0x1150e8)
        cpu.hook_add(UC_HOOK_CODE, self.dma_copy, begin=0x115340, end=0x115340)
        self.erase_requests, self.program_requests = [], []
        cpu.hook_add(UC_HOOK_CODE, lambda uc, *a: self.erase_requests.append(
            (uc.reg_read(UC_ARM_REG_R1), uc.reg_read(UC_ARM_REG_LR))), begin=0x114698, end=0x114698)
        cpu.hook_add(UC_HOOK_CODE, lambda uc, *a: self.program_requests.append(
            unpack_from('<IIHHB', bytes(uc.mem_read(uc.reg_read(UC_ARM_REG_R0), 13)))[2:]),
            begin=0x114c44, end=0x114c44)
        self.chip = 0xff
        self.pages, self.last = [], 0
        self.writable, self.events, self.active, self.power = False, [], 0, -1
        self.protected = set(range(0, 5)) | set(TABLE[7:])     # boot records and the mirror
        self.loose = set()
        self.fail_status = 0
        cpu.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.device,
                     begin=0xc0000000, end=0xc01fffff)
        # Clock, power and watchdog state measured in service mode on December 17.
        self.measured = {0xc0000110: 0x9e, 0xc0000114: 0x88, 0xc0001000: 0x23000002,
                         0xc0001010: 0x211, 0xc0010000: 0x32e75118}
        for address, value in self.measured.items():
            cpu.mem_write(address, pack('<I', value))
        cpu.mem_write(0xc0000000, pack('<I', 0x18603))
        cpu.mem_write(0xc0001008, pack('<I', 0x08008603))

    def ret(self, value=None):
        cpu = self.cpu
        if value is not None:
            cpu.reg_write(UC_ARM_REG_R0, value)
        cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

    def logger(self, cpu, pc, size, data):
        text = bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R0), 64)).split(b'\0')[0].decode('latin1')
        value = cpu.reg_read(UC_ARM_REG_R1)
        self.log.append((text.strip(), value))
        if self.trace:
            print(f'  log: {text.strip()} {value:#x}')

    def dma_copy(self, cpu, pc, size, data):
        """Stock copies memory through the DMA controller: (source, destination, words)."""
        source, target, count = (cpu.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
        cpu.mem_write(target, bytes(cpu.mem_read(source, count*4)))
        self.ret()

    def select(self, cpu, pc, size, data):
        self.chip = cpu.reg_read(UC_ARM_REG_R0)
        if self.chip != 0xff:
            self.active = self.chip

    def page_read(self, cpu, pc, size, data):
        """Function-level model. 1 good, 0xff blank, 0 uncorrectable."""
        args = cpu.reg_read(UC_ARM_REG_R0)
        buf, spare, block, page, chip, first, count = unpack_from('<IIHHBBB', bytes(cpu.mem_read(args, 15)))
        self.pages.append((chip, block, page, first, count))
        stored = self.nand.get((chip, block, page))
        if self.trace:
            print(f'  page chip {chip} block {block} page {page} sectors {first}+{count} '
                  f'spare {bool(spare)} {"hit" if stored else "blank"}')
        if stored == 'bad':
            return self.ret(0)
        body, tag = stored or (b'\xff'*0x4000, b'\xff'*8)
        if 0x308000 <= buf <= 0x20000000:      # stock DMA translation of bank aliases only
            buf = (buf & 0x1ffff) + 0x100000
        if count:
            cpu.mem_write(buf, body[first*512:(first+count)*512])
        if spare:                      # two spare bytes per sector read, eight at most
            cpu.mem_write(spare, tag[2*first:min(8, 2*(first+count))])
        self.ret(1 if stored else 0xff)

    def peek(self, key):
        """Model lookup that does not count as a stock read."""
        seen = len(getattr(self.nand, 'unmodeled', ()))
        found = self.nand.get(key)
        del getattr(self.nand, 'unmodeled', [])[seen:]
        return found

    def erase(self, row):
        block = row // 512
        self.events.append(('erase', self.active, block))
        require(row % 512 == 0 and not (self.active == 0 and block in self.protected),
                f'Erase of protected block {block}')
        for key in [k for k in self.nand if k[0] == self.active and k[1] == block]:
            del self.nand[key]
        if self.active:
            self.nand.erased_other.setdefault(self.active, set()).add(block)
        else:
            self.nand.erased.add(block)

    def program(self):
        """DMA program just started. Take the page and its spare bytes from the registers."""
        cpu = self.cpu
        word = lambda address: unpack_from('<I', bytes(cpu.mem_read(address, 4)))[0]
        row, source = word(0xc0150018), word(0xc0070408)
        if 0x10000000 <= source < 0x10008000:
            source -= 0xfe00000
        elif 0x18000000 <= source < 0x18008000:
            source -= 0x17d00000
        block, page = divmod(row, 512)
        key = self.active, block, page
        self.events.append(('program', *key))
        require(not (self.active == 0 and block in self.protected), f'Program of protected block {block}')
        require(self.peek(key) is None, f'Program of a written page {key}')
        require(page == 0 or self.peek((self.active, block, page-1)) is not None or
                key[:2] in self.loose, f'Out of order program {key}')
        self.power -= 1
        if self.power == 0:
            self.nand[key] = 'bad'                     # torn page
            raise PowerCut()
        self.nand[key] = bytes(cpu.mem_read(source, 0x4000)), bytes(cpu.mem_read(0xc015004c, 8))

    def device(self, cpu, access, address, size, value, data):
        if access != UC_MEM_WRITE:
            if address == 0xc0150004:
                cpu.mem_write(address, pack('<I', 0x51a))
            elif address == 0xc0150010:
                word = {0x90: 0x3c648489, 0x70: 0xe0}.get(self.last, 0xe0)
                if self.last == 0x70 and self.fail_status:
                    self.fail_status -= 1
                    if not self.fail_status:
                        word = 0xe1                      # the last program or erase failed
                        self.events.append(('status-fail',))
                if self.last == 0x90:
                    self.id_reads = getattr(self, 'id_reads', 0) + 1
                    word = (0x3c648489, 0x00000ca5)[(self.id_reads - 1) % 2]
                cpu.mem_write(address, pack('<I', word))
            elif address in (0xc0070404, 0xc0070104):
                cpu.mem_write(address, bytes(4))
        if access == UC_MEM_WRITE:
            if address == 0xc0150020:
                self.last = value & 0xff
                if self.writable and value == 0xd060:
                    self.erase(unpack_from('<I', bytes(cpu.mem_read(0xc0150018, 4)))[0])
                elif self.writable and value == 0x80:
                    self.armed = True
            elif address == 0xc0070404 and value & 1 and getattr(self, 'armed', False):
                self.armed = False
                self.program()
            if 0xc0150020 <= address <= 0xc0150034:
                self.commands.append((address & 0xff, value))
                require(self.writable or address != 0xc0150020 or value & 0xff not in (0x80, 0x60, 0x85),
                        f'Program or erase command {value:#x}')
            if self.trace:
                print(f'  write {address:#x} = {value:#x} pc {cpu.reg_read(UC_ARM_REG_PC):#x}')
        else:
            self.reads.append(address)
            if self.trace == 2:
                print(f'  read {address:#x} pc {cpu.reg_read(UC_ARM_REG_PC):#x}')

    def run(self, command=0, sector=0, count=32, limit=50_000_000):
        cpu = self.cpu
        cpu.mem_write(RES+0xc, pack('<I', command))
        cpu.mem_write(RES+0x24, pack('<II', sector, count))
        cpu.reg_write(UC_ARM_REG_SP, 0x101780)
        cpu.reg_write(UC_ARM_REG_LR, 0x7f000001)
        cpu.emu_start(JOB | 1, 0x7f000000, count=limit)
        pc = cpu.reg_read(UC_ARM_REG_PC)
        for address, value in self.measured.items():
            require(unpack_from('<I', bytes(cpu.mem_read(address, 4)))[0] == value,
                    f'Clock or power register {address:#x} changed')
        return pc, unpack_from('<8I', bytes(cpu.mem_read(RES+0x10, 32)))


def geometry(machine):
    """Stock init output, before any table is read."""
    cpu = machine.cpu
    stop = []
    hook = cpu.hook_add(UC_HOOK_CODE, lambda uc, *a: (stop.append(1), uc.emu_stop()),
                        begin=0x1179a4, end=0x1179a4)
    machine.run()
    cpu.hook_del(hook)
    require(stop, 'Init never reached table creation')
    return bytes(cpu.mem_read(0x203770, 0x44)), bytes(cpu.mem_read(0x203600, 0x20))


class ImageNand(dict):
    """Fourteen 8 MiB blocks backed by the pinned image. Physical block = 100 + logical."""
    def __init__(self, image):
        super().__init__()
        self.image = image

    def get(self, key, default=None):
        chip, block, page = key
        if key in self or chip or not 100 <= block < 114:
            return super().get(key, default)
        logical = block - 100
        position = (logical % 7 * 512 + page) * 0x4000
        body = self.image[position:position+0x4000]
        if logical >= 7 and position == len(self.image):
            body = self.image[:0x2000]
        if not body:
            return default
        tag = pack('<BBHHH', 0xff, 0x40, logical, page, 1)
        return body.ljust(0x4000, b'\xff'), tag


def happy_path(core, code):
    """Job mechanics only. Table creation is replaced, so this says nothing about stock tables."""
    image = (PRIVATE/'stock.lfi').read_bytes()
    require(sha256(image).hexdigest() ==
            '6e25b56fb83da1f23954b9126ed689010485488994e7dd001d179f0d14241756', 'Unpinned image')
    machine = Machine(core, code, ImageNand(image))
    cpu = machine.cpu
    low = [STACK]

    def table(uc, pc, size, data):
        if pc == 0x1179a4:
            uc.mem_write(0x203a00, pack('<14H', *range(100, 114)))
            uc.mem_write(0x2037b4+8, pack('<I', 0x203a00))
            machine.ret(1)
        else:
            machine.ret()
    for address in (0x1179a4, 0x1188c4, 0x119818):
        cpu.hook_add(UC_HOOK_CODE, table, begin=address, end=address)
    cpu.hook_add(UC_HOOK_CODE, lambda uc, *a: low.append(min(low.pop(), uc.reg_read(UC_ARM_REG_SP))),
                 begin=BREC, end=BREC+len(core))
    try:
        pc, result = machine.run()
    except Exception as error:
        raise SystemExit(f'{error} at {cpu.reg_read(UC_ARM_REG_PC):#x} lr {cpu.reg_read(UC_ARM_REG_LR):#x} '
                         f'r0 {cpu.reg_read(UC_ARM_REG_R0):#x} r1 {cpu.reg_read(UC_ARM_REG_R1):#x} log {machine.log[-3:]}')
    require(pc == 0x7f000000 and result[:5] == (0x424f4a52, 2, 0, 0, 0), f'Job failed {result}')
    require(bytes(cpu.mem_read(BUF, 0x4000)) == image[:0x4000], 'Wrong header')
    require(cpu.reg_read(UC_ARM_REG_SP) == 0x101780, 'Stack not restored')
    state = bytes(cpu.mem_read(RES+0x40, 0x300))
    require(state[0x170:0x178] == bytes.fromhex('8984643ca50c0000'), 'No geometry snapshot')
    for sector, count in ((32, 32), (102816, 32), (7*512*32, 32), (7*512*32+102848, 16)):
        pc, result = machine.run(1, sector, count)
        source = sector*512 if sector < 7*512*32 else sector*512 - 56*2**20
        expected = image[:count*512] if source == len(image) else image[source:source+count*512]
        require(pc == 0x7f000000 and result[1:5] == (2, 0, 0, 0) and
                bytes(cpu.mem_read(BUF, count*512)) == expected, f'Wrong read at {sector}')
    logged = unpack_from('<I', bytes(cpu.mem_read(RES+0x34, 4)))[0]
    require(logged == len(machine.log) and logged > 8, 'Log counter disagrees')
    pc, result = machine.run(3, 0x203770, 0x44)
    require(pc == 0x7f000000 and result[1] == 2 and
            bytes(cpu.mem_read(BUF, 8)) == bytes.fromhex('8984643ca50c0000'), 'Memory copy failed')
    pc, result = machine.run(4, 105 | 7 << 16, 32)
    require(pc == 0x7f000000 and result[1:3] == (2, 1) and
            bytes(cpu.mem_read(BUF, 0x4000)) == image[(5*512+7)*0x4000:(5*512+8)*0x4000] and
            bytes(cpu.mem_read(RES+0x4c0, 8)) == pack('<BBHHH', 0xff, 0x40, 5, 7, 1), 'Raw page read failed')
    pc, result = machine.run(4, 9, 32 | 2 << 8)
    require(machine.pages[-1][:3] == (2, 9, 0), 'Raw page read ignored the chip')
    pc, result = machine.run(4, 300, 1)
    require(result[1:3] == (2, 0xff) and bytes(cpu.mem_read(RES+0x4c0, 8)) == b'\xff'*8, 'Blank page not reported')
    require(not any(v & 0xff in (0x80, 0x60, 0x85, 0x10, 0xd0) and reg == 0x20
                    for reg, v in machine.commands), 'Write command issued')
    print(f'Job mechanics: header, primary, mirror and marker reads match. '
          f'Deepest stack {STACK-low[0]} bytes.')


def blank_nand(core, code):
    """Worst case. Stock tries to rebuild tables. Every program lands in the counter."""
    machine = Machine(core, code)
    pc, result = machine.run(limit=200_000_000)
    programs, erases = result[3], result[4]
    require(programs + erases and not any(reg == 0x20 and v & 0xff in (0x80, 0x60, 0x85)
                                 for reg, v in machine.commands), 'Unexpected blank NAND result')
    print(f'Blank NAND: stock requested {programs} programs and {erases} erases, none issued. '
          + ('The job returned.' if pc == 0x7f000000 else f'Stock stalled at {pc:#x}.'))


if __name__ == '__main__':
    code, symbols = job_code()
    core = patched_core(symbols)
    stock = stock_core()
    changed = [i for i in range(len(core)) if core[i] != stock[i]]
    require(len(changed) <= 24 and len(code) <= 0x400, 'Unexpected patch or job size')
    state, _ = geometry(Machine(core, code))
    require(state[0xb] == 32 and state[0xc] == 32 and unpack_from('<H', state, 0xe)[0] == 14
            and unpack_from('<4H', state, 0x14) == (512, 512, 512, 2048), 'Unexpected stock geometry')
    print(f'Job {len(code)} bytes, {len(changed)} BREC bytes patched. Stock init reports 16 KiB pages, '
          '512 pages per block, 14 image blocks, 2,048 NAND blocks.')
    happy_path(core, code)
    blank_nand(core, code)
    regs = regs_code()
    check_regs(regs)
    reader = reader_code()
    require(len(reader) <= 0x400 and len(regs) <= 0x200, 'Helper too large')
    print(f'Reader relocates to {READER:#x}. Register probe {len(regs)} bytes reads only.')
    if len(sys.argv) >= 3 and sys.argv[1] == '--build':
        out = Path(sys.argv[2])
        out.mkdir()
        if sys.argv[3:] == ['--writes']:
            # Stock program and erase stay live. Only for a session the owner has approved.
            core = patched_core(symbols, writes=True)
            (out/'WRITES').write_text('This build can program and erase NAND.\n')
        for name, data in (('reader.bin', reader), ('regs.bin', regs), ('core.bin', core), ('job.bin', code)):
            (out/name).write_bytes(data)
            print(f'{sha256(data).hexdigest()}  {name}')


class CapturedNand(dict):
    """NAND model from one read-only session. Writes land in the dict itself."""
    def __init__(self, session='brec-full'):
        super().__init__()
        self.image = (PRIVATE/'stock.lfi').read_bytes()
        self.folder = PRIVATE/session
        self.heads, self.head_tags = ((self.folder/name).read_bytes() for name in ('first-sectors.bin', 'scan.bin'))
        tags = (self.folder/'blocks-tags.bin').read_bytes()
        self.body = (self.folder/'blocks.bin').open('rb')
        self.full = {}
        for index in range(len(tags)//16):
            word = unpack_from('<I', tags, index*16+12)[0]
            self.full[word & 0xffff, word >> 16] = index, tags[index*16:index*16+16]
        self.blocks = {block for block, _ in self.full}
        self.unmodeled, self.erased, self.erased_other = [], set(), {}
        # The other three dies hold only their own tables in blocks 0-9.
        other = PRIVATE/'brec-chipmeta'
        tags = (other/'blocks-tags.bin').read_bytes()
        self.other_body = (other/'blocks.bin').open('rb')
        self.other = {}
        for index in range(len(tags)//16):
            word = unpack_from('<I', tags, index*16+12)[0]
            self.other[word >> 12 & 3, word & 0xfff, word >> 16] = index, tags[index*16:index*16+16]
        self.other_heads = {chip: ((PRIVATE/f'brec-chips/heads-{chip}.bin').read_bytes(),
                                   (PRIVATE/f'brec-chips/scan-{chip}.bin').read_bytes()) for chip in (1, 2, 3)}

    @staticmethod
    def entry(tags, index, body):
        code = unpack_from('<I', tags, index*16)[0]
        if code == 0xff:
            return None
        return 'bad' if code == 0 else (body.ljust(0x4000, b'\0'), tags[index*16+4:index*16+12])

    def get(self, key, default=None):
        chip, block, page = key
        if key in self:
            return self[key]
        if chip:
            if block in self.erased_other.get(chip, ()) or block >= 2048 or chip > 3:
                return default
            if key in self.other:
                index, tags = self.other[key]
                self.other_body.seek(index*0x4000)
                return self.entry(tags, 0, self.other_body.read(0x4000)) or default
            if page < 2:
                heads, tags = self.other_heads[chip]
                index = block*2 + page
                return self.entry(tags, index, heads[index*0x800:(index+1)*0x800]) or default
            if block >= 10 and unpack_from('<I', self.other_heads[chip][1], block*32)[0] == 0xff:
                return default        # blank block on a die that only holds its tables
            self.unmodeled.append(key)
            return default
        if block in self.erased or block >= 2048:
            return default
        if block in TABLE:
            logical = TABLE.index(block)
            position = (logical % 7 * 512 + page) * 0x4000
            body = self.image[position:position+0x4000]
            if logical >= 7 and position == len(self.image):
                body = self.image[:0x2000]
            if not body:
                return default
            return body.ljust(0x4000, b'\xff'), pack('<BBHHH', 0xff, 0x40, logical, page, 0)
        if block in self.blocks:
            index, tags = self.full[block, page]
            self.body.seek(index*0x4000)
            return self.entry(tags, 0, self.body.read(0x4000)) or default
        if page < 2:
            index = block*2 + page
            return self.entry(self.head_tags, index, self.heads[index*0x800:(index+1)*0x800]) or default
        self.unmodeled.append(key)
        return default


def replay(core, code):
    """Stock table creation against the captured NAND must rebuild the captured RAM state."""
    nand = CapturedNand()
    machine = Machine(core, code, nand)
    pc, result = machine.run(limit=400_000_000)
    require(pc == 0x7f000000 and result[1:5] == (2, 0, 0, 0),
            f'Replay failed {result} erases {machine.erase_requests} programs {machine.program_requests} unmodeled {sorted(set(nand.unmodeled))[:30]} {machine.log[-3:]}')
    cpu = machine.cpu
    captured = (nand.folder/'windows.bin').read_bytes()
    now = bytes(cpu.mem_read(0x200000, 0x8000)) + bytes(cpu.mem_read(0x300000, 0x8000))
    different = [i for i in range(len(now)) if now[i] != captured[i]]
    return machine, nand, different
