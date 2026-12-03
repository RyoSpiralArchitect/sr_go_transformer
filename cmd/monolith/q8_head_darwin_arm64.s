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

// Each expanded weight feeds both input rows. Interleave the two independent
// output-channel accumulators; both sets of activation vectors stay in registers
// across both pairs of output channels.
#define Q8_ACC_PAIR(a,b,c,d) \
	VFMLA V8.S4, V24.S4, a;  VFMLA V12.S4, V24.S4, b; \
	VFMLA V8.S4, V28.S4, c;  VFMLA V12.S4, V28.S4, d; \
	VFMLA V9.S4, V25.S4, a;  VFMLA V13.S4, V25.S4, b; \
	VFMLA V9.S4, V29.S4, c;  VFMLA V13.S4, V29.S4, d; \
	VFMLA V10.S4, V26.S4, a; VFMLA V14.S4, V26.S4, b; \
	VFMLA V10.S4, V30.S4, c; VFMLA V14.S4, V30.S4, d; \
	VFMLA V11.S4, V27.S4, a; VFMLA V15.S4, V27.S4, b; \
	VFMLA V11.S4, V31.S4, c; VFMLA V15.S4, V31.S4, d

TEXT ·dotQ8HeadFourNEON(SB), NOSPLIT, $0-112
	MOVD x0_base+0(FP), R0
	MOVD x1_base+24(FP), R1
	MOVD x0_len+8(FP), R11
	MOVD weights_base+48(FP), R2
	ADD R11, R2, R3
	ADD R11, R3, R4
	ADD R11, R4, R5
	LSR $6, R11, R10
	LSL $2, R10, R11
	MOVD scales_base+72(FP), R6
	ADD R11, R6, R7
	ADD R11, R7, R8
	ADD R11, R8, R9
	VEOR V0.B16, V0.B16, V0.B16
	VEOR V23.B16, V23.B16, V23.B16
	CBZ R10, headFourDone

headFourBlock:
	VEOR V1.B16, V1.B16, V1.B16
	VEOR V2.B16, V2.B16, V2.B16
	VEOR V3.B16, V3.B16, V3.B16
	VEOR V4.B16, V4.B16, V4.B16
	VEOR V16.B16, V16.B16, V16.B16
	VEOR V17.B16, V17.B16, V17.B16
	VEOR V18.B16, V18.B16, V18.B16
	VEOR V19.B16, V19.B16, V19.B16
	MOVD $4, R12
headFourLanes:
	VLD1.P 64(R0), [V24.S4, V25.S4, V26.S4, V27.S4]
	VLD1.P 64(R1), [V28.S4, V29.S4, V30.S4, V31.S4]
	EXPAND16(R2,8,9,10,11)
	EXPAND16(R3,12,13,14,15)
	Q8_ACC_PAIR(V1.S4,V2.S4,V16.S4,V17.S4)
	EXPAND16(R4,8,9,10,11)
	EXPAND16(R5,12,13,14,15)
	Q8_ACC_PAIR(V3.S4,V4.S4,V18.S4,V19.S4)
	SUB $1, R12
	CBNZ R12, headFourLanes

	// Reduce (a+b)+(c+d) per channel, then accumulate its scaled block.
	FADDP4(1,1,2)
	FADDP4(3,3,4)
	FADDP4(1,1,3)
	FADDP4(16,16,17)
	FADDP4(18,18,19)
	FADDP4(16,16,18)
	VLD1.P 4(R6), V5.S[0]
	VLD1.P 4(R7), V5.S[1]
	VLD1.P 4(R8), V5.S[2]
	VLD1.P 4(R9), V5.S[3]
	VFMLA V5.S4, V1.S4, V0.S4
	VFMLA V5.S4, V16.S4, V23.S4
	SUB $1, R10
	CBNZ R10, headFourBlock

headFourDone:
	MOVD y0+96(FP), R11
	MOVD y1+104(FP), R12
	VST1 [V0.S4], (R11)
	VST1 [V23.S4], (R12)
	RET

