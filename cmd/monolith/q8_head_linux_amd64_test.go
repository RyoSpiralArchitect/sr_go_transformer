//go:build !purego && !amd64.v3

// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"math"
	"os"
	"testing"
)

func TestQ8HeadAVX2PairExact(t *testing.T) {
	if !q4HasAVX2() {
		t.Skip("requires AVX2")
	}
	const d = 3072
	w := newInferenceParamFormat("output", 4, d, true, "q8")
	x := make([]float32, 2*d)
	var want [8]float32
	var out [12]float32
	check := func() {
		t.Helper()
		linearQ8Into(nil, want[:], x, w, 2)
		for i := range out {
			out[i] = 12345
		}
		dotQ8HeadPairAVX2((*[d]float32)(x), (*[d]float32)(x[d:]), (*[4 * d]int8)(w.Q8.Values), (*[4 * 48]float32)(w.Q8.Scales), (*[4]float32)(out[1:]), (*[4]float32)(out[7:]))
		for _, i := range []int{0, 5, 6, 11} {
			if out[i] != 12345 {
				t.Fatal("out of range store", i)
			}
		}
		exactWorkerFloats(t, want[:4], out[1:5])
		exactWorkerFloats(t, want[4:], out[7:11])
	}
	for i := range w.Q8.Values {
		w.Q8.Values[i] = int8(i*77 + i/d*61 + i/64*23)
	}
	for i := range w.Q8.Scales {
		w.Q8.Scales[i] = float32(i+11) / 137
	}
	for i := range x {
		x[i] = float32((i*71+i/d*23)%597-298) / 97
	}
	x[0], x[1] = math.Float32frombits(1<<31), math.SmallestNonzeroFloat32
	check()
	clear(x)
	for col := 0; col < 64; col++ {
		x[col], x[2*d-1-col] = 1, -3
		check()
		x[col], x[2*d-1-col] = 0, 0
	}
	// Accumulating the second scaled block with FMA would leave a residue.
	clear(w.Q8.Values)
	x[0], x[64], x[d], x[d+64] = -1, 1+0x1p-23, 1, -1-0x1p-23
	for o := 0; o < 4; o++ {
		w.Q8.Values[o*d], w.Q8.Values[o*d+64] = 1, 1
		w.Q8.Scales[o*48], w.Q8.Scales[o*48+1] = 1, 1-0x1p-23
	}
	check()
	for _, v := range want {
		if v != 0 {
			t.Fatal("unexpected fused scale", v)
		}
	}
}

func TestQ8HeadAVX2OptInAndFallback(t *testing.T) {
	if (q8NativeHead != nil) != (os.Getenv("MONOLITH_Q8_HEAD_AVX2") == "pair" && q4HasAVX2()) {
		t.Fatal("incorrect Q8 pair opt-in")
	}
	for _, shape := range [][2]int{{3072, 9}, {64, 4}, {896, 17}} {
		d, out := shape[0], shape[1]
		x, dense, _ := linearFixture(2, d, out)
		w := quantizeTestParam(t, dense)
		e := newKernelExecutor(4)
		for n := 1; n <= 2; n++ {
			buf, want := make([]float32, n*out+2), make([]float32, n*out)
			got := buf[1 : len(buf)-1]
			buf[0], buf[len(buf)-1] = 37, 43
			for i := range got {
				got[i] = float32(math.NaN())
			}
			linearQ8Into(e, want, x, w, n)
			linearQ8HeadPairAVX2(e, got, x, w, n)
			if buf[0] != 37 || buf[len(buf)-1] != 43 {
				t.Fatal("out of range store")
			}
			exactWorkerFloats(t, got, want)
		}
		e.close()
	}
}
