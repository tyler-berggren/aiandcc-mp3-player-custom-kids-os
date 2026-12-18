"""Offline ATJ2157 loader traces for the pinned M6 capture. No device interface."""
from struct import pack, unpack

from unicorn import (UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_ARCH_ARM, UC_MODE_THUMB,
                     UC_PROT_READ, UC_PROT_EXEC, UC_PROT_WRITE, Uc)
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                               UC_ARM_REG_R8)

from probe_ui import BUFFER, machine, require

LOAD = 0x0f800400
OPEN = 0x17840000
READ = 0x115000
RETURN = 0x115010


def run_to(cpu, start, stop, *, count=500000):
    cpu.emu_start(start | 1, stop, count=count)
    require(cpu.reg_read(UC_ARM_REG_PC) == stop, f'Did not reach {stop:#x}')


def load(stock, image, name, *, slot=0, argument=0, mclass=False):
    """Stop at the stock loader's BLX or its error return. Only model file reads."""
    cpu = machine(mclass=mclass)
    cpu.mem_map(0x108000, 0x8000)
    cpu.mem_map(0x200000, 0x2000)
    cpu.mem_map(LOAD & ~4095, 4096)
    cpu.mem_map(OPEN, 4096)
    driver = stock['kernel.drv']
    cpu.mem_write(0x11a980, stock['ker_text.bin'])
    cpu.mem_write(0x201e00, stock['ker_data.bin'])
    cpu.mem_write(0x114000, stock['ker_init.bin'])
    cpu.mem_write(0x113600, stock['manager.ap'][0x2800:0x29e8])
    # Run the table setup and SVC dispatch with a synthetic exception frame.
    run_to(cpu, 0x1143f8, 0x114408)
    cpu.mem_write(BUFFER+24, pack('<I', 0x113722))
    cpu.reg_write(UC_ARM_REG_R0, BUFFER)
    cpu.reg_write(UC_ARM_REG_R3, 0)
    run_to(cpu, 0x11ac8e, 0x11acc4)
    target, = unpack('<I', cpu.mem_read(BUFFER+24, 4))
    require(target == LOAD+1, 'Unexpected SVC 15/0 target')

    # Reconstruct two bank windows. No emulation of hardware bank faults.
    cpu.mem_write(LOAD, driver[0xa200:0xa600])
    cpu.mem_write(OPEN, driver[0x6e00:0x7200])
    cpu.mem_write(0x201ff4, pack('<I', READ+1))
    cpu.mem_write(READ, b'\x70\x47')
    for addr in (() if mclass else (0x11c714, 0x11c71c)):  # skip interrupt mask operations
        cpu.mem_write(addr, b'\x70\x47')
    reads = []

    def read(uc, address, size, data):
        pos, dst, count = unpack('<III', uc.mem_read(uc.reg_read(UC_ARM_REG_R0), 12))
        require(0 < count <= 65536 and pos+count <= len(image), 'Unexpected read')
        block = image[pos:pos+count]
        uc.mem_write(dst, block)
        reads.append((pos, count))
        uc.reg_write(UC_ARM_REG_R0, 0)

    cpu.hook_add(UC_HOOK_CODE, read, begin=READ, end=READ)
    pause = cpu.hook_add(UC_HOOK_CODE, lambda uc, *_: uc.emu_stop(), begin=LOAD+0x106, end=LOAD+0x106)
    cpu.mem_write(BUFFER, name.encode()+b'\0')
    for reg, value in [(UC_ARM_REG_R0, BUFFER), (UC_ARM_REG_R1, slot), (UC_ARM_REG_R2, argument),
                       (UC_ARM_REG_LR, RETURN+1)]:
        cpu.reg_write(reg, value)
    cpu.emu_start(target, RETURN, count=500000)
    cpu.hook_del(pause)
    pc = cpu.reg_read(UC_ARM_REG_PC)
    if pc == RETURN:
        require(cpu.reg_read(UC_ARM_REG_R0) == 0xffffffff, 'Unexpected loader result')
        return cpu, None, reads
    require(pc == LOAD+0x106, 'Loader stopped before application entry')
    return cpu, cpu.reg_read(UC_ARM_REG_R8), reads


ROUTES = {'home': (19, 0), 'music': (0, 17), 'user2': (13, 17), 'ebook': (4, 17)}


def startup_request(stock, saved_id, mode=0, playlist=False, *, route=None, supervisor=None):
    """Trace CONFIG's regular event branch and MANAGER's 0x201 handler."""
    cpu = machine()
    cpu.mem_map(0x200000, 0x2000)
    # Local branches are PC-relative. Supply synthetic state, with the
    # alternate alarm flags clear. The preceding hardware checks are omitted.
    cpu.mem_write(0x114000, stock['config.ap'][0x4000:0x4500])
    cpu.mem_write(0x2001e6, bytes([saved_id, mode]))
    cpu.mem_write(0x20000c, bytes([int(playlist)]))
    cpu.reg_write(UC_ARM_REG_R0, 0)
    run_to(cpu, 0x114180, 0x1142c6)
    require(cpu.reg_read(UC_ARM_REG_R0) == 18, 'Wrong event recipient')
    event = bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R1), 8))
    require(event[:4] == pack('<I', 0x201), 'Wrong launch event')
    return route_event(stock, cpu, event, route, supervisor)


def route_event(stock, cpu, event, route, supervisor):
    """Pass either saved-app or early USB requests through the same foreground decision."""
    if supervisor is not None:
        code, allowed = supervisor
        require(route in ('ebook', 'user2') and len(code) <= 4096, 'Bad supervisor route')
        # Evaluate the native decision outside all captured address ranges.
        location = 0x04010000
        cpu.mem_map(location, 4096)
        cpu.mem_write(location, code)
        saved = cpu.context_save()
        cpu.reg_write(UC_ARM_REG_R0, unpack('<I', event[4:])[0])
        cpu.reg_write(UC_ARM_REG_R1, ROUTES[route][0])
        cpu.reg_write(UC_ARM_REG_R2, allowed)
        cpu.reg_write(UC_ARM_REG_LR, RETURN+1)
        run_to(cpu, location, RETURN)
        event = event[:4] + pack('<I', cpu.reg_read(UC_ARM_REG_R0))
        cpu.context_restore(saved)
    elif route and event[4] in (0, 5, 8, 19):
        # Redirect known resume targets only. CONFIG can request catalog
        # maintenance instead. Pass that and unknown requests through intact.
        target = ROUTES[route]
        # Preserve both stock Music launch variants. Home is an explicit bypass.
        if route != 'home' and event[4] == 0:
            if event[5] not in (16, 17):
                return dispatch(stock, cpu, event, 0)
            target = (target[0], event[5])
        event = event[:4] + bytes(target) + event[6:]
    return dispatch(stock, cpu, event, 0)


def playlist_request(stock, argument, *, route=None, cleanup=True, watchdog=0x1d):
    """Trace an isolated PLAYLIST foreground request, without running the scan."""
    cpu = machine()
    app = stock['playlist.ap']
    cpu.mem_map(0xc0030000, 4096)
    wd = 0xc003001c
    cpu.mem_write(wd, pack('<I', watchdog))
    cpu.mem_write(0x114000, app[0x3800:0x3c00])
    cpu.reg_write(UC_ARM_REG_R0, argument)
    run_to(cpu, 0x114000, 0x11401a)
    require(cpu.mem_read(wd, 4) == pack('<I', watchdog & ~0x10), 'Expected watchdog pause')
    # Assume the scan reached its normal exit. Skip filesystem and OS calls.
    run_to(cpu, 0x1142a6, 0x1142a8)
    require(cpu.reg_read(UC_ARM_REG_R0) == argument & 31, 'Wrong scan return selector')
    # Model the bank switch to the request helper, preserving R0.
    cpu.mem_write(0x115000, app[0x7c00:0x7e00])
    run_to(cpu, 0x115000, 0x11502c)
    # Skip two service calls. The branch uses the original selector in R4.
    run_to(cpu, 0x11503e, 0x11509a)
    event = bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R1), 8))
    require(cpu.reg_read(UC_ARM_REG_R0) == 18 and event[:4] == pack('<I', 0x201),
            'Unexpected PLAYLIST recipient or event')
    # A queued Home request alone does not establish safe trial conditions.
    if cleanup:
        run_to(cpu, 0x1142e4, 0x1142f4)
        require(cpu.mem_read(wd, 4) == pack('<I', (watchdog & ~0xe) | 0x1d),
                'Unexpected PLAYLIST watchdog cleanup')
    reset_enabled = (cpu.mem_read(wd, 1)[0] & 0x30) == 0x10
    # Only model a Home return for a scan that deferred a startup trial.
    # The trial guard rejects nonzero arguments. Preserve other app events.
    if route and cleanup and reset_enabled and event[4:6] == bytes([19, 13]):
        target = ROUTES[route]
        event = event[:4] + bytes(target) + event[6:]
    return dispatch(stock, cpu, event, 0)


