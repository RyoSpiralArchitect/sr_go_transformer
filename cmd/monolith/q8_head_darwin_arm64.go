//go:build !purego

// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

import "syscall"

// A globally noncontracting build uses Go. Per-site FMA diagnostics require purego.
var arm64FusedMulAdd = arm64MulAdd(1+0x1p-23, 1-0x1p-23, -1) != 0

var arm64HeadFP16 bool

func init() {
	if arm64FusedMulAdd {
		feature, err := syscall.SysctlUint32("hw.optional.arm.FEAT_FP16")
		arm64HeadFP16 = err == nil && feature == 1
		q8NativeHead = linearQ8HeadNEON
	}
}

//go:noinline
func arm64MulAdd(a, b, c float32) float32 { return a*b + c }

// The specialized native loops require complete 32-output worker tiles.
func q8HeadLlamaTile(e *kernelExecutor, head *Param, rows int) bool {
	return (rows == 2 || rows == 1 && arm64HeadFP16) && e != nil && e.workers == 4 &&
		head.Rows == 128256 && head.Cols == 3072
}

func linearQ8HeadNEON(e *kernelExecutor, y, x []float32, head *Param, rows int) {
	llamaTile := q8HeadLlamaTile(e, head, rows)
	in, out := head.Cols, head.Rows
	groups := in / q8Block
	x0 := x[:in]
	var x1 []float32
	if rows == 2 {
		x1 = x[in : 2*in]
	}
	e.parallel((out+31)/32, rows*in*out, func(lo, hi int) {
		if llamaTile {
			if x1 == nil {
				for o, end := lo*32, hi*32; o < end; o += 4 {
					weights := head.Q8.Values[o*in : (o+4)*in]
					scales := head.Q8.Scales[o*groups : (o+4)*groups]
					dotQ8HeadSingleFourHalfNEON(x0, weights, scales, (*[4]float32)(y[o:]))
				}
				return
			}
			for o, end := lo*32, hi*32; o < end; o += 4 {
				weights := head.Q8.Values[o*in : (o+4)*in]
				scales := head.Q8.Scales[o*groups : (o+4)*groups]
				dotQ8HeadFourNEON(x0, x1, weights, scales,
					(*[4]float32)(y[o:]), (*[4]float32)(y[out+o:]))
			}
			return
		}
		for o, end := lo*32, min(hi*32, out); o < end; o += 2 {
			// An odd final channel pairs with itself. Both stores stay in this tile.
			p := min(o+1, end-1)
			w0, w1 := head.Q8.Values[o*in:(o+1)*in], head.Q8.Values[p*in:(p+1)*in]
			s0, s1 := head.Q8.Scales[o*groups:(o+1)*groups], head.Q8.Scales[p*groups:(p+1)*groups]
			a, b, c, d := dotQ8HeadNEON(x0, x1, w0, w1, s0, s1)
			y[o], y[p] = a, b
			if x1 != nil {
				y[out+o], y[out+p] = c, d
			}
		}
	})
}

// x0 covers whole 64-value blocks. An empty x1 selects one input row.
// Each output channel has its own contiguous weights and block scales.
//
//go:noescape
func dotQ8HeadNEON(x0, x1 []float32, w0, w1 []int8, s0, s1 []float32) (a00, a01, a10, a11 float32)

// Both inputs cover whole 64-element blocks. Four output rows are contiguous
// in weights and scales. Each destination receives its own four logits.
//
//go:noescape
func dotQ8HeadFourNEON(x0, x1 []float32, weights []int8, scales []float32, y0, y1 *[4]float32)

// Requires FEAT_FP16. Only signed-byte weights pass through FP16;
// input activations, products, accumulators and scales stay FP32.
//
//go:noescape
func dotQ8HeadSingleFourHalfNEON(x []float32, weights []int8, scales []float32, y *[4]float32)
