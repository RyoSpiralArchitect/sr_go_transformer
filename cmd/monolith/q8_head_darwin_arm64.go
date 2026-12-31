//go:build !purego

// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

// A globally noncontracting build uses Go. Per-site FMA diagnostics require purego.
var arm64FusedMulAdd = arm64MulAdd(1+0x1p-23, 1-0x1p-23, -1) != 0

func init() {
	if arm64FusedMulAdd {
		q8NativeHead = linearQ8HeadNEON
		q8MixedHead = linearQ8MixedHeadNEON
	}
}

//go:noinline
func arm64MulAdd(a, b, c float32) float32 { return a*b + c }

// Four-output tiles are selected for the measured Llama and Qwen head shapes.
func q8HeadOutputsPerDot(e *kernelExecutor, head *Param, rows int) int {
	if e != nil && e.workers == 4 {
		if rows == 2 && head.Rows == 128256 && head.Cols == 3072 ||
			rows == 1 && head.Rows == 151936 && head.Cols == 896 {
			return 4
		}
	}
	return 2
}

func linearQ8HeadNEON(e *kernelExecutor, y, x []float32, head *Param, rows int) {
	linearQ8TiledHeadNEON(e, y, x, head, rows, q8HeadOutputsPerDot(e, head, rows))
}

func linearQ8MixedHeadNEON(e *kernelExecutor, y, x []float32, head *Param, rows int) {
	linearQ8TiledHeadNEON(e, y, x, head, rows, 4)
}

func linearQ8TiledHeadNEON(e *kernelExecutor, y, x []float32, head *Param, rows, outputsPerDot int) {
	in, out := head.Cols, head.Rows
	groups := in / q8Block
	x0 := x[:in]
	var x1 []float32
	if rows == 2 {
		x1 = x[in : 2*in]
	}
	e.parallel((out+31)/32, rows*in*out, func(lo, hi int) {
		if outputsPerDot == 4 {
			if x1 == nil {
				for o, end := lo*32, hi*32; o < end; o += 4 {
					dotQ8HeadSingleFourNEON(x0, head.Q8.Values[o*in:(o+4)*in],
						head.Q8.Scales[o*groups:(o+4)*groups], (*[4]float32)(y[o:]))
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

// x covers complete 64-value blocks. Weights and scales contain four
// consecutive vocabulary rows. The destination receives four logits.
//
//go:noescape
func dotQ8HeadSingleFourNEON(x []float32, weights []int8, scales []float32, y *[4]float32)