def dispatch(stock, cpu, event, slot):
    """Pass a launch event to the manager, modeling service checks and copy."""
    manager = stock['manager.ap']
    cpu.mem_write(0x113600, manager[0x2800:0x29e8])
    for base, offset in [(0x1e0b7500, 0x4800), (0x1e0d7500, 0x4c00)]:
        cpu.mem_map(base & ~4095, 4096)
        cpu.mem_write(base, manager[offset:offset+512])
    cpu.mem_write(0x202f99, b'\xff')
    cpu.mem_write(BUFFER, event)
    cpu.reg_write(UC_ARM_REG_R0, BUFFER)
    run_to(cpu, 0x1e0d7500, 0x113736)
    if slot == 0:
        require(cpu.reg_read(UC_ARM_REG_R3) == 15, 'Wrong availability check')
        cpu.reg_write(UC_ARM_REG_R0, 0)
        run_to(cpu, cpu.reg_read(UC_ARM_REG_LR), 0x113736)
    require(cpu.reg_read(UC_ARM_REG_R3) == 0 and cpu.reg_read(UC_ARM_REG_R2) == 12,
            'Wrong name copy')
    cpu.mem_write(cpu.reg_read(UC_ARM_REG_R0), bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R1), 12)))
    run_to(cpu, cpu.reg_read(UC_ARM_REG_LR), 0x113720)
    require(cpu.reg_read(UC_ARM_REG_R3) == 3, 'Expected service 3')
    cpu.reg_write(UC_ARM_REG_R0, 0)
    run_to(cpu, cpu.reg_read(UC_ARM_REG_LR), 0x113720)
    require(cpu.reg_read(UC_ARM_REG_R3) == 0, 'Expected launch request')
    require(cpu.reg_read(UC_ARM_REG_R1) == slot, 'Unexpected app slot')
    name = bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R0), 12)).rstrip(b'\0').decode()
    return name, cpu.reg_read(UC_ARM_REG_R2)


class MessageQueue:
    """Isolated kernel queues and one reply semaphore. Scheduling is serialized."""
    token = 0x203400
    handle = 0x203500

    def __init__(self, stock):
        self.cpu = machine(mclass=True)
        self.cpu.mem_write(0x11a980, stock['ker_text.bin'])
        self.cpu.mem_write(0x202004, stock['ker_data.bin'][0x204:0x209])
        self.cpu.mem_write(0x202088, pack('<I', self.token))  # synthetic free list
        self.cpu.mem_write(0x202094, bytes([1]))  # OS running
        self.handlers = unpack('<23I', stock['ker_data.bin'][:92])
        require(self.cpu.mem_read(0x202004, 5) == bytes([5, 5, 5, 4, 8]), 'Unexpected queue capacities')

    def semaphore(self, operation):
        cpu = self.cpu
        require(operation in (18, 19, 20, 22), 'Invalid semaphore operation')
        cpu.reg_write(UC_ARM_REG_R0, self.handle if operation in (18, 19) else self.token)
        cpu.reg_write(UC_ARM_REG_R1, 100 if operation == 20 else 0)
        cpu.reg_write(UC_ARM_REG_R2, 0)
        cpu.reg_write(UC_ARM_REG_LR, RETURN+1)
        run_to(cpu, self.handlers[operation], RETURN, count=500)
        require(cpu.reg_read(UC_ARM_REG_R0) == 0 and
                cpu.mem_read(self.handle, 4) == pack('<I', 0 if operation == 19 else self.token) and
                cpu.mem_read(0x202088, 4) == pack('<I', self.token if operation == 19 else 0) and
                cpu.mem_read(self.token, 4) == pack('<BBH', 0 if operation == 19 else 3, 0,
                                                    int(operation == 22)),
                f'Unexpected stock semaphore state after {operation}')

    def transfer(self, queue, packet=None):
        require(queue in (0, 2, 4), 'Unexpected destination')
        cpu = self.cpu
        width = 4 if queue == 4 else 16
        if packet is not None:
            require(len(packet) == width, 'Wrong packet length')
        cpu.mem_write(BUFFER, packet if packet is not None else b'\xa5'*16)
        cpu.reg_write(UC_ARM_REG_R0, queue)
        cpu.reg_write(UC_ARM_REG_R1, BUFFER)
        cpu.reg_write(UC_ARM_REG_R2, 0)
        cpu.reg_write(UC_ARM_REG_LR, RETURN+1)
        run_to(cpu, 0x11cbcc if packet is not None else 0x11cd2a, RETURN, count=500)
        result = cpu.reg_read(UC_ARM_REG_R0)
        if packet is None:
            if queue == 4 and result == 0xffffffdd:
                return None
            require(result == 0 and cpu.mem_read(BUFFER+width, 16-width) == b'\xa5'*(16-width),
                    'Stock receive failed or exceeded packet size')
            return bytes(cpu.mem_read(BUFFER, width))
        return result


def check_queue(stock):
    transport = MessageQueue(stock)
    for cycle in range(2):
        for operation in (18, 22, 20, 19):
            transport.semaphore(operation)
        require(transport.transfer(4) is None, 'Unexpected queued input')
        keys = [pack('<I', i+8*cycle+1) for i in range(8)]
        for packet in keys:
            require(transport.transfer(4, packet) == 0, 'Key enqueue failed')
        require(transport.transfer(4, keys[0]) == 0xffffff7c, 'Key queue overflow')
        require([transport.transfer(4) for _ in keys] == keys, 'Key ordering changed')
        for q in (0, 2):
            for index in range(5):
                require(transport.transfer(q, pack('<4I', q, cycle, index, 1)) == 0, 'Queue lost space')
            require(transport.transfer(q, bytes(16)) == 0xffffff7c, 'Full queue accepted enqueue')
        for q in (2, 0):
            for index in range(5):
                require(transport.transfer(q) == pack('<4I', q, cycle, index, 1), 'Queue lost message')
    print('Captured key, Manager and engine queues checked full, wraparound, FIFO and reply semaphore reuse')


def check_fat_mask(stock):
    """Exercise both captured BASEPRI wrappers, including nested restoration."""
    from unicorn.arm_const import UC_ARM_REG_BASEPRI
    cpu = machine(mclass=True)
    cpu.mem_write(0x11a980, stock['ker_text.bin'])
    for handler, arg, mask, depth in [(0x11defe, 0, 32, 1), (0x11defe, 0, 32, 2),
                                      (0x11df1e, 32, 32, 1), (0x11df1e, 0, 0, 0)]:
        previous = cpu.reg_read(UC_ARM_REG_BASEPRI)
        cpu.reg_write(UC_ARM_REG_R0, arg)
        cpu.reg_write(UC_ARM_REG_LR, RETURN+1)
        run_to(cpu, handler, RETURN)
        require(cpu.reg_read(UC_ARM_REG_BASEPRI) == mask
                and cpu.mem_read(0x20201c, 4) == pack('<I', depth)
                and (handler != 0x11defe or cpu.reg_read(UC_ARM_REG_R0) == previous),
                'Unexpected interrupt priority or nesting depth')


