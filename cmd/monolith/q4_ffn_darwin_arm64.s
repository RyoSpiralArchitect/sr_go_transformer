//go:build !purego

#include "textflag.h"

// The low 16 bits of float32(k) are zero for every signed nibble k.
// Indexing these two byte tables supplies bits 16..23 and 24..31.
DATA q4FloatBytes<>+0(SB)/8, $0xe0c0a08040008000
DATA q4FloatBytes<>+8(SB)/8, $0x80004080a0c0e000
DATA q4FloatBytes<>+16(SB)/8, $0x4040404040403f00
DATA q4FloatBytes<>+24(SB)/8, $0xbfc0c0c0c0c0c0c1
GLOBL q4FloatBytes<>(SB), RODATA|NOPTR, $32

// Expand eight packed bytes to sixteen high halfwords, low nibble first.
#define DECODE16(ptr, lo, hi) \
	VLD1.P 8(ptr), [V9.B8]; \
	VAND V6.B16, V9.B16, V10.B16; \
	VUSHR $4, V9.B16, V9.B16; \
	VZIP1 V9.B16, V10.B16, V10.B16; \
	VTBL V10.B16, [V7.B16], V11.B16; \
	VTBL V10.B16, [V8.B16], V12.B16; \
	VZIP1 V12.B16, V11.B16, lo; \
	VZIP2 V12.B16, V11.B16, hi

// Insert zero low halfwords and reuse both weights across the two inputs.
#define ACCUM4(zip, w0, w1, x0, x1) \
	zip w0, V5.H8, V17.H8; \
	zip w1, V5.H8, V18.H8; \
	VFMLA V17.S4, x0, V1.S4; \
	VFMLA V18.S4, x0, V2.S4; \
	VFMLA V17.S4, x1, V3.S4; \
	VFMLA V18.S4, x1, V4.S4

// ARM64 FADDP Vd.4S, Vn.4S, Vm.4S. Go 1.22 lacks this vector mnemonic.
#define FADDP4(d, n, m) WORD $(0x6e20d400 | ((m)<<16) | ((n)<<5) | (d))

TEXT ·dotQ4FFNPairNEON(SB), NOSPLIT, $0-160
	MOVD x0_base+0(FP), R0
	MOVD x1_base+24(FP), R1
	MOVD w0_base+48(FP), R2
	MOVD w1_base+72(FP), R3
	MOVD s0_base+96(FP), R4
	MOVD s1_base+120(FP), R5
	MOVD s0_len+104(FP), R6
	MOVD $q4FloatBytes<>(SB), R8
	VLD1 (R8), [V7.B16, V8.B16]
	VMOVI $15, V6.B16
	VEOR V5.B16, V5.B16, V5.B16
	VEOR V0.B16, V0.B16, V0.B16
	CBZ R6, done

block:
	VEOR V1.B16, V1.B16, V1.B16
	VEOR V2.B16, V2.B16, V2.B16
	VEOR V3.B16, V3.B16, V3.B16
	VEOR V4.B16, V4.B16, V4.B16
	MOVD $4, R7
lanes:
	DECODE16(R2, V13.B16, V14.B16)
	DECODE16(R3, V15.B16, V16.B16)
	VLD1.P 64(R0), [V24.S4, V25.S4, V26.S4, V27.S4]
	VLD1.P 64(R1), [V28.S4, V29.S4, V30.S4, V31.S4]
	ACCUM4(VZIP1, V13.H8, V15.H8, V24.S4, V28.S4)
	ACCUM4(VZIP2, V13.H8, V15.H8, V25.S4, V29.S4)
	ACCUM4(VZIP1, V14.H8, V16.H8, V26.S4, V30.S4)
	ACCUM4(VZIP2, V14.H8, V16.H8, V27.S4, V31.S4)
	SUB $1, R7
	CBNZ R7, lanes

	// The scalar kernel reduces (a+b)+(c+d) for each of the four dots.
	FADDP4(1, 1, 2)
	FADDP4(3, 3, 4)
	FADDP4(1, 1, 3)
	VLD1.P 4(R4), V9.S[0]
	VLD1.P 4(R5), V9.S[1]
	VZIP1 V9.D2, V9.D2, V9.D2
	VFMLA V9.S4, V1.S4, V0.S4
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

// One input feeds four output rows. Each accumulator keeps the scalar
// kernel's four lanes through the full block before applying its row scale.
#define ACCUMROW(lo, hi, acc) \
	VZIP1 lo, V5.H8, V17.H8; \
	VZIP2 lo, V5.H8, V18.H8; \
	VZIP1 hi, V5.H8, V19.H8; \
	VZIP2 hi, V5.H8, V20.H8; \
	VFMLA V17.S4, V24.S4, acc; \
	VFMLA V18.S4, V25.S4, acc; \
	VFMLA V19.S4, V26.S4, acc; \
	VFMLA V20.S4, V27.S4, acc

