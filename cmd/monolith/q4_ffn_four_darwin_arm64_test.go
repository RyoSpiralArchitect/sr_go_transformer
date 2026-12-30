//go:build darwin && arm64 && !purego

// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"math"
	"sync/atomic"
	"testing"
)

func TestQ4FFNFourNativeBits(t *testing.T) {
	for _, cols := range []int{0, 64, 128, 192, 8192} {
		x, z := make([]float32, cols), make([]float32, cols)
		for k := range x {
			x[k], z[k] = float32((k*23)%103-50)/31, float32((k*31)%89-43)/23
		}
		stride, groups := cols/2, cols/q8Block
		p, scales := make([]byte, 4*stride), make([]float32, 4*groups)
		for i := range p {
			p[i] = byte(i*37 + i/19)
		}
		for i := range scales {
			scales[i] = float32((i*3)%17-8) / 7
		}
		var y0, y1 [6]float32
		y0[0], y0[5], y1[0], y1[5] = 13, 14, 15, 16
		dotQ4FFNFourNEON(x, z, p, scales, (*[4]float32)(y0[1:5]), (*[4]float32)(y1[1:5]))
		for j := 0; j < 4; j += 2 {
			a, b, c, d := dotQ4FFNPairNEON(x, z, p[j*stride:(j+1)*stride], p[(j+1)*stride:(j+2)*stride], scales[j*groups:(j+1)*groups], scales[(j+1)*groups:(j+2)*groups])
			for i, v := range []float32{y0[1+j], y0[2+j], y1[1+j], y1[2+j]} {
				if math.Float32bits(v) != math.Float32bits([4]float32{a, b, c, d}[i]) {
					t.Fatalf("cols=%d, outputs %d/%d, lane %d", cols, j, j+1, i)
				}
			}
		}
		if y0[0] != 13 || y0[5] != 14 || y1[0] != 15 || y1[5] != 16 {
			t.Fatal("destination guard overwritten")
		}
	}
}

func TestQ4FFNFourSelection(t *testing.T) {
	if !q4AutoProjections {
		if q4FFNFourDot != nil {
			t.Fatal("unexpected explicit-mode registration")
		}
		return
	}
	if q4FFNFourDot == nil {
		t.Fatal("automatic kernel missing")
	}
	for _, shape := range []struct {
		name       string
		cols, rows int
	}{{"GateUp", 3072, 8192}, {"Down", 8192, 3072}} {
		t.Run(shape.name, func(t *testing.T) { checkFourOutputFFN(t, shape.cols, shape.rows) })
	}
}

func checkFourOutputFFN(t *testing.T, cols, rows int) {
	w := newInferenceParamFormat("down", rows, cols, true, "q4")
	selectNativeQ4(true, w)
	for i := range w.Q4.Values {
		w.Q4.Values[i] = byte(i*19 + i/73)
	}
	for i := range w.Q4.Scales {
		w.Q4.Scales[i] = float32(1+i%9) / 10
	}
	x, got, want := make([]float32, 3*cols), make([]float32, 3*rows), make([]float32, 3*rows)
	for i := range x {
		x[i] = float32(i%31-17) / 23
	}
	var calls atomic.Int64
	dot := q4FFNFourDot
	q4FFNFourDot = func(x, z []float32, p []byte, s []float32, y0, y1 *[4]float32) {
		calls.Add(1)
		dot(x, z, p, s, y0, y1)
	}
	defer func() { q4FFNFourDot = dot }()
	four, one := newKernelExecutor(4), newKernelExecutor(1)
	defer four.close()
	defer one.close()
	// Exercise both formats on the same cached callback in alternating order.
	denseX, dense, _ := linearFixture(2, 513, 259)
	denseWant, denseGot := make([]float32, 2*dense.Rows), make([]float32, 2*dense.Rows)
	linearIntoWithExecutor(nil, denseWant, denseX, dense, 2)
	checkDense := func() {
		linearIntoWithExecutor(four, denseGot, denseX, dense, 2)
		exactWorkerFloats(t, denseGot, denseWant)
		assertQ4InvocationCleared(t, four)
	}
	checkDense()
	for _, tc := range []struct {
		e           *kernelExecutor
		n, sessions int
		first       float32
		native      bool
		calls       int64
	}{
		{four, 2, 2, 1, true, int64(rows / 4)},
		{four, 2, 1, 1, true, 0},
		{four, 1, 1, 1, true, 0},
		// A three-row prompt ends in one native pair and one single row.
		{four, 3, 2, 1, true, int64(rows / 4)},
		{one, 2, 2, 1, true, 0},
		{nil, 2, 2, 1, true, 0},
		{four, 2, 2, 1, false, 0},
		{four, 2, 2, math.MaxFloat32, true, 0},
		{four, 2, 2, float32(math.Inf(1)), true, 0},
		{four, 2, 2, math.Float32frombits(0xffc00012), true, 0},
	} {
		x[0], w.q4Native = tc.first, tc.native
		calls.Store(0)
		linearDecodeFFN(tc.e, got, x, w, tc.n, tc.sessions)
		if n := calls.Load(); n != tc.calls {
			t.Fatalf("rows=%d sessions=%d calls=%d want %d", tc.n, tc.sessions, n, tc.calls)
		}
		plain := *w
		plain.q4Native = false
		linearIntoWithExecutor(tc.e, want, x, &plain, tc.n)
		for j, v := range want[:tc.n*rows] {
			if math.Float32bits(got[j]) != math.Float32bits(v) {
				t.Fatalf("rows=%d sessions=%d output %d", tc.n, tc.sessions, j)
			}
		}
	}
	checkDense()
}
