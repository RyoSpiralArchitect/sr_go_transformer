//go:build !purego

// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

#include "textflag.h"

// Four keys each supply four consecutive FP16 dimensions. Zip first in
// pairs, then across pairs, leaving each dimension in a separate half.
// Each output lane follows one key position throughout the dot product.
#define TRANSPOSE_KEYS(p0, p1, p2, p3) \
	VLD1.P 8(p0), [V6.H4]; \
	VLD1.P 8(p1), [V7.H4]; \
	VLD1.P 8(p2), [V8.H4]; \
	VLD1.P 8(p3), [V9.H4]; \
	VZIP1 V7.H8, V6.H8, V10.H8; \
	VZIP1 V9.H8, V8.H8, V11.H8; \
	VZIP1 V11.S4, V10.S4, V12.S4; \
	VZIP2 V11.S4, V10.S4, V13.S4

// FCVTL, FCVTL2 and FMLA Vd.4S, Vn.4S, Vm.S[i].
#define KEYS_LO(d, n) WORD $(0x0e217800 | ((n)<<5) | (d))
#define KEYS_HI(d, n) WORD $(0x4e217800 | ((n)<<5) | (d))
// The Go 1.22 assembler has no VFMUL mnemonic.
#define SCALE_DOTS(d) WORD $(0x6e20dc00 | (27<<16) | ((d)<<5) | (d))
#define QUERY_LANE(d, n, m, i) WORD $(0x4f801000 | ((m)<<16) | (((i)&1)<<21) | (((i)&2)<<10) | ((n)<<5) | (d))
#define QUERY_HEADS(k0, k1, lane) \
	QUERY_LANE(0, k0, 24, lane); \
	QUERY_LANE(1, k1, 24, lane); \
	QUERY_LANE(2, k0, 25, lane); \
	QUERY_LANE(3, k1, 25, lane); \
	QUERY_LANE(4, k0, 26, lane); \
	QUERY_LANE(5, k1, 26, lane)

// Process complete groups of eight keys and leave the tail to Go.
// q has three adjacent 128-wide heads. The three scores are disjoint.
TEXT ·attentionThreeKeyPageNEON(SB), NOSPLIT, $0-60
	MOVD keys+0(FP), R0
	MOVD strideBytes+8(FP), R1
	MOVD rows+16(FP), R2
	MOVD q+24(FP), R3
	MOVD s0+32(FP), R4
	MOVD s1+40(FP), R5
	MOVD s2+48(FP), R6
	MOVD $scale+56(FP), R7
	VLD1R (R7), [V27.S4]
	LSR $3, R2, R2
	CBZ R2, finish

keys:
	MOVD R0, R7
	ADD R1, R7, R8
	ADD R1, R8, R9
	ADD R1, R9, R10
	ADD R1, R10, R11
	ADD R1, R11, R12
	ADD R1, R12, R13
	ADD R1, R13, R14
	ADD R1, R14, R0
	MOVD R3, R15
	ADD $512, R3, R16
	ADD $1024, R3, R17
	VEOR V0.B16, V0.B16, V0.B16
	VEOR V1.B16, V1.B16, V1.B16
	VEOR V2.B16, V2.B16, V2.B16
	VEOR V3.B16, V3.B16, V3.B16
	VEOR V4.B16, V4.B16, V4.B16
	VEOR V5.B16, V5.B16, V5.B16
	MOVD $32, R19

dimensions:
	VLD1.P 16(R15), [V24.S4]
	VLD1.P 16(R16), [V25.S4]
	VLD1.P 16(R17), [V26.S4]
	TRANSPOSE_KEYS(R7, R8, R9, R10)
	KEYS_LO(16, 12)
	KEYS_HI(17, 12)
	KEYS_LO(18, 13)
	KEYS_HI(19, 13)
	TRANSPOSE_KEYS(R11, R12, R13, R14)
	KEYS_LO(20, 12)
	KEYS_HI(21, 12)
	KEYS_LO(22, 13)
	KEYS_HI(23, 13)
	QUERY_HEADS(16, 20, 0)
	QUERY_HEADS(17, 21, 1)
	QUERY_HEADS(18, 22, 2)
	QUERY_HEADS(19, 23, 3)
	SUB $1, R19
	CBNZ R19, dimensions

	SCALE_DOTS(0)
	SCALE_DOTS(1)
	SCALE_DOTS(2)
	SCALE_DOTS(3)
	SCALE_DOTS(4)
	SCALE_DOTS(5)
	VST1.P [V0.S4, V1.S4], 32(R4)
	VST1.P [V2.S4, V3.S4], 32(R5)
	VST1.P [V4.S4, V5.S4], 32(R6)
	SUB $1, R2
	CBNZ R2, keys
finish:
	RET
