//go:build !purego && !amd64.v3

// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

import "os"

func init() {
	if os.Getenv("MONOLITH_Q8_HEAD_AVX2") == "pair" && q4HasAVX2() {
		q8NativeHead = linearQ8HeadPairAVX2
	}
}

// Keep the ordinary single-request path. A pair shares each converted
// weight, with one four-accumulator reduction per 128-bit half.
func linearQ8HeadPairAVX2(e *kernelExecutor, y, x []float32, head *Param, rows int) {
	if rows != 2 || head.Cols != 3072 || head.Rows != 128256 || e == nil || e.workers != 4 {
		linearQ8Into(e, y, x, head, rows)
		return
	}
	const width = 3072
	const blocks = width / q8Block
	x0, x1 := (*[width]float32)(x), (*[width]float32)(x[width:])
	out := head.Rows
	e.parallel(out/32, 2*width*out, func(lo, hi int) {
		for o := lo * 32; o < hi*32; o += 4 {
			dotQ8HeadPairAVX2(x0, x1, (*[4 * width]int8)(head.Q8.Values[o*width:]), (*[4 * blocks]float32)(head.Q8.Scales[o*blocks:]), (*[4]float32)(y[o:]), (*[4]float32)(y[out+o:]))
		}
	})
}

//go:noescape
func dotQ8HeadPairAVX2(x0, x1 *[3072]float32, values *[4 * 3072]int8, scales *[4 * 48]float32, y0, y1 *[4]float32)
