//go:build !purego

// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

#include "textflag.h"

// Encodings shared with Go 1.22, whose assembler lacks these vector mnemonics.
// SXTL/SXTL2 widen signed bytes to halfwords, then halfwords to words.
// SCVTF converts four exact signed integers to FP32.
#define SXTL8(d,n)  WORD $(0x0f08a400 | ((n)<<5) | (d))
#define SXTL28(d,n) WORD $(0x4f08a400 | ((n)<<5) | (d))
#define SXTL16(d,n) WORD $(0x0f10a400 | ((n)<<5) | (d))
#define SXTL216(d,n) WORD $(0x4f10a400 | ((n)<<5) | (d))
#define SCVTF4(d) WORD $(0x4e21d800 | ((d)<<5) | (d))
#define FADDP4(d,n,m) WORD $(0x6e20d400 | ((m)<<16) | ((n)<<5) | (d))

#define EXPAND16(ptr,a,b,c,d) \
	VLD1.P 16(ptr), [V5.B16]; \
	SXTL8(6,5); SXTL28(7,5); \
	SXTL16(a,6); SXTL216(b,6); SXTL16(c,7); SXTL216(d,7); \
	SCVTF4(a); SCVTF4(b); SCVTF4(c); SCVTF4(d)

TEXT ·dotQ8HeadNEON(SB), NOSPLIT, $0-160
	MOVD x0_base+0(FP), R0
	MOVD x1_base+24(FP), R1
	MOVD x1_len+32(FP), R9
	MOVD w0_base+48(FP), R2
	MOVD w1_base+72(FP), R3
	MOVD s0_base+96(FP), R4
	MOVD s1_base+120(FP), R5
	MOVD s0_len+104(FP), R6
	VEOR V0.B16, V0.B16, V0.B16
	CBZ R6, done

block:
	VEOR V1.B16, V1.B16, V1.B16
	VEOR V2.B16, V2.B16, V2.B16
	VEOR V3.B16, V3.B16, V3.B16
	VEOR V4.B16, V4.B16, V4.B16
	MOVD $4, R7

lanes:
	EXPAND16(R2,8,9,10,11)
	EXPAND16(R3,12,13,14,15)
	VLD1.P 64(R0), [V24.S4, V25.S4, V26.S4, V27.S4]
	VFMLA V8.S4,  V24.S4, V1.S4
	VFMLA V12.S4, V24.S4, V2.S4
	VFMLA V9.S4,  V25.S4, V1.S4
	VFMLA V13.S4, V25.S4, V2.S4
	VFMLA V10.S4, V26.S4, V1.S4
	VFMLA V14.S4, V26.S4, V2.S4
	VFMLA V11.S4, V27.S4, V1.S4
	VFMLA V15.S4, V27.S4, V2.S4
	CBZ R9, next
	VLD1.P 64(R1), [V28.S4, V29.S4, V30.S4, V31.S4]
	VFMLA V8.S4,  V28.S4, V3.S4
	VFMLA V12.S4, V28.S4, V4.S4
	VFMLA V9.S4,  V29.S4, V3.S4
	VFMLA V13.S4, V29.S4, V4.S4
	VFMLA V10.S4, V30.S4, V3.S4
	VFMLA V14.S4, V30.S4, V4.S4
	VFMLA V11.S4, V31.S4, V3.S4
	VFMLA V15.S4, V31.S4, V4.S4
next:
	SUB $1, R7
	CBNZ R7, lanes

	// Each output reduces (a+b)+(c+d), then applies its scale once.
	FADDP4(1,1,2)
	FADDP4(3,3,4)
	FADDP4(1,1,3)
	VLD1.P 4(R4), V5.S[0]
	VLD1.P 4(R5), V5.S[1]
	VZIP1 V5.D2, V5.D2, V5.D2
	VFMLA V5.S4, V1.S4, V0.S4
	SUB $1, R6
	CBNZ R6, block
done:
	VMOV V0.S[0], R8
	MOVW R8, a00+144(FP)
	VMOV V0.S[1], R8
	MOVW R8, a01+148(FP)
	VMOV V0.S[2], R8
	MOVW R8, a10+152(FP)
	VMOV V0.S[3], R8
	MOVW R8, a11+156(FP)
	RET
