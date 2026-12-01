//go:build !purego

// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"math"
	"testing"
)

func TestQ8HeadNEONEveryCodeAndLane(t *testing.T) {
	w := newInferenceParamFormat("output", 2, 64, true, "q8")
	w.Q8.Scales[0], w.Q8.Scales[1] = 0.75, 0.125
	x := make([]float32, 128)
	var got, want [4]float32
	for code := 0; code < 256; code++ {
		for j := range w.Q8.Values {
			w.Q8.Values[j] = int8(code + 37*j + j/64)
		}
		for col := 0; col < 64; col++ {
			x[col], x[127-col] = 1.25, -0.75
			for n := 1; n <= 2; n++ {
				linearQ8Into(nil, want[:], x, w, n)
				linearQ8HeadNEON(nil, got[:], x, w, n)
				exactWorkerFloats(t, got[:2*n], want[:2*n])
			}
			x[col], x[127-col] = 0, 0
		}
	}
}

func TestQ8HeadNEONTiles(t *testing.T) {
	if q8NativeHead == nil {
		t.Skip("compiler uses separate multiply and add")
	}
	for _, width := range []int{64, 128, 768, 896, 3072} {
		for _, out := range []int{1, 2, 31, 32, 33, 65} {
			x, dense, _ := linearFixture(2, width, out)
			x[0], x[1] = math.Float32frombits(1<<31), math.SmallestNonzeroFloat32
			w := quantizeTestParam(t, dense)
			for _, workers := range []int{1, 4} {
				e := newKernelExecutor(workers)
				for n := 1; n <= 2; n++ {
					want, guarded := make([]float32, n*out), make([]float32, n*out+2)
					guarded[0], guarded[len(guarded)-1] = 123, 456
					linearQ8Into(e, want, x, w, n)
					linearQ8HeadNEON(e, guarded[1:len(guarded)-1], x, w, n)
					exactWorkerFloats(t, guarded[1:len(guarded)-1], want)
					if guarded[0] != 123 || guarded[len(guarded)-1] != 456 {
						t.Fatal("head wrote outside the output")
					}
				}
				e.close()
			}
		}
	}
}

func TestQ8HeadNEONBlockScaleRounding(t *testing.T) {
	if q8NativeHead == nil {
		t.Skip("compiler uses separate multiply and add")
	}
	w := newInferenceParamFormat("output", 2, 128, true, "q8")
	for o := 0; o < 2; o++ {
		w.Q8.Values[o*128], w.Q8.Values[o*128+64] = 1, 1
		w.Q8.Scales[2*o], w.Q8.Scales[2*o+1] = 1, 1-0x1p-23
	}
	x := make([]float32, 256)
	x[0], x[64], x[128], x[192] = -1, 1+0x1p-23, -1, 1+0x1p-23
	for n := 1; n <= 2; n++ {
		got, want := make([]float32, 2*n), make([]float32, 2*n)
		linearQ8Into(nil, want, x, w, n)
		linearQ8HeadNEON(nil, got, x, w, n)
		exactWorkerFloats(t, got, want)
	}
}

func TestQ8HeadNEONDispatch(t *testing.T) {
	const width, out = 768, 32769
	e := newKernelExecutor(4)
	defer e.close()
	w := newInferenceParamFormat("output", out, width, true, "q8")
	for i := range w.Q8.Values {
		w.Q8.Values[i] = int8(71*i + i/width)
	}
	for i := range w.Q8.Scales {
		w.Q8.Scales[i] = float32(i%19+1) / 127
	}
	x := make([]float32, 3*width)
	for i := range x {
		x[i] = float32(i%113-53) / 61
	}
	want, got := make([]float32, 3*out), make([]float32, 3*out)
	native := q8NativeHead
	if (native != nil) != (q8HeadMulAdd(1+0x1p-23, 1-0x1p-23, -1) != 0) {
		t.Fatal("native head registration differs from the compiler rounding convention")
	}
	if native == nil {
		t.Skip("compiler uses separate multiply and add")
	}
	calls := 0
	q8NativeHead = func(e *kernelExecutor, y, x []float32, w *Param, n int) {
		calls++
		native(e, y, x, w, n)
	}
	defer func() { q8NativeHead = native }()
	ordinary := x[width+1]
	for _, tc := range []struct {
		rows  int
		value float32
		calls int
	}{
		{1, ordinary, 1}, {2, ordinary, 1}, {3, ordinary, 0},
		{2, math.MaxFloat32 / 4096, 0}, {2, math.Float32frombits(0x7fc01234), 0},
	} {
		x[width+1] = tc.value
		calls = 0
		linearHeadInto(e, got, x, w, tc.rows)
		if calls != tc.calls {
			t.Fatalf("rows=%d value=%g: %d native calls, want %d", tc.rows, tc.value, calls, tc.calls)
		}
		linearIntoWithExecutor(e, want, x, w, tc.rows)
		for i := 0; i < tc.rows*out; i++ {
			if math.Float32bits(got[i]) != math.Float32bits(want[i]) {
				t.Fatalf("rows=%d value=%g index=%d: got %08x, want %08x",
					tc.rows, tc.value, i, math.Float32bits(got[i]), math.Float32bits(want[i]))
			}
		}
	}
}