TEXT ·dotQ4FFNQuadNEON(SB), NOSPLIT, $0-88
	MOVD x_base+0(FP), R0
	MOVD x_len+8(FP), R10
	LSR $6, R10, R10             // blocks per row
	MOVD packed_base+24(FP), R1
	LSL $5, R10, R11             // packed row stride in bytes
	ADD R11, R1, R2
	ADD R11, R2, R3
	ADD R11, R3, R4
	MOVD scales_base+48(FP), R5
	LSL $2, R10, R11             // scale row stride in bytes
	ADD R11, R5, R6
	ADD R11, R6, R7
	ADD R11, R7, R8
	MOVD $q4FloatBytes<>(SB), R11
	VLD1 (R11), [V7.B16, V8.B16]
	VMOVI $15, V6.B16
	VEOR V5.B16, V5.B16, V5.B16
	VEOR V0.B16, V0.B16, V0.B16
	CBZ R10, quadDone

quadBlock:
	VEOR V1.B16, V1.B16, V1.B16
	VEOR V2.B16, V2.B16, V2.B16
	VEOR V3.B16, V3.B16, V3.B16
	VEOR V4.B16, V4.B16, V4.B16
	MOVD $4, R9
quadLanes:
	VLD1.P 64(R0), [V24.S4, V25.S4, V26.S4, V27.S4]
	DECODE16(R1, V13.B16, V14.B16)
	ACCUMROW(V13.H8, V14.H8, V1.S4)
	DECODE16(R2, V13.B16, V14.B16)
	ACCUMROW(V13.H8, V14.H8, V2.S4)
	DECODE16(R3, V13.B16, V14.B16)
	ACCUMROW(V13.H8, V14.H8, V3.S4)
	DECODE16(R4, V13.B16, V14.B16)
	ACCUMROW(V13.H8, V14.H8, V4.S4)
	SUB $1, R9
	CBNZ R9, quadLanes

	FADDP4(1, 1, 2)
	FADDP4(3, 3, 4)
	FADDP4(1, 1, 3)
	VLD1.P 4(R5), V9.S[0]
	VLD1.P 4(R6), V9.S[1]
	VLD1.P 4(R7), V9.S[2]
	VLD1.P 4(R8), V9.S[3]
	VFMLA V9.S4, V1.S4, V0.S4
	SUB $1, R10
	CBNZ R10, quadBlock

quadDone:
	VMOV V0.S[0], R11
	MOVW R11, a+72(FP)
	VMOV V0.S[1], R11
	MOVW R11, b+76(FP)
	VMOV V0.S[2], R11
	MOVW R11, c+80(FP)
	VMOV V0.S[3], R11
	MOVW R11, d+84(FP)
	RET

// All signed Q4 values, including -8, have a zero low byte in binary16.
// Lookup the high byte and widen exactly before doing any arithmetic.
DATA q4HalfHigh<>+0(SB)/8, $0x4746454442403c00
DATA q4HalfHigh<>+8(SB)/8, $0xbcc0c2c4c5c6c7c8
GLOBL q4HalfHigh<>(SB), RODATA|NOPTR, $16

// First sixteen nibbles in V14, next sixteen in keep.
#define UNPACK32(ptr, keep) \
	VLD1.P 16(ptr), [keep]; \
	VAND V6.B16, keep, V13.B16; \
	VUSHR $4, keep, keep; \
	VZIP1 keep, V13.B16, V14.B16; \
	VZIP2 keep, V13.B16, keep

// FCVTL and FCVTL2 expand each half of a vector to four FP32 values.
#define WIDEN_LOW(d, n)  WORD $(0x0e217800 | ((n)<<5) | (d))
#define WIDEN_HIGH(d, n) WORD $(0x4e217800 | ((n)<<5) | (d))

#define ACCUM4X2(idx, a, b) \
	VTBL idx, [V7.B16], V13.B16; \
	VZIP1 V13.B16, V5.B16, V17.B16; \
	VZIP2 V13.B16, V5.B16, V18.B16; \
	WIDEN_LOW(19, 17); \
	WIDEN_HIGH(20, 17); \
	WIDEN_LOW(17, 18); \
	WIDEN_HIGH(18, 18); \
	VFMLA V19.S4, V24.S4, a; \
	VFMLA V19.S4, V28.S4, b; \
	VFMLA V20.S4, V25.S4, a; \
	VFMLA V20.S4, V29.S4, b; \
	VFMLA V17.S4, V26.S4, a; \
	VFMLA V17.S4, V30.S4, b; \
	VFMLA V18.S4, V27.S4, a; \
	VFMLA V18.S4, V31.S4, b

