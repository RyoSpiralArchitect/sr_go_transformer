//go:build !purego

// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

#include "textflag.h"

// One accumulator lane per query head. Process dimensions in ascending order.
TEXT ·sevenKeyPage(SB), NOSPLIT, $0-40
    MOVD packed+0(FP), R0
    MOVD keys+8(FP), R1
    MOVD strideBytes+16(FP), R2
    MOVD rows+24(FP), R3
    MOVD sums+32(FP), R4
row:
    MOVD R0, R5
    MOVD R1, R6
    MOVD $16, R7
    VEOR V0.B16, V0.B16, V0.B16
dimensions:
    VLD1.P 8(R6), [V16.H4]
    WORD $0x0e217a11 // FCVTL V17.4S, V16.4H
    VLD1.P 64(R5), [V1.S4, V2.S4, V3.S4, V4.S4]
    VDUP V17.S[0], V18.S4
    VFMLA V18.S4, V1.S4, V0.S4
    VDUP V17.S[1], V18.S4
    VFMLA V18.S4, V2.S4, V0.S4
    VDUP V17.S[2], V18.S4
    VFMLA V18.S4, V3.S4, V0.S4
    VDUP V17.S[3], V18.S4
    VFMLA V18.S4, V4.S4, V0.S4
    SUBS $1, R7, R7
    BNE dimensions
    VST1.P [V0.S4], 16(R4)
    ADD R2, R1, R1
    SUBS $1, R3, R3
    BNE row
    RET
