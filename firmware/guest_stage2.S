@ Stage 2 guest bank. Loaded by the stock bank handler as foreground bank 0
@ at 0x18001000 on the first call. Fills the screen blue for one second.
@ r0 = 480-byte row buffer, r1 = window rectangle already holding 0, 0, 240, 320.
	.syntax unified
	.arch armv7-m
	.thumb
	.text
	.equ LCD_WINDOW, 0x119bd9
	.equ LCD_PIXELS, 0x1197d5
	.global stage2
	.thumb_func
stage2:
	push	{r4-r6, lr}
	mov	r4, r0
	mov	r5, r1
	movw	r1, #0x1f00		@ blue, high byte first
	movs	r2, #240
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
	movs	r0, #100
	movs	r1, #0
	movs	r2, #0
	movs	r3, #49
	bl	service
	pop	{r4-r6, pc}
service:			@ the kernel returns through LR
	svc	#15
	bx	lr
	.ltorg
