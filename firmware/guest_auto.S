@ Resident stub for the unattended test image and post-scan sync hook.
@ The post-USB scan program's task function calls this instead of its stock main.
@ Default: calls bank 0 before entering stock main.
@ With AFTER_MAIN: runs stock main unchanged first, then calls bank 0 and returns
@ stock main's result to the task function.
	.syntax unified
	.arch armv7-m
	.thumb
	.text
	.global auto_stub
	.thumb_func
auto_stub:
#ifdef AFTER_MAIN
	push	{r4-r7, lr}
	ldr	r3, =STOCK_MAIN
	blx	r3
	push	{r0}
	ldr	r0, =SCRATCH
	ldr	r3, =BANK_ENTRY
	blx	r3
	pop	{r0}
	pop	{r4-r7, pc}
#else
	push	{r0-r7, lr}
	ldr	r0, =SCRATCH
	ldr	r3, =BANK_ENTRY
	blx	r3
	pop	{r0-r7, lr}
	ldr	pc, =STOCK_MAIN
#endif
	.ltorg