def check_reply_wait(stock):
    """Captured SVC 16/20. Model the scheduling interval and interrupt masks only."""
    from unicorn.arm_const import UC_ARM_REG_SP
    for posted in (False, True):
        cpu = machine()
        cpu.mem_write(0x11a980, stock['ker_text.bin'])
        task, token = 0x203400, 0x203500
        cpu.mem_write(0x202094, bytes([1]))  # OS running
        cpu.mem_write(0x20209c, pack('<I', task))
        cpu.mem_write(token, bytes([3]))  # empty semaphore
        for addr in (0x11c714, 0x11c71c):
            cpu.mem_write(addr, b'\x70\x47')
        sp = cpu.reg_read(UC_ARM_REG_SP)
        cpu.reg_write(UC_ARM_REG_R0, token)
        cpu.reg_write(UC_ARM_REG_R1, 100)
        cpu.reg_write(UC_ARM_REG_LR, RETURN+1)
        run_to(cpu, 0x11e432, 0x11b804)
        require(cpu.mem_read(task+20, 3) == pack('<HB', 100, 1)
                and cpu.mem_read(task+16, 4) == pack('<I', token), 'Wrong wait state')
        # On resumption a post clears the pending bit. Timeout leaves it set.
        cpu.mem_write(task+20, pack('<HB', 0, int(not posted)))
        run_to(cpu, cpu.reg_read(UC_ARM_REG_LR), RETURN)
        require(cpu.reg_read(UC_ARM_REG_R0) == (0 if posted else 0xffffffff)
                and cpu.reg_read(UC_ARM_REG_SP) == sp, 'Wrong wait outcome')
    print('Stock reply wait stored 100 ticks and distinguished simulated timeout and post')


def check_busy_manager(stock, packet):
    """The live background slot can become occupied after the foreground checks."""
    cpu = machine()
    cpu.mem_map(0x200000, 4096)
    cpu.mem_map(0x1e0d7000, 4096)
    cpu.mem_write(0x1e0d7500, stock['manager.ap'][0x4c00:0x4e00])
    cpu.mem_write(0x202fa4, bytes([1]))
    cpu.mem_write(BUFFER, packet)
    cpu.reg_write(UC_ARM_REG_R0, BUFFER)
    cpu.reg_write(UC_ARM_REG_LR, RETURN+1)
    run_to(cpu, 0x1e0d7500, RETURN, count=20)
    reply = unpack('<4I', packet)[3]
    require(cpu.mem_read(reply, 1) == bytes(1), 'Busy Manager replied unexpectedly')


def manager_reply(stock, packet, result):
    """Execute the captured Manager's post-load path through semaphore post."""
    event, payload, token, reply = unpack('<4I', packet)
    require(event == 0x202 and token and 0x200000 <= reply < 0x201000, 'Bad Manager mailbox')
    cpu = machine()
    cpu.mem_map(0x200000, 4096)
    cpu.mem_write(reply, b'\xff')
    require(dispatch(stock, cpu, packet, 1) == ('mengine.ap', payload >> 8),
            'Unexpected Manager app load')
    cpu.mem_map(0x1e097000, 4096)
    cpu.mem_write(0x1e097500, stock['manager.ap'][0x4400:0x44aa])
    cpu.reg_write(UC_ARM_REG_R0, result & 0xffffffff)
    run_to(cpu, cpu.reg_read(UC_ARM_REG_LR), 0x113736)
    require([cpu.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)]
            == [token, 0, 0, 22], 'Manager did not post the original token')
    answer = bytes(cpu.mem_read(reply, 1))
    require(answer == bytes([2 if result & 128 else 1]), 'Incorrect Manager reply')
    return answer


def engine_request(stock, image, flags, *, selector, control):
    """Trace MUSIC's background request through MENGINE's initial task setup."""
    cpu = machine()
    cpu.mem_map(0x200000, 0x2000)
    cpu.mem_write(0x114000, stock['music.ap'][0x4000:0x4400])
    cpu.reg_write(UC_ARM_REG_R0, flags)
    run_to(cpu, 0x1142d4, 0x114302)
    event = bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R1), 8))
    require(cpu.reg_read(UC_ARM_REG_R0) == 18 and event[:6] == pack('<IBB', 0x202, 23, flags),
            'Unexpected background event')
    start_engine(stock, image, event, selector=selector, control=control)


def start_engine(stock, image, event, *, selector, control):
    flags = event[5]
    name, arg = dispatch(stock, machine(), event, 1)
    require((name, arg) == ('mengine.ap', flags), 'Wrong background app')
    cpu, entry, _ = load(stock, image, name, slot=1, argument=arg)
    require(entry == 0x110801, 'Wrong engine entry')
    # Follow the loader call. Simulate a free task ID and a successful
    # scheduler setup, then inspect the task descriptor submitted to SVC.
    run_to(cpu, LOAD+0x106, 0x110c36)
    require(cpu.reg_read(UC_ARM_REG_R3) == 16, 'Unexpected scheduler request')
    cpu.reg_write(UC_ARM_REG_R0, 2)
    run_to(cpu, cpu.reg_read(UC_ARM_REG_LR), 0x110c20)
    require(cpu.reg_read(UC_ARM_REG_R3) == 51, 'Unexpected engine setup')
    cpu.reg_write(UC_ARM_REG_R0, 0)
    run_to(cpu, cpu.reg_read(UC_ARM_REG_LR), 0x110c36)
    require(cpu.reg_read(UC_ARM_REG_R3) == 13, 'Missing engine task')
    task, argument, stack = unpack('<III', cpu.mem_read(cpu.reg_read(UC_ARM_REG_R0), 12))
    require((task, argument, stack) == (0x110875, flags, 0x205dc0), 'Wrong task descriptor')
    cpu.mem_map(0x1a031000, 4096)
    cpu.mem_write(0x1a031600, stock[name][0x3800:0x4000])
    cpu.reg_write(UC_ARM_REG_R0, argument)
    run_to(cpu, task, 0x1a031634)
    high = cpu.mem_read(0x20080c, 1)[0]
    low, = unpack('<I', cpu.mem_read(0x200820, 4))
    require((high, low) == (0 if (flags & 192) == 192 else flags & 192, flags & 63), 'Engine argument mismatch')
    # Model a valid saved settings block, without attributing a filename or
    # track number to the task argument. Stop at the next named service.
    def args():
        return tuple(cpu.reg_read(r) for r in
                     (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))

    run_to(cpu, 0x1a031634, 0x110c20)
    require(args() == (0x200938, 0x1c0000, 220, 18), 'Unexpected settings request')
    cpu.mem_write(0x200938, pack('<H', 0x55aa)+bytes(218))
    cpu.reg_write(UC_ARM_REG_R0, 0)
    if not high:
        run_to(cpu, cpu.reg_read(UC_ARM_REG_LR), 0x110c36)
        require(args() == (0x200970, 0, 152, 1), 'Unexpected engine buffer clear')
        cpu.mem_write(0x200970, bytes(152))
        cpu.reg_write(UC_ARM_REG_R0, 0x200970)
    run_to(cpu, cpu.reg_read(UC_ARM_REG_LR), 0x1a0316fe)
    require(cpu.mem_read(0x200970, 1)[0] == (0 if high else low),
            'Unexpected engine selection byte')
    require(args()[:2] == (23, 2), 'Unexpected engine initialization')
    # Three calls into other banks are not modeled. Supply successful returns.
    for after, stop in [(0x1a031702, 0x1a031704), (0x1a031708, 0x1a03170c),
                        (0x1a031710, 0x110c20)]:
        cpu.reg_write(UC_ARM_REG_R0, 0)
        run_to(cpu, after, stop)
    module, mode, zero, service = args()
    require((mode, zero, service) == (1, 0, 2) and
            cpu.mem_read(module, 10) == b'mmm_mp.al\0', 'Unexpected engine module request')
    # Assume the bank lookup and the setup helper at file offset 0x3b20
    # succeeded. Exercise both values of the byte gating command 42.
    cpu.mem_write(0x202fb0, bytes([control]))
    cpu.reg_write(UC_ARM_REG_R0, 0)
    run_to(cpu, 0x1a031720, 0x110c32)
    require(args()[:3] == (0x200804, 0, 0), 'Unexpected module open')
    library = stock['mmm_mp.al']
    offset, size, base = unpack('<III', library[8:20])
    require((offset, size, base) == (4096, 0x710, 0x303600), 'Unexpected audio library layout')
    cpu.mem_map(0x303000, 4096)
    cpu.mem_write(base, library[offset:offset+size])
    # Model the SVC handoff and allocation. Use a private synthetic context.
    context = 0x202400
    cpu.reg_write(UC_ARM_REG_LR, RETURN+1)
    run_to(cpu, base, base+0x666)
    cpu.reg_write(UC_ARM_REG_R0, context)
    run_to(cpu, base+0x1e, base+0x63c)
    require(cpu.reg_read(UC_ARM_REG_R3) == 80, 'Unexpected initial module service')
    cpu.reg_write(UC_ARM_REG_R0, 0)
    cpu.reg_write(UC_ARM_REG_LR, RETURN+1)
    run_to(cpu, base+0x38, RETURN)
    require(cpu.mem_read(0x200804, 4) == pack('<I', context), 'Missing playback context')
    if control == 1:
        run_to(cpu, 0x1a03172c, 0x110c32)
        require(args()[:3] == (context, 42, 1), 'Missing conditional module command')
        cpu.reg_write(UC_ARM_REG_LR, RETURN+1)
        run_to(cpu, base, base+0x652)
        require(args()[3] == 25, 'Missing pre-command service')
        run_to(cpu, base+0x52, base+0x652)
        require(args()[3] == 26 and cpu.mem_read(context+0x1e0, 4) == pack('<I', 1),
                'Command 42 did not update context')
    else:
        run_to(cpu, 0x1a03172c, 0x1a031746)
    playback_commands(cpu, stock[name], library, base, context, selector)
    playback_status(cpu, base, context)
    print(f'{name} background task {task:#x}, flag fields {high:#x} and {low:#x}')


