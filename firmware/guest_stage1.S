@ Stage 1 and 2 guest stub for the e-book slot. Runs before the stock entry.
@ Fills the screen green through the stock LCD driver, sleeps one second,
@ clears the scratch it borrowed from the program's zeroed data and enters
@ stock with its arguments intact.
	.syntax unified
	.arch armv7-m
	.thumb
	.text
	.equ SCRATCH, 0x200200		@ inside the e-book program's zeroed data
	.equ LCD_WINDOW, 0x119bd9
	.equ LCD_PIXELS, 0x1197d5
	.global stage1
	.thumb_func
stage1:
	push	{r0-r7, lr}
	ldr	r4, =SCRATCH
	add	r5, r4, #480		@ window: x, y, width, height
	movs	r0, #0
	strh	r0, [r5]
	strh	r0, [r5, #2]
	movs	r0, #240
	strh	r0, [r5, #4]
	mov	r0, #320
	strh	r0, [r5, #6]
	movw	r1, #0xe007		@ green, high byte first
	movs	r2, #240
	mov	r0, r4
1:	strh	r1, [r0], #2
	subs	r2, #1
	bne	1b
	mov	r0, r5
	movs	r1, #0
	movs	r2, #0
	ldr	r3, =LCD_WINDOW
	blx	r3
	mov	r6, #320
2:	mov	r0, r4
	movs	r1, #240
	movs	r2, #0
	ldr	r3, =LCD_PIXELS
	blx	r3
	subs	r6, #1
	bne	2b
	movs	r0, #100		@ ten-millisecond ticks
	movs	r1, #0
	movs	r2, #0
	movs	r3, #49
	bl	service
#ifdef BANK_ENTRY			@ stage 2: a routine in our own bank 0
	mov	r0, r4
	mov	r1, r5
	ldr	r3, =BANK_ENTRY
	blx	r3
#endif
	mov	r0, r4
	movs	r1, #0
	movs	r2, #244
3:	strh	r1, [r0], #2
	subs	r2, #1
	bne	3b
	pop	{r0-r7, lr}
	ldr	pc, =STOCK_ENTRY
service:			@ the kernel returns through LR
	svc	#15
	bx	lr
	.ltorg
