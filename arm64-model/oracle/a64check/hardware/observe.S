// SPDX-License-Identifier: Apache-2.0
// Adapted from Ethan's arm64-model/oracle/observe.S in rattle-foundation/rattle
// PR #293. Return NZCV as a four-bit value and use a private capture symbol.
//
// capture(x, y, record, function, nzcv). The fixed programs touch only X0,
// X1, FP, LR, SP and NZCV. X19 holds the result buffer and X20 the saved SP.
.text
.p2align 2
#ifdef __APPLE__
.private_extern _capture
_capture:
#else
.globl capture
.hidden capture
capture:
#endif
    stp x29, x30, [sp, #-16]!
    mov x29, sp
    stp x19, x20, [sp, #-16]!
    mov x19, x2
    mov x20, sp
    adr x5, 1f
    stp x20, x29, [x19]
    str x5, [x19, #16]
    msr nzcv, x4
    blr x3
1:
    mrs x6, nzcv
    lsr x6, x6, #28
    mov x5, sp
    stp x0, x1, [x19, #24]
    stp x5, x29, [x19, #40]
    stp x30, x6, [x19, #56]
    mov sp, x20
    ldp x19, x20, [sp], #16
    ldp x29, x30, [sp], #16
    ret
#ifndef __APPLE__
.section .note.GNU-stack,"",%progbits
#endif