def check_usb_start(stock, *, trial=None, route=None, router=None):
    """Run stock CONFIG's queue drain and dispatch using synthetic queue and prompt results."""
    from unicorn.arm_const import UC_ARM_REG_SP
    # Run the stock power predicate independently of queue delivery.
    power = machine()
    power.mem_write(0x11a980, stock['ker_text.bin'])
    power.mem_map(0xc0010000, 4096)
    for wake, sample, expected_power in [(0, 0, 0), (0, 0x200, 0), (0, 0x201, 1),
                                          (0, 0xffffffff, 1), (1 << 30, 0, 1)]:
        power.mem_write(0xc0010028, pack('<I', wake))
        power.mem_write(0xc0010040, pack('<I', sample))
        power.reg_write(UC_ARM_REG_LR, RETURN+1)
        run_to(power, 0x11ab52, RETURN, count=16)
        require(power.reg_read(UC_ARM_REG_R0) == expected_power, 'Stock power check changed')

    for events, choice, online, expected in [
        ([], 0, 0, 'resume'), ([0xa0], 0, 0, 'charge'),
        ([0x90], 0x8017, 0, 'resume'), ([0x90], 0x8016, 0, 22),
        ([0xa0, 0x90], 0x8016, 0, 22), ([0x90, 0xa0], 0x8016, 1, 26),
        ([0x83, 0x90], 0x8016, 0, 22),
    ]:
        cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        cpu.mem_map(0x18021000, 4096)
        cpu.mem_write(0x18021000, stock['config.ap'][0x3800:0x4000])
        cpu.mem_map(0x200000, 8192)
        cpu.mem_map(0x202000, 4096)
        cpu.reg_write(UC_ARM_REG_SP, 0x201800)
        cpu.mem_write(0x2001b1, bytes([online]))
        sent, pending, delays = [], list(events), []
        for addr in (0x18d81a00, 0x18a41bb8):
            cpu.mem_map(addr & ~4095, 4096)
        ends = {0x180212b8: 'resume', 0x1802131e: 'charge', 0x1802133a: 'exit'}

        def external(uc, pc, size, data):
            if pc in ends:
                uc.emu_stop()
                return
            arg = uc.reg_read(UC_ARM_REG_R0)
            result = 0
            if pc == 0x180217a0:
                if pending:
                    uc.mem_write(arg, pack('<I', pending.pop(0)))
                    result = 1
            elif pc == 0x18021764:
                require(uc.reg_read(UC_ARM_REG_R3) == 49, 'Unexpected CONFIG service')
                delays.append(arg)
            elif pc == 0x18d81a00:
                require(choice and not pending, 'Unexpected USB prompt')
                result = choice
            elif pc == 0x18a41bb8:
                require(arg == 18, 'Unexpected USB request recipient')
                sent.append(bytes(uc.mem_read(uc.reg_read(UC_ARM_REG_R1), 8)))
            elif pc not in (0x18021782, 0x18021796, 0x1802176e):
                return
            uc.reg_write(UC_ARM_REG_R0, result)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        cpu.hook_add(UC_HOOK_CODE, external)
        cpu.emu_start(0x180211d3, 0, count=500)
        endpoint = ends.get(cpu.reg_read(UC_ARM_REG_PC))
        launch = isinstance(expected, int)
        require(not pending and delays == [50 for e in events if e in (0xa0, 0x83)]
                and endpoint == ('exit' if launch else expected)
                and [msg[:6] for msg in sent] == ([pack('<IBB', 0x201, expected, 1)] if launch else []),
                f'Unexpected CONFIG route for {events}: {endpoint}, {sent}, {delays}')
        if launch and trial is not None:
            # Preserve the complete packet, including CONFIG's two unspecified high bytes.
            for permission in (0, 1, 2):
                name, arg = route_event(stock, machine(), sent[0], route, (router, permission))
                require((name, arg) == ('udisk.ap' if expected == 22 else 'mtp.ap', 1),
                        'Experimental app intercepted USB startup')
                if expected == 22:
                    _, entry, _ = load(stock, trial, name, argument=arg)
                    require(entry == unpack('<I', stock[name][40:44])[0],
                            'USB startup lost the stock transfer entry')
    print('Stock CONFIG checked seven startup cases with modeled USB events and prompt')


def check_resource_lookup(stock, image):
    """Distinguish the firmware directory service from music catalog lookup."""
    # Reuse the initialized kernel and its image-read callback after a failed load.
    cpu, entry, reads = load(stock, image, 'user2.ap')
    require(entry is None, 'Unexpected user application')
    for operation, target in [(30, 0x11aecf), (45, 0x11deff), (46, 0x11df1f),
                              (49, 0x11c2b1), (25, 0x11cd2b), (24, 0x11cbcd),
                              (51, 0x11ba7f), (52, 0x11bab5), (13, OPEN+1)]:
        cpu.mem_write(BUFFER+24, pack('<I', 0x113722))
        cpu.reg_write(UC_ARM_REG_R0, BUFFER)
        cpu.reg_write(UC_ARM_REG_R3, operation)
        run_to(cpu, 0x11ac8e, 0x11acc4)
        require(cpu.mem_read(BUFFER+24, 4) == pack('<I', target),
                f'Unexpected SVC 15/{operation} target')
    for name, present in [(b'mmm_mp.al', True), (b'01 Hold On.mp3', False),
                          (pack('<III', 0xffff0101, 387, 352), False)]:
        reads.clear()
        cpu.mem_write(BUFFER, name+bytes(16))
        for reg, value in [(UC_ARM_REG_R0, BUFFER), (UC_ARM_REG_R1, 0),
                           (UC_ARM_REG_R2, 0), (UC_ARM_REG_R3, 13), (UC_ARM_REG_LR, RETURN+1)]:
            cpu.reg_write(reg, value)
        run_to(cpu, OPEN, RETURN)
        require(reads[:2] == [(512, 11), (544, 11)] and
                bool(cpu.reg_read(UC_ARM_REG_R0)) == present, 'Unexpected firmware lookup')
    print('Firmware directory service distinguished from MP3 catalog lookup')


