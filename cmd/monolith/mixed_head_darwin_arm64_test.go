//go:build !purego

// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"math"
	"testing"
)

func TestQ8MixedHeadEligibility(t *testing.T) {
	if (q8MixedHead != nil) != arm64FusedMulAdd {
		t.Fatal("mixed head registration")
	}
	if !arm64FusedMulAdd {
		t.Skip("requires native fused arithmetic")
	}
	e := newKernelExecutor(4)
	defer e.close()
	w := &Param{Rows: 128256, Cols: 3072, Q8: &q8Weights{}}
	x := make([]float32, 2*w.Cols)
	x[w.Cols] = float32(math.NaN()) // The second row was never normalized.
	if useMixedQ8Head(e, w, x, 2, 2, 1) {
		t.Fatal("mixed selection must be opt-in")
	}
	e.pairedPrefill = true
	if !useMixedQ8Head(e, w, x, 2, 2, 1) {
		t.Fatal("missing eligible head")
	}
	for _, s := range [][3]int{{1, 1, 1}, {2, 1, 1}, {2, 2, 0}, {2, 2, 2}, {3, 2, 1}, {3, 3, 1}} {
		if useMixedQ8Head(e, w, x, s[0], s[1], s[2]) {
			t.Fatal("unexpected shape", s)
		}
	}
	for _, shape := range [][2]int{{151936, 896}, {128255, 3072}, {128256, 3071}} {
		h := *w
		h.Rows, h.Cols = shape[0], shape[1]
		if useMixedQ8Head(e, &h, x, 2, 2, 1) {
			t.Fatal("unexpected matrix", shape)
		}
	}
	two := newKernelExecutor(2)
	two.pairedPrefill = true
	defer two.close()
	if useMixedQ8Head(two, w, x, 2, 2, 1) || useMixedQ8Head(nil, w, x, 2, 2, 1) {
		t.Fatal("wrong workers")
	}
	for _, v := range []float32{math.MaxFloat32, float32(math.Inf(-1)), float32(math.NaN())} {
		x[w.Cols-1] = v
		if useMixedQ8Head(e, w, x, 2, 2, 1) {
			t.Fatal("unsafe activation", v)
		}
	}
	x[w.Cols-1] = 0
	w.Q8 = nil
	if useMixedQ8Head(e, w, x, 2, 2, 1) {
		t.Fatal("unquantized projection")
	}
}

func TestQ8MixedHeadStoresAndArithmetic(t *testing.T) {
	if q8MixedHead == nil {
		t.Skip("requires native fused arithmetic")
	}
	e := newKernelExecutor(4)
	defer e.close()
	// Use the real width and four worker stripes without a full model.
	w := newInferenceParamFormat("output", 128, 3072, true, "q8")
	x := make([]float32, w.Cols)
	for j := range x {
		x[j] = float32((j*131)%123-60) / 47
	}
	for j := range w.Q8.Values {
		w.Q8.Values[j] = int8(j*71 + j/w.Cols + j/64)
	}
	for j := range w.Q8.Scales {
		w.Q8.Scales[j] = float32(j%31) / 177
	}
	want, y := make([]float32, w.Rows), make([]float32, w.Rows+2)
	y[0], y[len(y)-1] = -94, -43
	linearQ8Into(e, want, x, w, 1)
	q8MixedHead(e, y[1:1+w.Rows], x, w, 1)
	exactWorkerFloats(t, want, y[1:1+w.Rows])
	if y[0] != -94 || y[len(y)-1] != -43 {
		t.Fatal("out-of-row store")
	}
}
