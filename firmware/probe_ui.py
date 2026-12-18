# /// script
# requires-python = ">=3.10"
# dependencies = ["unicorn==2.1.4"]
# ///
"""Run selected stock Thumb routines offline. No USB, device registers or flash."""
from hashlib import sha256
from struct import pack, unpack_from

from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_MCLASS, UC_MODE_THUMB
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP, UC_ARM_REG_PC

from verify_backup import BASE, require

# All offsets and service boundaries below are specific to this captured build.
STOCK = '6e25b56fb83da1f23954b9126ed689010485488994e7dd001d179f0d14241756'
BUFFER = 0x203000


def capture():
    image = (BASE / 'stock.lfi').read_bytes()
    require(sha256(image).hexdigest() == STOCK, 'Unrecognized stock image')
    return image


def files(image):
    result = {}
    for i in range(512, 8192, 32):
        if not image[i]:
            break
        name = image[i:i+8].rstrip() + b'.' + image[i+8:i+11].rstrip()
        sector, size = unpack_from('<II', image, i+16)
        result[name.decode().lower()] = image[sector*512:sector*512+size]
    return result


def machine(*, mclass=False):
    cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | (UC_MODE_MCLASS if mclass else 0))
    cpu.mem_map(0x110000, 0x10000)
    cpu.mem_map(0x202000, 0x2000)
    cpu.reg_write(UC_ARM_REG_SP, 0x204000)
    cpu.reg_write(UC_ARM_REG_R0, BUFFER)
    return cpu


def lookup(manager, index):
    # The bank computes the source pointer for a 12-byte name. Stop before
    # SVC 0x10 and inspect its arguments instead of simulating the kernel.
    cpu = machine()
    bank = 0x1e0b7500
    cpu.mem_map(bank & ~4095, 4096)
    cpu.mem_write(bank, manager[0x4800:0x4a00])
    if index == 19:
        # Start at the actual caller that selects the home application.
        cpu.mem_write(0x113600, manager[0x2800:0x29e8])
        cpu.reg_write(UC_ARM_REG_SP, BUFFER)
        entry = 0x1136e7
    else:
        cpu.reg_write(UC_ARM_REG_R1, index)
        entry = bank | 1
    cpu.emu_start(entry, 0x113736, count=32)
    require(cpu.reg_read(UC_ARM_REG_PC) == 0x113736 and cpu.reg_read(UC_ARM_REG_R0) == BUFFER,
            'Manager did not reach copy service')
    source = cpu.reg_read(UC_ARM_REG_R1)
    require(source == bank+42+12*index and cpu.reg_read(UC_ARM_REG_R2) == 12,
            'Unexpected app lookup')
    return bytes(cpu.mem_read(source, 12)).rstrip(b'\0').decode()


def window(driver, rect):
    cpu = machine()
    for offset in (8, 20):
        start, length, base = unpack_from('<III', driver, offset)
        cpu.mem_write(base, driver[start:start+length])
    cpu.mem_write(BUFFER, pack('<4H', *rect))
    trace = []

    def intercept(cpu, address, size, data):
        arg = cpu.reg_read(UC_ARM_REG_R0)
        if address == 0x119700:
            trace.append(arg)
        elif address == 0x119726:
            require(cpu.reg_read(UC_ARM_REG_R1) == 4, 'Unexpected LCD payload')
            trace.append(bytes(cpu.mem_read(arg, 4)))

    # Replace bus setup and command/data I/O with BX LR in emulator memory only.
    for address in (0x119b70, 0x119700, 0x119726):
        cpu.mem_write(address, b'\x70\x47')
    cpu.hook_add(UC_HOOK_CODE, intercept)
    cpu.emu_start(0x119bd9, 0x119cd0, count=150)
    require(cpu.reg_read(UC_ARM_REG_PC) == 0x119cd0, 'LCD routine did not finish')
    x, y, w, h = rect
    require(trace == [0x2a, pack('>HH', x, x+w-1), 0x2b, pack('>HH', y, y+h-1), 0x2c],
            f'Unexpected LCD window {trace}')
    print('Window', rect, ' '.join(v.hex() if isinstance(v, bytes) else f'{v:02x}' for v in trace))


def main():
    stock = files(capture())
    config = stock['config.bin']
    for offset, key in [(16, 'CFG_KEY_ARRAY'), (24, 'MAINMENU_AP_ID_ARRAY')]:
        pos, size = unpack_from('<II', config, offset)
        count = unpack_from('<H', config, pos+2)[0]
        require(size == 4+2*count, 'Unexpected config entry')
        values = unpack_from(f'<{count}H', config, pos+4)
        text = stock['config.txt'].split(key.encode()+b' = 0[')[1].split(b']')[0]
        require(values == tuple(map(int, text.split(b','))), 'Config mismatch')
        print(key, values)
    require(lookup(stock['manager.ap'], 19) == 'mainmenu.ap', 'Unexpected home application')
    print('Home lookup -> mainmenu.ap')
    for index in (*values, *range(13, 18)):
        name = lookup(stock['manager.ap'], index)
        print(index, name, 'present' if name in stock else 'absent')
    for name in ('mainmenu.sty', 'music.sty', 'logo.sty'):
        style = stock[name]
        count, = unpack_from('<I', style, 4)
        table, = unpack_from('<I', style, 16)
        frames = 0
        for i in range(count):
            start, size, kind, width, height = unpack_from('<IIHHH', style, table+i*16)
            if (kind, width, height) == (2, 240, 320):
                require(size == width*height*2 and start+size <= len(style), 'Invalid frame')
                frames += 1
        require(frames, 'Missing display evidence')
        print(name, frames, 'full 240 x 320 frames at 2 bytes/pixel')
    for rect in [(0, 0, 240, 320), (0, 0, 120, 120), (120, 120, 120, 120),
                 (0, 40, 240, 240), (239, 319, 1, 1)]:
        window(stock['drv_lcd.drv'], rect)


if __name__ == '__main__':
    main()