def playback_commands(cpu, engine, library, base, context, selector):
    """Trace the descriptor at the module boundary. No file handle is opened."""
    from unicorn.arm_const import UC_ARM_REG_SP
    start, address, length = unpack('<III', engine[0x83c:0x848])
    require((start, address, length) == (0x5800, 0x1a0b1600, 0x6fc), 'Wrong command bank')
    cpu.mem_map(0x1a0b1000, 0x1000)
    cpu.mem_write(address, engine[start:start+length])
    # Mark the return from the banked helper that supplies the middle word.
    marker = 0x12345678
    cpu.reg_write(UC_ARM_REG_R0, marker)
    run_to(cpu, 0x1a0319b2, 0x1a0319b6)
    require(cpu.mem_read(0x200808, 4) == pack('<I', marker), 'Missing helper result')
    cpu.mem_write(0x202fd5, bytes(1))
    cpu.reg_write(UC_ARM_REG_SP, 0x204000)
    cpu.reg_write(UC_ARM_REG_LR, RETURN+1)
    cpu.reg_write(UC_ARM_REG_R0, selector)
    run_to(cpu, address+0x38, 0x110c32)
    descriptor = cpu.reg_read(UC_ARM_REG_R2)
    require(cpu.reg_read(UC_ARM_REG_R0) == context and cpu.reg_read(UC_ARM_REG_R1) == 17,
            'Unexpected initial playback command')
    require(unpack('<III', cpu.mem_read(descriptor, 12)) ==
            (1-selector, marker, 0 if selector else 0x200a24), 'Unexpected playback descriptor')
    # Follow command 17 to the banked routine, then model its result separately.
    saved = cpu.context_save()
    run_to(cpu, base, base+0x652)
    run_to(cpu, base+0x52, base+0x684)
    require(cpu.reg_read(UC_ARM_REG_R0) == context and cpu.reg_read(UC_ARM_REG_R1) == descriptor,
            'Descriptor was not forwarded')
    # Follow the overlay table, including the module's own descriptor copy.
    source, bank, size = unpack('<III', library[0x848:0x854])
    require((source, bank, size) == (0x3c00, 0x1a8d1e00, 0x7e4), 'Wrong descriptor bank')
    cpu.mem_map(bank & ~4095, 8192)
    cpu.mem_write(bank, library[source:source+size])
    run_to(cpu, base+0x684, base+0x652)
    for length in (60, 24, 24, 44):
        require(cpu.reg_read(UC_ARM_REG_R3) == 1 and cpu.reg_read(UC_ARM_REG_R2) == length
                and cpu.reg_read(UC_ARM_REG_R1) == 0, 'Unexpected context initialization')
        cpu.mem_write(cpu.reg_read(UC_ARM_REG_R0), bytes(length))
        run_to(cpu, cpu.reg_read(UC_ARM_REG_LR), base+0x652)
    regs = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
    require(tuple(cpu.reg_read(r) for r in regs) == (context+0x58, descriptor, 12, 0),
            'Missing descriptor copy')
    cpu.mem_write(context+0x58, bytes(cpu.mem_read(descriptor, 12)))
    if selector:
        run_to(cpu, cpu.reg_read(UC_ARM_REG_LR), base+0x642)
        require(tuple(cpu.reg_read(r) for r in regs) == (marker, 0, 0, 0)
                and cpu.mem_read(cpu.reg_read(UC_ARM_REG_SP), 4) == pack('<I', 5),
                'Unexpected helper-result path')
    else:
        run_to(cpu, cpu.reg_read(UC_ARM_REG_LR), base+0x63c)
        require(tuple(cpu.reg_read(r) for r in regs) == (0x200a24, 0, 0, 13),
                'Unexpected descriptor pointer path')
    for result in (0xffffffff, 0):
        cpu.context_restore(saved)
        cpu.reg_write(UC_ARM_REG_R0, result)
        run_to(cpu, address+0x84, RETURN if result else 0x110c32)
        if result:
            require(cpu.reg_read(UC_ARM_REG_R0) == result, 'Command failure lost')
        else:
            require(cpu.reg_read(UC_ARM_REG_R1) == 19 and cpu.reg_read(UC_ARM_REG_R2) == 0x200920,
                    'Missing follow-up command')


def playback_status(cpu, base, context):
    """Exercise the periodic MENGINE status request using a marked time value."""
    from unicorn.arm_const import UC_ARM_REG_R4, UC_ARM_REG_SP
    mode, elapsed = 0x202800, 0x202804
    cpu.mem_write(0x200840, pack('<II', mode, elapsed))
    cpu.mem_write(mode, pack('<I', 2))
    cpu.mem_write(context+0x134, pack('<III', 73500, 0x1234, 0x5678))
    cpu.mem_write(context+0x164, pack('<I', 7))
    cpu.reg_write(UC_ARM_REG_SP, 0x204000)
    run_to(cpu, 0x110a70, 0x110c32)
    dst = cpu.reg_read(UC_ARM_REG_R2)
    require(cpu.reg_read(UC_ARM_REG_R0) == context and cpu.reg_read(UC_ARM_REG_R1) == 28
            and dst == cpu.reg_read(UC_ARM_REG_SP), 'Missing module status query')
    # SVC 0x42 routes to the module in this model. Model the two surrounding
    # synchronization calls and SVC 0x10/0 byte copy explicitly.
    run_to(cpu, base, base+0x652)
    require(cpu.reg_read(UC_ARM_REG_R3) == 25, 'Missing status entry service')
    run_to(cpu, base+0x52, base+0x652)
    regs = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
    require(tuple(cpu.reg_read(r) for r in regs) == (dst, context+0x100, 24, 0),
            'Unexpected module status copy')
    cpu.mem_write(dst, bytes(cpu.mem_read(context+0x100, 24)))
    run_to(cpu, base+0xc6, base+0x652)
    require(cpu.reg_read(UC_ARM_REG_R3) == 26, 'Missing status exit service')
    run_to(cpu, base+0x212, 0x110a82)
    require(cpu.reg_read(UC_ARM_REG_SP) == dst, 'Unbalanced status call')
    run_to(cpu, 0x110a82, 0x110a9c)
    require(cpu.mem_read(elapsed, 4) == pack('<I', 73500), 'Status time lost')
    run_to(cpu, 0x11089c, 0x1108ac)
    require(cpu.reg_read(UC_ARM_REG_R4) == 73, 'Unexpected time conversion')


def recovery_trace(udisk):
    """Exercise isolated early-boot branches, with no real flash or USB."""
    from hashlib import sha256
    from pathlib import Path
    from unicorn.arm_const import UC_ARM_REG_R5, UC_ARM_REG_SP
    from verify_backup import BASE

    hashes = {name: digest for digest, name in
              (line.split() for line in Path(__file__).with_name('SHA256SUMS').read_text().splitlines())}
    cpu = machine()
    cpu.mem_map(0, 65536)
    cpu.mem_map(0x100000, 65536)
    boot = 0x10e900
    for name, addr, size in [('rom1.bin', 0, 65536), ('mbrec0.bin', 0x101000, 1024),
                             ('brec0.bin', boot, 47104)]:
        data = (BASE/name).read_bytes()
        require(sha256(data).hexdigest() == hashes[name], 'Changed boot capture')
        cpu.mem_write(addr, data[:size])
    core = bytes(cpu.mem_read(boot, 47104))
    rom = bytes(cpu.mem_read(0, 65536))
    mbrec = bytes(cpu.mem_read(0x101000, 1024))

    # The immutable ROM builds its callback table. The boot record uses
    # slot +0x1c directly on failure, or forwards it to the next stage.
    run_to(cpu, 0x1cc4, 0x1cea)
    require(cpu.mem_read(0x10001c, 4) == pack('<I', 0x114d), 'Missing service callback')
    cpu.reg_write(UC_ARM_REG_R5, 1)
    run_to(cpu, 0x10120c, 0x114c)
    cpu.reg_write(UC_ARM_REG_R5, 0)
    cpu.mem_write(0x100034, pack('<I', 0x199))
    run_to(cpu, 0x10120c, boot+0x402)
    require(cpu.reg_read(UC_ARM_REG_R5) == 0x114d, 'Boot callback was not forwarded')
    # Supply the result of the kernel install call and skip debug logging.
    cpu.mem_write(boot+0x6916, b'\x70\x47')
    cpu.reg_write(UC_ARM_REG_R0, 0)
    run_to(cpu, boot+0x894, boot+0x8a2)
    cpu.reg_write(UC_ARM_REG_R0, 1)
    run_to(cpu, boot+0x894, 0x114c)
    # Skip clock and controller initialization. Run the descriptor copy.
    cpu.reg_write(UC_ARM_REG_SP, 0x101800)
    run_to(cpu, 0x1154, 0xfc8)
    run_to(cpu, 0xfce, 0xfe4)
    require(cpu.mem_read(0x100948, 4) == pack('<HH', 0x10d6, 0x10d6), 'Wrong USB descriptor')
    reset_trace(rom, mbrec)
    welcome_trace(cpu, boot, udisk)
    service_loop_trace(cpu)
    print('Early error paths reach ROM USB setup 10d6:10d6. No late recovery demonstrated.')
    return rom, core


