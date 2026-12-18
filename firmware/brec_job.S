@ Service-mode host for the stock BREC image routines. Offline until
@ firmware/writer.md says otherwise. Loaded at 0x11b000 beside a verified BREC
@ copy at 0x10e900 whose program and erase entries branch to the counters
@ below. With those two patches in place nothing here programs or erases NAND.
@
@ The reader calls entry in its USB handler. Command 0 runs stock main through
@ table creation, then reads image sector 0. Command 1 reads sectors, 3 copies memory to the
@ buffer and 4 reads one raw page with its spare bytes. Commands 5 and 6 call
@ the stock image write and flush. Command 7 commits the zone map the way stock
@ does when it evicts a dirty map. They reach NAND only in a build whose
@ program and erase entries are left unpatched. The clocks stay
@ as the ROM left them. Stock's clock switch breaks the USB link.
	.syntax unified
	.arch armv7-m
	.thumb
	.text
	.equ RES, 0x11b400
	.equ BUF, 0x11c000
	.equ STACK, 0x10e800
	.equ BREC_MAIN, 0x10ecfb
	.equ BREC_READ, 0x11485f
	.equ BREC_PAGE, 0x114af7
	.equ BREC_WRITE, 0x119945
	.equ BREC_FLUSH, 0x119a85
	.equ BREC_MAP, 0x1159d5
	.equ WD_CTL, 0xc003001c

	.global entry
	.thumb_func
entry:				@ +0x00
	push	{r4-r11, lr}
	ldr	r4, =RES
	str	sp, [r4, #8]
	ldr	r0, =STACK
	mov	sp, r0
	bl	feed
	ldr	r0, [r4, #0xc]
	cmp	r0, #3
	beq	copy_cmd
	cmp	r0, #4
	beq	page_cmd
	cmp	r0, #5
	beq	write_cmd
	cmp	r0, #6
	beq	flush_cmd
	cmp	r0, #7
	beq	commit_cmd
	cbnz	r0, read_cmd
	str	r0, [r4, #0x34]
	movs	r0, #0
	str	r0, [r4, #0x1c]
	str	r0, [r4, #0x20]
	str	r0, [r4, #0x14]
	adr	r0, fail
	adds	r0, #1
	movs	r1, #3
	ldr	r2, =BREC_MAIN
	blx	r2
	b	fail

	.balign 4
	.global resume
	.thumb_func
resume:				@ reached from 0x10ee2a after table creation
	ldr	r4, =RES
	movs	r0, #1
	str	r0, [r4, #0x14]
	bl	snapshot
	movs	r0, #0
	str	r0, [r4, #0x24]
	movs	r0, #32
	str	r0, [r4, #0x28]
	b	do_read

read_cmd:
do_read:
	ldr	r0, [r4, #0x24]
	ldr	r1, =BUF
	ldr	r2, [r4, #0x28]
	ldr	r3, =BREC_READ
	blx	r3
	str	r0, [r4, #0x18]
	movs	r0, #2
	str	r0, [r4, #0x14]
	b	leave

write_cmd:			@ command 5: stock image write. arg0 = sector, arg1 = sectors
	ldr	r0, [r4, #0x24]
	ldr	r1, =BUF
	ldr	r2, [r4, #0x28]
	ldr	r3, =BREC_WRITE
	blx	r3
	str	r0, [r4, #0x18]
	b	done

flush_cmd:			@ command 6: stock flush of the image block table
	ldr	r3, =BREC_FLUSH
	blx	r3
	str	r0, [r4, #0x18]
	b	done

commit_cmd:			@ command 7: stock commit of the zone 0 block map if it is marked dirty
	movs	r0, #2
	str	r0, [r4, #0x18]
	ldr	r1, =0x203690
	ldrb	r1, [r1]
	lsls	r1, r1, #28
	bpl	done
	movs	r0, #0
	movs	r1, #0
	movs	r2, #0
	ldr	r3, =BREC_MAP
	blx	r3
	str	r0, [r4, #0x18]
	b	done

copy_cmd:			@ command 3: memory at arg0, arg1 bytes, to the buffer
	ldr	r0, =BUF
	ldr	r1, [r4, #0x24]
	ldr	r2, [r4, #0x28]
	bl	copy
	b	done

page_cmd:			@ command 4: raw stock page read. arg0 = block | page << 16
	sub	sp, #16
	ldr	r0, =BUF
	str	r0, [sp]
	add	r0, r4, #0x4c0
	mvn	r1, #0
	str	r1, [r0]
	str	r1, [r0, #4]
	str	r0, [sp, #4]
	ldr	r0, [r4, #0x24]
	strh	r0, [sp, #8]
	lsrs	r0, r0, #16
	strh	r0, [sp, #10]
	movs	r0, #0
	strb	r0, [sp, #13]
	ldr	r0, [r4, #0x28]		@ arg1 = sectors | chip << 8
	strb	r0, [sp, #14]
	lsrs	r0, r0, #8
	strb	r0, [sp, #12]
	mov	r0, sp
	ldr	r3, =BREC_PAGE
	blx	r3
	add	sp, #16
	str	r0, [r4, #0x18]
done:
	movs	r0, #2
	str	r0, [r4, #0x14]
	b	leave

	.balign 4
	.thumb_func
fail:				@ stock gave up and called the ROM handoff
	ldr	r4, =RES
	ldr	r0, =0xdead
	str	r0, [r4, #0x14]
	str	lr, [r4, #0x2c]
leave:
	bl	feed
	ldr	r0, [r4, #8]
	mov	sp, r0
	mov	r0, r4
	pop	{r4-r11, pc}

feed:
	ldr	r0, =WD_CTL
	ldr	r1, [r0]
	orr	r1, r1, #1
	str	r1, [r0]
	bx	lr

snapshot:			@ copy BREC state to plain RAM for the host
	push	{r4-r6, lr}
	ldr	r4, =RES
	add	r0, r4, #0x40
	ldr	r1, =0x203600
	mov	r2, #0x300
	bl	copy
	add	r0, r4, #0x340
	ldr	r1, =0x2037b4
	ldr	r1, [r1, #8]
	movs	r2, #0x40
	bl	copy
	add	r0, r4, #0x380
	ldr	r1, =0x203684
	ldr	r1, [r1]
	movs	r2, #0x100
	bl	copy
	pop	{r4-r6, pc}
copy:				@ skip pointers outside RAM and the data windows
	sub	r3, r1, #0x100000
	cmp	r3, #0x208000
	bhs	2f
1:	ldrb	r3, [r1], #1
	strb	r3, [r0], #1
	subs	r2, #1
	bne	1b
2:	bx	lr

	.balign 4
	.global log_stub
	.thumb_func
log_stub:			@ replaces the UART logger: count and keep the last 16 messages
	ldr	r1, =RES
	ldr	r2, [r1, #0x34]
	and	r3, r2, #15
	adds	r2, #1
	str	r2, [r1, #0x34]
	add	r1, r1, r3, lsl #2
	str	r0, [r1, #0x480]
	bx	lr

	.balign 4
	.global program_stub
	.thumb_func
program_stub:
	ldr	r1, =RES
	ldr	r2, [r1, #0x1c]
	adds	r2, #1
	str	r2, [r1, #0x1c]
	movs	r0, #1
	bx	lr
	.balign 4
	.global erase_stub
	.thumb_func
erase_stub:
	ldr	r1, =RES
	ldr	r2, [r1, #0x20]
	adds	r2, #1
	str	r2, [r1, #0x20]
	movs	r0, #1
	bx	lr
	.ltorg
