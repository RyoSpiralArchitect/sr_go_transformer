//go:build !purego

// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

#include "textflag.h"

// Each pair of accumulators owns eight dimensions of one output head.
// Match the fused FP32 arithmetic emitted for the scalar Darwin arm64 path.
#define ADD_WEIGHTED(score, lo, hi) \
	VLD1R.P 4(score), [V19.S4]; \
	VFMLA V17.S4, V19.S4, lo; \
	VFMLA V18.S4, V19.S4, hi

TEXT ·attentionSevenValuePageNEON(SB), NOSPLIT, $0-64
	MOVD values+0(FP), R0
	MOVD strideBytes+8(FP), R1
	MOVD rows+16(FP), R2
	MOVD out+24(FP), R7
	MOVD s0+32(FP), R3
	MOVD s1+40(FP), R4
	MOVD s2+48(FP), R5
	MOVD s3+56(FP), R6
	MOVD $8, R11

dimensions:
	ADD $256, R7, R8
	ADD $512, R7, R9
	ADD $768, R7, R10
	VLD1 (R7), [V0.S4, V1.S4]
	VLD1 (R8), [V2.S4, V3.S4]
	VLD1 (R9), [V4.S4, V5.S4]
	CBZ R6, setup
	VLD1 (R10), [V6.S4, V7.S4]

setup:
	MOVD R2, R12
	MOVD R0, R13
	MOVD R3, R14
	MOVD R4, R15
	MOVD R5, R16
	MOVD R6, R17

positions:
	VLD1 (R13), [V16.H8]
	// Go's assembler accepts the single-to-double forms of these opcodes.
	WORD $0x0e217a11 // FCVTL  V17.4S, V16.4H
	WORD $0x4e217a12 // FCVTL2 V18.4S, V16.8H
	ADD_WEIGHTED(R14, V0.S4, V1.S4)
	ADD_WEIGHTED(R15, V2.S4, V3.S4)
	ADD_WEIGHTED(R16, V4.S4, V5.S4)
	CBZ R6, next
	ADD_WEIGHTED(R17, V6.S4, V7.S4)

next:
	ADD R1, R13, R13
	SUBS $1, R12, R12
	BNE positions
	VST1 [V0.S4, V1.S4], (R7)
	VST1 [V2.S4, V3.S4], (R8)
	VST1 [V4.S4, V5.S4], (R9)
	CBZ R6, nextDimensions
	VST1 [V6.S4, V7.S4], (R10)

nextDimensions:
	ADD $16, R0, R0
	ADD $32, R7, R7
	SUBS $1, R11, R11
	BNE dimensions
	RET