def service_loop_trace(cpu):
    """Model foreground dispatch without a USB host, interrupts or a live timer."""
    cpu.mem_map(0xc0140000, 4096)
    cpu.mem_map(0xc0030000, 4096)
    cpu.mem_map(0xe000e000, 4096)
    state = 0x100ac0
    watchdog = 0xc003001c
    cpu.mem_write(state, bytes(32))
    # Idle iteration with controller status zero.
    run_to(cpu, 0x115e, 0x11c0)
    require(cpu.mem_read(watchdog, 4) == pack('<I', 0x1d), 'Missing idle watchdog feed')

    # Use the captured ROM's own BX LR as a stand-in for a plain return.
    cpu.mem_write(state+4, pack('<I', 0x19c))
    cpu.mem_write(state+9, b'\xff')

    calls = []

    def on_return(uc, address, size, data):
        calls.append(uc.reg_read(UC_ARM_REG_LR))
        require(uc.mem_read(watchdog, 4) == bytes(4), 'Feed before callback')

    cpu.hook_add(UC_HOOK_CODE, on_return, begin=0x19c, end=0x19c)
    for iteration in (1, 2):
        cpu.mem_write(watchdog, bytes(4))
        cpu.mem_write(0xe000e180, bytes(4))
        run_to(cpu, 0x115e, 0x11c0)
        require(calls == [0x117f] * iteration, 'Unexpected ROM callback sequence')
        require(cpu.mem_read(0xe000e180, 4) == pack('<I', 1 << 12), 'Missing IRQ disable')
        require(cpu.mem_read(watchdog, 4) == pack('<I', 0x1d), 'Missing post-return feed')
        require(cpu.mem_read(state+9, 1) == b'\xff', 'Dispatch flag changed')
    print('ROM dispatched twice after a plain return, feeding the watchdog between calls')

    # Compare a non-returning callback using the ROM's own branch-to-self.
    # Bound host execution by instruction count, never by simulated seconds.
    cpu.mem_write(state+4, pack('<I', 0x19e))
    cpu.mem_write(watchdog, bytes(4))
    cpu.emu_start(0x115f, 0x11c0, count=4096)
    require(cpu.reg_read(UC_ARM_REG_PC) == 0x19e, 'Expected stalled callback')
    require(cpu.mem_read(watchdog, 4) == bytes(4), 'Foreground fed during stall')
    print('Stalled callback blocked the foreground feed. Hardware reset remains untested.')


def reset_trace(rom, mbrec):
    """Assume a reset occurred, keeping a pending command in retained RAM."""
    from unicorn.arm_const import UC_ARM_REG_SP

    for good_read in (1, 2, 7, None):
        cpu = machine()
        for base, size in [(0, 65536), (0x100000, 65536), (0xe000e000, 4096),
                           (0xc0000000, 8192), (0xc0030000, 4096)]:
            cpu.mem_map(base, size)
        cpu.mem_write(0, rom)
        cpu.mem_write(0x100ac0, b'\xff'*40)
        sp, start = unpack('<II', rom[:8])
        cpu.reg_write(UC_ARM_REG_SP, sp)
        reads = []
        damaged = bytearray(mbrec)
        damaged[-1] ^= 1

        def read(uc, address, size, data):
            reads.append(uc.reg_read(UC_ARM_REG_R0))
            require(uc.reg_read(UC_ARM_REG_R1) == 2 and uc.reg_read(UC_ARM_REG_R2) == 0x101000,
                    'Unexpected MBREC destination')
            uc.mem_write(0x101000, mbrec if len(reads) == good_read else bytes(damaged))

        # Supply configuration, unavailable NAND, controller setup
        # and SD/MMC reads. Execute ROM checksum and retry logic unmodified.
        for address in (0x1430, 0x14ac, 0x1b14, 0x11d4, 0x1258, 0x1294):
            cpu.mem_write(address, b'\x70\x47')
        for address in (0x82c, 0x1f90):
            cpu.mem_write(address, b'\x00\x20\x70\x47')
        cpu.mem_write(0x17ec, b'\x01\x20\x70\x47')
        cpu.hook_add(UC_HOOK_CODE, read, begin=0x1294, end=0x1294)
        run_to(cpu, start, 0x2492)
        require(cpu.reg_read(UC_ARM_REG_SP) == 0x107ef8 and
                cpu.mem_read(0xc003001c, 4) == pack('<I', 0x1d), 'Unexpected ROM reset setup')
        # The configuration stub returns success with a zero output word.
        cpu.mem_write(0x107ef8, bytes(4))
        run_to(cpu, 0x2492, 0x10106c if good_read else 0x1138)
        require(reads == ([8, 8, 10, 10, 12, 12]*2)[:good_read], 'Unexpected boot retry order')
        if good_read:
            require(cpu.reg_read(UC_ARM_REG_SP) == 0x101800, 'Missing MBREC stack setup')
        else:
            require(cpu.mem_read(0x100ac0, 40) == bytes(40), 'Pending command survived USB setup')
    print('Modeled NAND unavailable: ROM reached stock MBREC on SD/MMC reads 1, 2 and 7, cleared USB state after 12 failures')


