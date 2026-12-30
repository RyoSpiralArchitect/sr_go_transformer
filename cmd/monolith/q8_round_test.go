// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"math"
	"runtime"
	"testing"
)

// Preserve the old single-row oracle on amd64. The frozen four-row code
// can contract the inner products differently at GOAMD64=v3 and above.
func q8ExpectedInto(e *kernelExecutor, y, x []float32, w *Param, rows int) {
	if runtime.GOARCH != "amd64" {
		baselineLinearQ8Into(e, y, x, w, rows)
		return
	}
	for row := 0; row < rows; row++ {
		baselineLinearQ8Into(e, y[row*w.Rows:(row+1)*w.Rows], x[row*w.Cols:(row+1)*w.Cols], w, 1)
	}
}

func TestQ8UnscaledProductRounding(t *testing.T) {
	// 3*(1+2^-23) is exactly between two float32 values near three.
	// Fusing the subtraction gives 3*2^-23. Rounding first gives 4*2^-23.
	for _, cols := range []int{2, 8, 64, 66, 128} {
		w := newInferenceParamFormat("output", 33, cols, true, "q8")
		lo, hi := 0, 4
		if cols%64 == 2 {
			lo, hi = cols-2, cols-1
		}
		for o := 0; o < w.Rows; o++ {
			w.Q8.Values[o*cols+lo], w.Q8.Values[o*cols+hi] = 1, 3
		}
		for i := range w.Q8.Scales {
			w.Q8.Scales[i] = 1
		}
		for _, rows := range []int{1, 2, 3, 4, 5, 7, 9} {
			x := make([]float32, rows*cols)
			for r := 0; r < rows; r++ {
				x[r*cols+lo], x[r*cols+hi] = -3, 1+0x1p-23
				if r%2 == 1 {
					x[r*cols+lo] *= -1
					x[r*cols+hi] *= -1
				}
			}
			want := make([]float32, w.Rows*rows)
			got := make([]float32, len(want))
			for r := 0; r < rows; r++ {
				baselineLinearQ8Into(nil, want[r*w.Rows:], x[r*cols:], w, 1)
			}
			linearQ8Into(nil, got, x, w, rows)
			exactWorkerFloats(t, want, got)
			if runtime.GOARCH == "amd64" {
				for i, v := range got {
					z := float32(0x1p-21)
					if i/w.Rows%2 == 1 {
						z = -z
					}
					if math.Float32bits(v) != math.Float32bits(z) {
						t.Fatalf("rows=%d cols=%d index=%d got %g want %g", rows, cols, i, v, z)
					}
				}
			}
		}
	}
}
