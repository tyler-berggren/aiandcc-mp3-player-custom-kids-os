# /// script
# requires-python = ">=3.10"
# dependencies = ["unicorn==2.1.4", "pyelftools==0.32", "pillow>=12.1"]
# ///
"""Exercise the captured KEY.DRV scan and packet formation offline, with simulated registers."""
from struct import pack, unpack_from

from unicorn import UC_HOOK_INTR
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP)

from loader import RETURN, run_to
from probe_ui import capture, files, machine, require


def scanner(stock):
    cpu = machine()
    image = stock['key.drv']
    for pos in (8, 20):
        start, length, base = unpack_from('<III', image, pos)
        cpu.mem_write(base, image[start:start+length])
    config = stock['config.bin']
    offset, size = unpack_from('<II', config, 16)
    keys = unpack_from('<11H', config, offset+4)
    require(size == 26 and keys == (129, 4, 5, 130, 6, 131, 128, 10, 3, 7, 9),
            'Unexpected key config')
    cpu.mem_map(0xc0001000, 4096)
    cpu.mem_map(0xc0010000, 4096)
    cpu.mem_map(0xc01c0000, 4096)
    packets = []
    registered = []

    def service(uc, interrupt, context):
        pc = uc.reg_read(UC_ARM_REG_PC)
        a, b, c, op = (uc.reg_read(reg) for reg in
                       (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
        require(interrupt == 2 and uc.mem_read(pc-2, 2) == b'\x0f\xdf', 'Unexpected service')
        if op == 29:
            require((a, b, c) == (20, 0, 0), 'Unexpected initialization request')
        elif op == 33:
            require((a, b, c) == (0x112bab, 2, 0), 'Unexpected callback registration')
            registered.append(a)
        elif op == 79:
            require((a, b, c) == (0, 0, 0), 'Unexpected auxiliary check')
        elif op == 24:
            require(a == 4 and c == 0 and uc.reg_read(UC_ARM_REG_SP) <= b <= 0x203ffc,
                    'Unexpected driver send')
            packets.append(unpack_from('<I', uc.mem_read(b, 4))[0])
        elif op == 25:
            # KEY.DRV requests a receive before releasing a very long hold.
            # Emulate an empty queue. The caller ignores this return code.
            require(a == 4 and b == uc.reg_read(UC_ARM_REG_SP) and c == 0, 'Unexpected receive')
        else:
            raise ValueError(f'Unknown service {op}')
        uc.reg_write(UC_ARM_REG_R0, 0xffffffff if op == 25 else 0)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    cpu.hook_add(UC_HOOK_INTR, service)

    # Run the driver's registration block at a synthetic PC. Its references
    # are local or absolute. Stop before the configuration helper.
    cpu.mem_write(0x114000, image[0x2800:0x28c0])
    run_to(cpu, 0x114000, 0x11406a)
    require(registered == [0x112bab], 'Missing scan callback')
    cpu.reg_write(UC_ARM_REG_SP, 0x204000)
    cpu.mem_write(0x203158, bytes(keys))

    def scan(first=1023, second=815, power=False, switch=False):
        packets.clear()
        cpu.mem_write(0xc0010064, pack('<I', first))
        cpu.mem_write(0xc0010050, pack('<I', second))
        cpu.mem_write(0xc001002c, pack('<I', int(power)<<1))
        cpu.mem_write(0xc01c0234, pack('<I', int(switch)<<24))
        cpu.reg_write(UC_ARM_REG_LR, RETURN+1)
        run_to(cpu, registered[0], RETURN)
        require(cpu.reg_read(UC_ARM_REG_SP) == 0x204000, 'Key callback stack changed')
        return tuple(packets)

    return scan


HOLD = 0x100
SAMPLES = {
    4: (10,), 5: (150,), 130: (300,), 6: (400,), 131: (600,),
    128: (1023, 1), 10: (1023, 149), 3: (1023, 291),
    7: (1023, 400), 9: (1023, 600), 129: (1023, 815, True),
}


def adapter(stock):
    from boot_demo import native_code
    cpu = machine()
    image = stock['music.ap']
    start, length, base = unpack_from('<III', image, 8)
    cpu.mem_write(base, image[start:start+length])
    state, raw, decoded = 0x203000, 0x203004, 0x203010
    cpu.mem_write(0x113720, stock["manager.ap"][0x2920:0x2922])
    poll = 0x114000
    code = native_code('bindings.c', 'key_poll', '-DKEY_POLL')
    cpu.mem_write(poll, code)
    calls = []
    pending = None

    def service(uc, interrupt, context):
        pc = uc.reg_read(UC_ARM_REG_PC)
        a, b, c, op = (uc.reg_read(reg) for reg in
                       (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
        require(interrupt == 2 and uc.mem_read(pc-2, 2) == b'\x0f\xdf'
                and (a, c, op) == (4, 0, 25), 'Unexpected key receiver service')
        original = pc == 0x1102da
        require((b == uc.reg_read(UC_ARM_REG_SP) if original else b == raw),
                'Unexpected key receive destination')
        calls.append(original)
        if pending is not None:
            uc.mem_write(b, pack('<I', pending))
        uc.reg_write(UC_ARM_REG_R0, 0 if pending is not None else 0xffffffff)
        require(original or pc == 0x113722, 'Unexpected queue veneer')
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    cpu.hook_add(UC_HOOK_INTR, service)

    def action(packet):
        nonlocal pending
        pending = packet
        calls.clear()
        cpu.reg_write(UC_ARM_REG_R0, decoded)
        cpu.reg_write(UC_ARM_REG_LR, RETURN+1)
        cpu.mem_write(decoded, bytes(8))
        if packet is None:
            run_to(cpu, 0x110464, RETURN)
            require(cpu.reg_read(UC_ARM_REG_R0) == 0, 'Stock receiver accepted an empty queue')
        else:
            # Stop before the stock UI handler. Compare its decoded fields.
            run_to(cpu, 0x110464, 0x1104aa)
            data = cpu.mem_read(decoded, 8)
            require(data[0] == (packet & 255), 'Wrong message type')
            if not data[0]:
                require(data[2] == (packet >> 8 & 255) and
                        unpack_from('<H', data, 4)[0] == packet >> 16, 'Stock unpack mismatch')
            cpu.reg_write(UC_ARM_REG_SP, 0x204000)
        cpu.reg_write(UC_ARM_REG_R0, state)
        cpu.reg_write(UC_ARM_REG_R1, raw)
        cpu.reg_write(UC_ARM_REG_LR, RETURN+1)
        run_to(cpu, poll, RETURN)
        require(calls == [True, False] and cpu.reg_read(UC_ARM_REG_SP) == 0x204000,
                'Missing receive or unbalanced stack')
        if packet is not None:
            require(cpu.mem_read(raw, 4) == pack('<I', packet), 'Lost raw event')
        return cpu.reg_read(UC_ARM_REG_R0)

    print(f'Thumb queue reader and key adapter: {len(code)} bytes')
    return action


def check(stock):
    action = adapter(stock)
    require(action(0x20000300) == 0 and action(None) == 0xffffffff and action(0x04000300) == 3,
            'Empty queue interrupted an in-progress tap')

    def trace(samples):
        scan = scanner(stock)
        return [(i, packet) for i, args in enumerate(samples, 1) for packet in scan(*args)]

    def actions(events):
        return [key for _, packet in events if (key := action(packet))]

    for key, sample in SAMPLES.items():
        for length in (3, 4, 35, 36, 52, 108):
            events = trace([sample]*length+[()]*6)
            expected = []
            if length >= 4:
                expected.append((4, 0x20))
                if length >= 36:
                    expected.append((36, 0x10))
                    expected.extend((i, 8) for i in range(44, length+1, 8))
                expected.append((length+2, 4))
            require(events == [(i, (phase << 24) | (key << 8)) for i, phase in expected],
                    f'Unexpected key {key} events after {length} scans: {events}')
            accepted = length >= 4 and key not in (7, 9)
            require(actions(events) == ([key | (HOLD if length >= 36 else 0)] if accepted else []),
                    f'Wrong action for key {key} after {length} scans')

    # Right, Down, Play, Back, hold Back and hold M. No extra taps on release.
    sequence = [(6, 5), (131, 5), (5, 5), (128, 5), (128, 108), (3, 108)]
    stream = [args for key, n in sequence for args in [SAMPLES[key]]*n+[()]*6]
    require(actions(trace(stream)) == [6, 131, 5, 128, HOLD | 128, HOLD | 3],
            'Navigation changed or long press also triggered tap')
    require(actions(trace([SAMPLES[4]]*5+[SAMPLES[5]]*8+[()]*6)) == [4, 5],
            'Rollover lost a key')
    require(actions(trace([(150, 1, True)]*5+[()]*6)) == [129], 'Power priority changed')
    require(actions(trace([(150, 1)]*5+[()]*6)) == [5], 'ADC priority changed')
    switch = trace([(1023, 815, False, True)]*8+[()]*6)
    require(switch == [(4, 0x20000c00), (9, 0x20000d00)] and not actions(switch),
            'Unexpected GPIO transition')
    # Interrupted streams must not synthesize a tap or hold.
    for packet in (0x10000300, 0x04000300, 0x20000300, 0x04008000, 0x04000300,
                   0x20000300, 0x08000300, 0x04000300, 0x20000301, 0x04000300):
        require(action(packet) == 0, 'Phantom key event')
    print('Verified 11 KEY.DRV inputs, navigation, hold suppression, rollover and GPIO transitions')


if __name__ == '__main__':
    check(files(capture()))