// Every signed byte is exact in FP16. Convert eight halfwords at a time,
// then widen their low and high halves to FP32 in the original column order.
// SCVTF Vd.8H, Vn.8H requires FEAT_FP16; FCVTL/FCVTL2 widen to Vd.4S.
#define SCVTF8H(d,n) WORD $(0x4e79d800 | ((n)<<5) | (d))
#define FCVTL4S(d,n) WORD $(0x0e217800 | ((n)<<5) | (d))
#define FCVTL24S(d,n) WORD $(0x4e217800 | ((n)<<5) | (d))

#define EXPAND16HALF(ptr,a,b,c,d) \
	VLD1.P 16(ptr), [V5.B16]; \
	SXTL8(6,5); SXTL28(7,5); \
	SCVTF8H(6,6); SCVTF8H(7,7); \
	FCVTL4S(a,6); FCVTL24S(b,6); FCVTL4S(c,7); FCVTL24S(d,7)

TEXT ·dotQ8HeadSingleFourHalfNEON(SB), NOSPLIT, $0-80
	MOVD x_base+0(FP), R0
	MOVD x_len+8(FP), R11
	MOVD weights_base+24(FP), R2
	ADD R11, R2, R3
	ADD R11, R3, R4
	ADD R11, R4, R5
	LSR $6, R11, R10
	LSL $2, R10, R11
	MOVD scales_base+48(FP), R6
	ADD R11, R6, R7
	ADD R11, R7, R8
	ADD R11, R8, R9
	VEOR V0.B16, V0.B16, V0.B16
	CBZ R10, singleFourDone

singleFourBlock:
	VEOR V1.B16, V1.B16, V1.B16
	VEOR V2.B16, V2.B16, V2.B16
	VEOR V3.B16, V3.B16, V3.B16
	VEOR V4.B16, V4.B16, V4.B16
	MOVD $4, R12
singleFourLanes:
	VLD1.P 64(R0), [V24.S4, V25.S4, V26.S4, V27.S4]
	EXPAND16HALF(R2,8,9,10,11)
	EXPAND16HALF(R3,12,13,14,15)
	EXPAND16HALF(R4,16,17,18,19)
	EXPAND16HALF(R5,20,21,22,23)
	VFMLA V8.S4,  V24.S4, V1.S4
	VFMLA V12.S4, V24.S4, V2.S4
	VFMLA V16.S4, V24.S4, V3.S4
	VFMLA V20.S4, V24.S4, V4.S4
	VFMLA V9.S4,  V25.S4, V1.S4
	VFMLA V13.S4, V25.S4, V2.S4
	VFMLA V17.S4, V25.S4, V3.S4
	VFMLA V21.S4, V25.S4, V4.S4
	VFMLA V10.S4, V26.S4, V1.S4
	VFMLA V14.S4, V26.S4, V2.S4
	VFMLA V18.S4, V26.S4, V3.S4
	VFMLA V22.S4, V26.S4, V4.S4
	VFMLA V11.S4, V27.S4, V1.S4
	VFMLA V15.S4, V27.S4, V2.S4
	VFMLA V19.S4, V27.S4, V3.S4
	VFMLA V23.S4, V27.S4, V4.S4
	SUB $1, R12
	CBNZ R12, singleFourLanes

	FADDP4(1,1,2)
	FADDP4(3,3,4)
	FADDP4(1,1,3)
	VLD1.P 4(R6), V5.S[0]
	VLD1.P 4(R7), V5.S[1]
	VLD1.P 4(R8), V5.S[2]
	VLD1.P 4(R9), V5.S[3]
	VFMLA V5.S4, V1.S4, V0.S4
	SUB $1, R10
	CBNZ R10, singleFourBlock

singleFourDone:
	MOVD y+72(FP), R11
	VST1 [V0.S4], (R11)
	RET