TEXT ·dotQ4FFNFourNEON(SB), NOSPLIT, $0-112
	MOVD x0_base+0(FP), R0
	MOVD x1_base+24(FP), R1
	MOVD x0_len+8(FP), R10
	LSR $6, R10, R10
	MOVD packed_base+48(FP), R2
	LSL $5, R10, R11
	ADD R11, R2, R3
	ADD R11, R3, R4
	ADD R11, R4, R5
	MOVD scales_base+72(FP), R6
	LSL $2, R10, R11
	ADD R11, R6, R7
	ADD R11, R7, R8
	ADD R11, R8, R9
	MOVD $q4HalfHigh<>(SB), R11
	VLD1 (R11), [V7.B16]
	VMOVI $15, V6.B16
	VEOR V5.B16, V5.B16, V5.B16
	VEOR V0.B16, V0.B16, V0.B16
	VEOR V23.B16, V23.B16, V23.B16
	CBZ R10, fourFFNDone

fourFFNBlock:
	VEOR V1.B16, V1.B16, V1.B16
	VEOR V2.B16, V2.B16, V2.B16
	VEOR V3.B16, V3.B16, V3.B16
	VEOR V4.B16, V4.B16, V4.B16
	VEOR V15.B16, V15.B16, V15.B16
	VEOR V16.B16, V16.B16, V16.B16
	VEOR V21.B16, V21.B16, V21.B16
	VEOR V22.B16, V22.B16, V22.B16
	MOVD $2, R12
fourFFNLanes:
	VLD1.P 64(R0), [V24.S4, V25.S4, V26.S4, V27.S4]
	VLD1.P 64(R1), [V28.S4, V29.S4, V30.S4, V31.S4]
	UNPACK32(R2, V9.B16)
	ACCUM4X2(V14.B16, V1.S4, V15.S4)
	UNPACK32(R3, V10.B16)
	ACCUM4X2(V14.B16, V2.S4, V16.S4)
	UNPACK32(R4, V11.B16)
	ACCUM4X2(V14.B16, V3.S4, V21.S4)
	UNPACK32(R5, V12.B16)
	ACCUM4X2(V14.B16, V4.S4, V22.S4)
	VLD1.P 64(R0), [V24.S4, V25.S4, V26.S4, V27.S4]
	VLD1.P 64(R1), [V28.S4, V29.S4, V30.S4, V31.S4]
	ACCUM4X2(V9.B16, V1.S4, V15.S4)
	ACCUM4X2(V10.B16, V2.S4, V16.S4)
	ACCUM4X2(V11.B16, V3.S4, V21.S4)
	ACCUM4X2(V12.B16, V4.S4, V22.S4)
	SUB $1, R12
	CBNZ R12, fourFFNLanes

	FADDP4(1, 1, 2)
	FADDP4(3, 3, 4)
	FADDP4(1, 1, 3)
	FADDP4(15, 15, 16)
	FADDP4(21, 21, 22)
	FADDP4(15, 15, 21)
	VLD1.P 4(R6), V9.S[0]
	VLD1.P 4(R7), V9.S[1]
	VLD1.P 4(R8), V9.S[2]
	VLD1.P 4(R9), V9.S[3]
	VFMLA V9.S4, V1.S4, V0.S4
	VFMLA V9.S4, V15.S4, V23.S4
	SUB $1, R10
	CBNZ R10, fourFFNBlock

fourFFNDone:
	MOVD y0+96(FP), R11
	MOVD y1+104(FP), R12
	VST1 [V0.S4], (R11)
	VST1 [V23.S4], (R12)
	RET

// Load eight activations once and update both output channels in the
// same four-lane FP32 order as the scalar loop.
#define PROMPT_ROW(ptr, a, b) \
	VLD1.P 32(ptr), [V11.S4, V12.S4]; \
	VFMLA V13.S4, V11.S4, a; \
	VFMLA V19.S4, V11.S4, b; \
	VFMLA V9.S4, V12.S4, a; \
	VFMLA V10.S4, V12.S4, b

// Each column of eight accumulators shares one decoded weight vector.
// Consume the upper halves before overwriting V13 and V19.
#define PROMPT_EIGHT(w0, w1) \
	VZIP2 w0, V5.H8, V9.H8; \
	VZIP2 w1, V5.H8, V10.H8; \
	VZIP1 w0, V5.H8, V13.H8; \
	VZIP1 w1, V5.H8, V19.H8; \
	PROMPT_ROW(R0, V1.S4, V24.S4); \
	PROMPT_ROW(R1, V2.S4, V25.S4); \
	PROMPT_ROW(R2, V3.S4, V26.S4); \
	PROMPT_ROW(R3, V4.S4, V27.S4); \
	PROMPT_ROW(R4, V15.S4, V28.S4); \
	PROMPT_ROW(R5, V16.S4, V29.S4); \
	PROMPT_ROW(R6, V21.S4, V30.S4); \
	PROMPT_ROW(R7, V22.S4, V31.S4)

