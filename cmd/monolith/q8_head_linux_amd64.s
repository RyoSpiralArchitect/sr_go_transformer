//go:build !purego && !amd64.v3

// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

#include "textflag.h"

// Four signed bytes are replicated across both halves of a YMM register.
// Keep the multiply separate from the add, as in the v1/v2 portable code.
#define Q8ACC(offset, dest) \
	VPBROADCASTD offset(CX), X1; \
	VPMOVSXBD X1, Y1; \
	VCVTDQ2PS Y1, Y1; \
	VMULPS Y1, Y0, Y1; \
	VADDPS Y1, dest, dest

TEXT ·dotQ8HeadPairAVX2(SB), NOSPLIT, $0-48
	MOVQ x0+0(FP), AX
	MOVQ x1+8(FP), BX
	MOVQ values+16(FP), CX
	MOVQ scales+24(FP), DX
	VXORPS Y8, Y8, Y8
	MOVL $48, R9
block:
	VXORPS Y4, Y4, Y4
	VXORPS Y5, Y5, Y5
	VXORPS Y6, Y6, Y6
	VXORPS Y7, Y7, Y7
	MOVL $16, R8
group:
	VMOVUPS (AX), X0
	VINSERTF128 $1, (BX), Y0, Y0
	Q8ACC(0, Y4)
	Q8ACC(3072, Y5)
	Q8ACC(6144, Y6)
	Q8ACC(9216, Y7)
	ADDQ $16, AX
	ADDQ $16, BX
	ADDQ $4, CX
	DECL R8
	JNZ group

	// Each row reduces (a+b)+(c+d) before the scale for this block.
	VHADDPS Y5, Y4, Y0
	VHADDPS Y7, Y6, Y2
	VHADDPS Y2, Y0, Y0
	VMOVSS (DX), X1
	VINSERTPS $0x10, 192(DX), X1, X1
	VINSERTPS $0x20, 384(DX), X1, X1
	VINSERTPS $0x30, 576(DX), X1, X1
	VINSERTF128 $1, X1, Y1, Y1
	VMULPS Y1, Y0, Y0
	VADDPS Y0, Y8, Y8
	ADDQ $4, DX
	DECL R9
	JNZ block

	MOVQ y0+32(FP), AX
	MOVQ y1+40(FP), BX
	VMOVUPS X8, (AX)
	VEXTRACTF128 $1, Y8, (BX)
	VZEROUPPER
	RET
