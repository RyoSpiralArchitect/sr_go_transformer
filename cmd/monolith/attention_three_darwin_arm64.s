//go:build !purego

// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

#include "textflag.h"

// A stripe holds 16 consecutive dimensions per head. The four widened
// vectors serve all three heads. Keep each FMA chain in token order.
#define ACCUMULATE(score, a, b, c, d) \
	VLD1R.P 4(score), [V22.S4]; \
	VFMLA V18.S4, V22.S4, a; \
	VFMLA V19.S4, V22.S4, b; \
	VFMLA V20.S4, V22.S4, c; \
	VFMLA V21.S4, V22.S4, d

TEXT ·attentionThreeValuePageNEON(SB), NOSPLIT, $0-56
	MOVD values+0(FP), R0
	MOVD strideBytes+8(FP), R1
	MOVD rows+16(FP), R2
	MOVD out+24(FP), R6
	MOVD s0+32(FP), R3
	MOVD s1+40(FP), R4
	MOVD s2+48(FP), R5
	MOVD $8, R9

stripe:
	ADD $512, R6, R7
	ADD $1024, R6, R8
	VLD1 (R6), [V0.S4, V1.S4, V2.S4, V3.S4]
	VLD1 (R7), [V4.S4, V5.S4, V6.S4, V7.S4]
	VLD1 (R8), [V8.S4, V9.S4, V10.S4, V11.S4]
	MOVD R0, R10
	MOVD R2, R11
	MOVD R3, R12
	MOVD R4, R13
	MOVD R5, R14

position:
	VLD1 (R10), [V16.H8, V17.H8]
	WORD $0x0e217a12 // FCVTL  V18.4S, V16.4H
	WORD $0x4e217a13 // FCVTL2 V19.4S, V16.8H
	WORD $0x0e217a34 // FCVTL  V20.4S, V17.4H
	WORD $0x4e217a35 // FCVTL2 V21.4S, V17.8H
	ACCUMULATE(R12, V0.S4, V1.S4, V2.S4, V3.S4)
	ACCUMULATE(R13, V4.S4, V5.S4, V6.S4, V7.S4)
	ACCUMULATE(R14, V8.S4, V9.S4, V10.S4, V11.S4)
	ADD R1, R10, R10
	SUBS $1, R11, R11
	BNE position

	VST1 [V0.S4, V1.S4, V2.S4, V3.S4], (R6)
	VST1 [V4.S4, V5.S4, V6.S4, V7.S4], (R7)
	VST1 [V8.S4, V9.S4, V10.S4, V11.S4], (R8)
	ADD $32, R0, R0
	ADD $64, R6, R6
	SUBS $1, R9, R9
	BNE stripe
	RET