TEXT ·dotQ4PromptNEON(SB), NOSPLIT, $0-104
	MOVD x_base+0(FP), R0
	MOVD x_len+8(FP), R12
	LSR $9, R12, R12  // blocks per input row
	LSL $8, R12, R13
	ADD R13, R0, R1
	ADD R13, R1, R2
	ADD R13, R2, R3
	ADD R13, R3, R4
	ADD R13, R4, R5
	ADD R13, R5, R6
	ADD R13, R6, R7
	MOVD packed_base+24(FP), R8
	LSL $5, R12, R13
	ADD R13, R8, R9
	MOVD scales_base+48(FP), R10
	LSL $2, R12, R13
	ADD R13, R10, R11
	MOVD $q4FloatBytes<>(SB), R13
	VLD1 (R13), [V7.B16, V8.B16]
	VMOVI $15, V6.B16
	VEOR V5.B16, V5.B16, V5.B16
	VEOR V0.B16, V0.B16, V0.B16
	VEOR V23.B16, V23.B16, V23.B16
	VEOR V17.B16, V17.B16, V17.B16
	VEOR V18.B16, V18.B16, V18.B16
	CBZ R12, promptDone

promptBlock:
	VEOR V1.B16, V1.B16, V1.B16
	VEOR V2.B16, V2.B16, V2.B16
	VEOR V3.B16, V3.B16, V3.B16
	VEOR V4.B16, V4.B16, V4.B16
	VEOR V15.B16, V15.B16, V15.B16
	VEOR V16.B16, V16.B16, V16.B16
	VEOR V21.B16, V21.B16, V21.B16
	VEOR V22.B16, V22.B16, V22.B16
	VEOR V24.B16, V24.B16, V24.B16
	VEOR V25.B16, V25.B16, V25.B16
	VEOR V26.B16, V26.B16, V26.B16
	VEOR V27.B16, V27.B16, V27.B16
	VEOR V28.B16, V28.B16, V28.B16
	VEOR V29.B16, V29.B16, V29.B16
	VEOR V30.B16, V30.B16, V30.B16
	VEOR V31.B16, V31.B16, V31.B16
	MOVD $4, R13
promptLanes:
	DECODE16(R8, V13.B16, V14.B16)
	DECODE16(R9, V19.B16, V20.B16)
	PROMPT_EIGHT(V13.H8, V19.H8)
	PROMPT_EIGHT(V14.H8, V20.H8)
	SUB $1, R13
	CBNZ R13, promptLanes

	// Pairwise reductions give (a+b)+(c+d) for each row and channel.
	FADDP4(1, 1, 2)
	FADDP4(3, 3, 4)
	FADDP4(15, 15, 16)
	FADDP4(21, 21, 22)
	FADDP4(24, 24, 25)
	FADDP4(26, 26, 27)
	FADDP4(28, 28, 29)
	FADDP4(30, 30, 31)
	FADDP4(1, 1, 3)
	FADDP4(15, 15, 21)
	FADDP4(24, 24, 26)
	FADDP4(28, 28, 30)
	VLD1R.P 4(R10), [V9.S4]
	VLD1R.P 4(R11), [V10.S4]
	VFMLA V9.S4, V1.S4, V0.S4
	VFMLA V9.S4, V15.S4, V23.S4
	VFMLA V10.S4, V24.S4, V17.S4
	VFMLA V10.S4, V28.S4, V18.S4
	SUB $1, R12
	CBNZ R12, promptBlock

promptDone:
	MOVD y_base+72(FP), R13
	MOVD out+96(FP), R14
	LSL $2, R14, R14
	VZIP1 V17.S4, V0.S4, V9.S4
	VZIP2 V17.S4, V0.S4, V10.S4
	VZIP1 V18.S4, V23.S4, V11.S4
	VZIP2 V18.S4, V23.S4, V12.S4
	VST1.P V9.D[0], (R13)(R14)
	VST1.P V9.D[1], (R13)(R14)
	VST1.P V10.D[0], (R13)(R14)
	VST1.P V10.D[1], (R13)(R14)
	VST1.P V11.D[0], (R13)(R14)
	VST1.P V11.D[1], (R13)(R14)
	VST1.P V12.D[0], (R13)(R14)
	VST1 V12.D[1], (R13)
	RET