def welcome_trace(cpu, boot, udisk):
    """Compare the captured USB restart request with the early welcome branch."""
    from unicorn.arm_const import UC_ARM_REG_R5, UC_ARM_REG_SP

    marker = 0x130000
    cpu.mem_map(marker, 4096)
    cpu.mem_map(0xc0030000, 4096)
    # UDISK and BREC overlap in RAM. Execute the short PC-relative fragment
    # in a separate scratch page. Preserve the observed word for BREC.
    cpu.mem_map(0x120000, 4096)
    cpu.mem_write(0x120000, udisk[0x2800:0x3800])
    run_to(cpu, 0x12077a, 0x120788)
    request = bytes(cpu.mem_read(marker, 4))
    require(request == cpu.mem_read(boot+0x11b8, 4) and
            cpu.mem_read(0xc003001c, 4) == pack('<I', 0x5f), 'Unexpected USB restart state')
    cpu.mem_unmap(0xc0030000, 4096)
    for retained in (True, False):
        cpu.reg_write(UC_ARM_REG_SP, 0x101800)
        cpu.reg_write(UC_ARM_REG_R5, 0x114d)
        cpu.mem_write(marker, request if retained else bytes(4))
        run_to(cpu, boot+0x4f6, 0x114c if retained else boot+0x1020)
    print('Retained USB request reached ROM service, zeroed request continued into welcome code')

    # Skip clock, panel and power setup. Observe the stock frame geometry
    # and buffer reuse. No NAND requests or LCD writes leave the emulator.
    run_to(cpu, boot+0x111c, boot+0x1a7a)
    rect = cpu.reg_read(UC_ARM_REG_R0)
    require(cpu.mem_read(rect, 8) == pack('<4H', 0, 0, 240, 320), 'Wrong welcome window')
    # Model the captured 8 KiB page layout. Run the original read planner
    # down to its device callback and capture the sector descriptors.
    run_to(cpu, boot+0x440, boot+0x450)
    # Assume mapped pages, 16 sectors per page and the first BREC block.
    cpu.mem_write(0x20369c, b'\x01')
    cpu.mem_write(0x20377b, b'\x10')
    cpu.mem_write(0x203784, pack('<HH', 512, 8192))
    cpu.mem_write(0x10f29c, pack('<I', boot+0x1f0))
    cpu.mem_write(boot+0x61f6, b'\x70\x47')
    sectors = []

    def read_plan(uc, address, size, data):
        descriptor = uc.mem_read(uc.reg_read(UC_ARM_REG_R0), 15)
        block, page, start, count = unpack('<8xHHxBB', descriptor)
        require(0 < count <= 16-start, 'Invalid boot artwork request')
        sectors.extend((block, page, start+i) for i in range(count))

    cpu.hook_add(UC_HOOK_CODE, read_plan, begin=boot+0x61f6, end=boot+0x61f6)
    reads, pixels = [], []

    def record(uc, address, size, data):
        data.append(tuple(uc.reg_read(reg) for reg in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2)))

    for offset, log in ((0x22c, reads), (0x16ba, pixels)):
        addr = boot+offset
        if log is pixels:
            cpu.mem_write(addr, b'\x70\x47')
        cpu.hook_add(UC_HOOK_CODE, record, log, begin=addr, end=addr)
    run_to(cpu, boot+0x113e, boot+0x119e)
    require(reads == [(0x102000, i, min(40, 300-i)) for i in range(0, 300, 40)],
            'Unexpected welcome read sequence')
    require(pixels == [(addr, count*256, 0) for addr, _, count in reads],
            'Unexpected welcome transfer size')
    table = cpu.mem_read(boot+0x100, 25)
    require(sectors == [(3, table[i//16], i%16) for i in range(92, 392)],
            f'Artwork sector mismatch: {sectors[:3]} ... {sectors[-3:]}')
    print('Stock welcome path requests 300 sectors in eight chunks for 240 x 320 pixels')


def grid_layout(cpu, code, covers):
    """Same guarded, preloaded memory budget for both offline grid tests."""
    entry, table, stack = 0x121000, 0x121800, 0x12f000
    length = len(covers)//4
    tiles = (0x108000, 0x111000, 0x122000, 0x122000+length)
    require(length in (113*113*2, 4*56*56*2) and len(covers) == 4*length and 0 < len(code) <= table-entry, 'Unexpected grid layout')
    cpu.mem_map(entry, 4096, UC_PROT_READ | UC_PROT_EXEC)
    cpu.mem_write(entry, code)
    cpu.mem_write(table, pack('<4I', *tiles))
    for base, pages in ((tiles[0], 7), (tiles[1], 7), (tiles[2], 13)):
        cpu.mem_map(base, pages*4096, UC_PROT_READ)
    for index, addr in enumerate(tiles):
        cpu.mem_write(addr, covers[index*length:(index+1)*length])
    cpu.mem_map(stack, 4096, UC_PROT_READ | UC_PROT_WRITE)
    return entry, table, stack


def panel_trace(core, code, covers, frame, *, inputs=None, extra=(), outcome=1):
    """Observe stock welcome display writes without storage or physical I/O."""
    from unicorn.arm_const import UC_ARM_REG_SP
    boot = 0x10e900
    cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    entry, table, stack = grid_layout(cpu, code, covers)
    # Expose only the LCD routines, their data, the black clear buffer and
    # a private stack. No USB reader, boot request or NAND pages are mapped.
    cpu.mem_map(0x10f000, 4096, UC_PROT_READ | UC_PROT_EXEC)
    # Mutable display state shares a page with the captured routines.
    cpu.mem_map(0x110000, 4096)

    def check_state(uc, access, address, size, value, data):
        require(0x1105b8 <= address and address+size <= 0x1105be,
                f'Unexpected write inside boot code at {address:#x}')

    cpu.hook_add(UC_HOOK_MEM_WRITE, check_state, begin=0x110000, end=0x110fff)
    cpu.mem_write(0x10f000, core[0x700:0x2700])
    cpu.mem_map(0x102000, 3*4096, UC_PROT_READ | UC_PROT_WRITE)
    for base, size in ((0xc0000000, 8192), (0xc01a0000, 4096), (0xc01c0000, 4096)):
        cpu.mem_map(base, size, UC_PROT_READ | UC_PROT_WRITE)
    cpu.mem_map(0xc0190000, 4096, UC_PROT_READ | UC_PROT_WRITE)
    # Mirror the calls at BREC 0x110e and 0x119e. Hooks only observe execution.
    services = [boot+offset+1 for offset in (0x157e, 0x1b7a, 0x1a7a, 0x16ba, 0x124a, 0x120c)]
    # Reserve the low stack guard for a synthetic one-use ticket.
    ticket = stack
    armed = pack('<I', 0x52555448)
    phases = [([], set()) for _ in range(3)]
    phase = rows = 0
    window_controls = []
    if inputs:
        require(len(inputs) <= 1536, 'Input script too large')
        cpu.mem_write(table+512, inputs)

    def observe(uc, address, size, data):
        nonlocal phase, rows
        if address == boot+0x157e:
            require(uc.mem_read(ticket, 4) == bytes(4) and phase == 0,
                    'Display initialized before ticket consumption')
            return
        if address == boot+0x1a7a:
            if phase >= 2:
                require(rows == 320 and len(phases) < 3+len(extra), 'Unexpected redraw')
                rows = 0
                phase = len(phases)
                phases.append(([], set()))
            return
        if address == boot+0x16ba:
            if uc.reg_read(UC_ARM_REG_R1) != 240:
                require(phase == 0, 'Unexpected row size')
                return
            require(phase != 2, 'Late grid row')
            if phase == 0:
                phase = 1
            rows += 1
        else:
            require(phase == 1 and rows == 320, 'Unexpected backlight timing')
            phase = 2

    for address in (boot+0x157e, boot+0x1a7a, boot+0x16ba, boot+0x124a):
        cpu.hook_add(UC_HOOK_CODE, observe, begin=address, end=address)

    def check_clear(uc, access, address, size, value, data):
        require(phase == 0 and address+size <= 0x102000+9600, 'Unexpected clear buffer access')

    cpu.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, check_clear, begin=0x102000, end=0x104fff)

    def lcd(uc, access, address, size, value, data):
        writes, registers = phases[phase]
        registers.add(address)
        if address == 0xc01a0010:
            window_controls.append((phase, uc.reg_read(UC_ARM_REG_PC)-boot, value))
        if address == 0xc01a0014:
            writes.append((uc.reg_read(UC_ARM_REG_PC)-boot, value))

    cpu.hook_add(UC_HOOK_MEM_WRITE, lcd, begin=0xc0000000, end=0xc01c0fff)

    # A zero-filled buffer would let a missing black-clear pass unnoticed.
    scratch = 0x102000
    cpu.mem_write(scratch, b'\xa5'*(3*4096))
    cpu.mem_write(stack, b'\xa5'*4096)
    lowest = stack+4096
    initial_sp = stack+4096

    def stack_write(uc, access, address, size, value, data):
        nonlocal lowest
        if address == ticket:
            require(size == 4 and value == 0 and phase == 0, 'Invalid ticket write')
            return
        lowest = min(lowest, address)
        require(address+size <= initial_sp, 'Unexpected caller frame write')

    cpu.hook_add(UC_HOOK_MEM_WRITE, stack_write, begin=stack, end=stack+4095)

    def draw(selected, budget):
        cpu.reg_write(UC_ARM_REG_SP, initial_sp)
        cpu.reg_write(UC_ARM_REG_R0, table)
        cpu.reg_write(UC_ARM_REG_R1, selected)
        cpu.reg_write(UC_ARM_REG_R2, table+16)
        cpu.reg_write(UC_ARM_REG_R3, table+512 if inputs else 0)
        cpu.reg_write(UC_ARM_REG_LR, entry+4095)
        cpu.emu_start(entry+1, entry+4094, count=budget)
        require(cpu.reg_read(UC_ARM_REG_PC) == entry+4094 and
                cpu.reg_read(UC_ARM_REG_SP) == initial_sp and cpu.mem_read(ticket, 4) == bytes(4),
                'Display did not return cleanly with a consumed ticket')

    for missing in range(len(services)):
        incomplete = services.copy()
        incomplete[missing] = 0
        cpu.mem_write(table+16, pack('<7I', ticket, *incomplete))
        cpu.mem_write(ticket, armed)
        draw(0, 1000)
        require(cpu.reg_read(UC_ARM_REG_R0) == 0, 'Accepted incomplete display table')
    cpu.mem_write(table+16, pack('<7I', ticket, *services))
    cpu.mem_write(ticket, armed)
    draw(16 if inputs else 4, 1000)
    draw(0, 1000)  # The invalid selection consumed the ticket.
    require(phase == 0 and not phases[0][1], 'Rejected draw changed display registers')

    cpu.mem_write(ticket, armed)
    draw(0, 45000000+10000000*len(extra))
    require(phase == 2+len(extra) and rows == 320, 'Display sequence incomplete')
    if inputs:
        require(cpu.reg_read(UC_ARM_REG_R0) == outcome, 'Incorrect browser exit')
    require(cpu.mem_read(scratch, 9600) == bytes(9600), 'Incomplete black clear buffer')
    writes, registers = phases[0]
    commands = [v for pc, v in writes if pc == 0x15de]
    require(commands[:3] == [0x11, 0x36, 0x3a] and 0x29 in commands and
            commands[-4:] == [0x36, 0x2a, 0x2b, 0x2c], 'Unexpected display setup')
    require([v for pc, v in writes if pc == 0x1686] == [0]*(240*320),
            'Expected one black frame before the welcome image')
    require([v for _, v in writes[-13:]] == [0x36, 0, 0x2a, 0, 0, 0, 239, 0x2b, 0, 0, 1, 63, 0x2c],
            'Unexpected welcome orientation or bounds')
    frame_regs = {0xc0001000, 0xc01a0000, 0xc01a0014, 0xc01c00b0}
    frame_regs.update(0xc01c0000+offset for offset in (*range(4, 40, 4), 44, 48))
    require(registers == frame_regs | {0xc0000000, 0xc0001008, 0xc0001034, 0xc01a0008,
                                       0xc01a000c, 0xc01a0010, 0xc01c0058, 0xc01c0210,
                                       0xc01c0220}, 'Unexpected display setup registers')
    for index, expected_frame in enumerate((frame, *extra)):
        writes, registers = phases[index+2 if index else 1]
        if index:
            require([value for _, value in writes[:11]] ==
                    [0x2a, 0, 0, 0, 239, 0x2b, 0, 0, 1, 63, 0x2c],
                    'Missing redraw window')
            writes = writes[11:]
        require(len(writes) == 240*320, 'Incomplete boot display frame')
        expected_regs = frame_regs | {0xc01a0010} if index else frame_regs
        require(registers == expected_regs, f'Unexpected frame {index} registers')
        if index:
            controls = [(pc, v) for stage, pc, v in window_controls if stage == index+2]
            # At 0x1618 BREC writes zero for each of eight window parameter bytes.
            require(controls == [(0x1618, 0)]*8, f'Unexpected window controls {controls}')
        for (pc, value), pixel in zip(writes, unpack('>76800H', expected_frame)):
            expected = ((pixel & 0xf800) << 8) | ((pixel & 0x7e0) << 5) | ((pixel & 31) << 3)
            require(pc == 0x1686 and value == expected, f'Boot display pixel mismatch, frame {index}')
    writes, registers = phases[2]
    require(not writes, 'Unexpected pixel after grid')
    require(registers == {0xc0000000, 0xc0001008, 0xc0001060, 0xc0190400, 0xc0190414,
                          0xc0190418, 0xc01c005c}, 'Unexpected post-frame PWM setup')
    require(cpu.reg_read(UC_ARM_REG_SP) == initial_sp and lowest >= stack+512,
            'Display stack exhausted or unbalanced')
    require(cpu.mem_read(0x1105bd, 1) == bytes(1), 'LCD acquisition count did not return to zero')
    require(cpu.mem_read(scratch+9600, 3*4096-9600) == b'\xa5'*(3*4096-9600),
            'Clear buffer exceeded 9,600 bytes')
    before = cpu.mem_read(0x1105b8, 6)
    cpu.hook_add(UC_HOOK_MEM_WRITE, lambda *args: require(False, 'Replay wrote registers'),
                 begin=0xc0000000, end=0xc01c0fff)
    phase = 0
    draw(0, 1000)
    require(cpu.reg_read(UC_ARM_REG_R0) == 0 and cpu.mem_read(0x1105b8, 6) == before,
            'Replay changed display state')
    print('Missing display routines, invalid selection and replay rejected offline')
    print(f'Boot LCD setup, clear and {76800*(1+len(extra)):,} pixels verified. Deepest stack write {initial_sp-lowest} bytes.')

def music_task(stock, image, argument, *, initialized=True, accepted=True, running=False):
    """Trace the foreground MUSIC task to its post-engine-request continuation."""
    from unicorn.arm_const import UC_ARM_REG_SP
    cpu, entry, _ = load(stock, image, 'music.ap', argument=argument, mclass=True)
    require(entry == 0x110001, 'Wrong Music entry')
    run_to(cpu, LOAD+0x106, 0x1102ee)
    require(cpu.reg_read(UC_ARM_REG_R3) == 16, 'Missing Music task allocation')
    cpu.reg_write(UC_ARM_REG_R0, 1)
    run_to(cpu, cpu.reg_read(UC_ARM_REG_LR), 0x1102d8)
    require(cpu.reg_read(UC_ARM_REG_R3) == 51, 'Missing scheduler setup')
    cpu.reg_write(UC_ARM_REG_R0, 0)
    run_to(cpu, cpu.reg_read(UC_ARM_REG_LR), 0x1102ee)
    task, arg, stack = unpack('<III', cpu.mem_read(cpu.reg_read(UC_ARM_REG_R0), 12))
    require(cpu.reg_read(UC_ARM_REG_R3) == 13 and (task, arg, stack) ==
            (0x110075, argument, 0x206ac0), 'Wrong foreground task descriptor')
    cpu.reg_write(UC_ARM_REG_R0, 0)
    run_to(cpu, cpu.reg_read(UC_ARM_REG_LR), LOAD+0x108)

    # Give MUSIC the stack top from its own task descriptor. The size of the
    # real allocation is unknown. Only use the top 2 KiB in this experiment.
    cpu.mem_map(0x206000, 4096)
    cpu.reg_write(UC_ARM_REG_SP, stack)
    cpu.reg_write(UC_ARM_REG_R0, arg)
    music = stock['music.ap']
    for index in (0x80c, 0x818, 0x848):
        source, bank, size = unpack('<III', music[index:index+12])
        cpu.mem_map(bank, 4096)
        cpu.mem_write(bank, music[source:source+size])
    run_to(cpu, task, 0x1802100a)
    # Model the return of MUSIC initialization at 0x3888 and background status.
    cpu.reg_write(UC_ARM_REG_R0, int(initialized))
    cpu.mem_write(0x202fbc, bytes([int(running)]))
    if not initialized:
        run_to(cpu, 0x1802100e, 0x18021022)
        require(cpu.reg_read(UC_ARM_REG_R0) == 0x8006, 'Wrong Music init failure')
        return None
    run_to(cpu, 0x1802100e, 0x1102d8)
    require(cpu.reg_read(UC_ARM_REG_R3) == 62, 'Wrong foreground setup request')
    cpu.reg_write(UC_ARM_REG_R0, 0)
    run_to(cpu, cpu.reg_read(UC_ARM_REG_LR), 0x18041112)
    # This call classifies the extension. It does not fetch a bookmark.
    # Supply only the extension of a synthetic saved MP3 and model strcmp.
    extension = cpu.reg_read(UC_ARM_REG_R0)
    require(extension == 0x200378, 'Unexpected saved extension address')
    cpu.mem_write(extension, b'mp3\0')
    pc = 0x18041112
    for i, expected in enumerate((b'MP1', b'MP2', b'MP3')):
        run_to(cpu, pc, 0x1102ee)
        left, right, width, op = (cpu.reg_read(reg) for reg in
                                  (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
        require((left, right, width, op) == (extension, 0x180c12ee+4*i, 4, 5) and
                cpu.mem_read(right, 4) == expected+b'\0', 'Unexpected extension comparison')
        cpu.reg_write(UC_ARM_REG_R0, int(cpu.mem_read(left, 4) != cpu.mem_read(right, 4)))
        pc = cpu.reg_read(UC_ARM_REG_LR)
    run_to(cpu, pc, 0x18041116)
    require(cpu.reg_read(UC_ARM_REG_R0) == 5 and cpu.mem_read(extension, 4) == b'MP3\0',
            'Stock MP3 classification failed')
    if running:
        # A live Music engine skips the entire launch block.
        run_to(cpu, 0x18041116, 0x1804118c)
        require(cpu.mem_read(0x20003f, 1) == bytes(1), 'Unexpected pending restart')
        return cpu
    run_to(cpu, 0x18041116, 0x18041302)
    require(cpu.mem_read(0x20003f, 1) == b'\x01', 'Missing pending restart')
    packet = bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R1), 8))
    flags = (0x80 if argument == 16 else 0x40) | cpu.mem_read(0x200374, 1)[0]
    require(cpu.reg_read(UC_ARM_REG_R0) == 18 and packet[:6] == pack('<IBB', 0x202, 23, flags),
            'Wrong Music launch packet')
    # Model the trip through the manager on a separate task.
    manager = machine()
    require(dispatch(stock, manager, packet, 1) == ('mengine.ap', flags),
            'Music failed to route to MENGINE')
    cpu.reg_write(UC_ARM_REG_R0, int(accepted))
    run_to(cpu, 0x18041306, 0x1804117a)
    require(cpu.reg_read(UC_ARM_REG_R0) == int(accepted), 'Wrong engine request result')
    return cpu if accepted else None
