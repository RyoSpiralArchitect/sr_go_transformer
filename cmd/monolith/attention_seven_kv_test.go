// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"context"
	"math"
	"runtime"
	"testing"
)

func TestSevenKVGroupsMatchPerHead(t *testing.T) {
	const rows = 2
	c := Config{Dim: 896, Heads: 14, KVHeads: 2, Layers: 2, Context: 1057}
	w, first := attentionLaneFixture(c, rows, c.Context)
	defer first.Close()
	second := first.Model.NewCache()
	defer second.Close()
	second.ensurePages(c.Context)
	for row, cache := range []*KVCache{first, second} {
		for index, p := range cache.Pages {
			for i := range p.Data {
				p.Data[i] = float32((i*23+index*17+row*37)%521-260) / 257
			}
		}
		convertAttentionFixtureToF16(cache)
		for _, p := range cache.Pages {
			// Include signed zero, subnormals and extreme finite FP16 data.
			edge := []uint16{0x8000, 0x0001, 0x03ff, 0x7bff}
			copy(p.F16[2*pageTokens*c.KVDim():], edge)
			copy(p.F16[3*pageTokens*c.KVDim():], edge)
		}
		w.rowCaches[row] = cache
	}
	e := newKernelExecutor(4)
	defer e.close()
	for _, lengths := range [][2]int{{31, 1}, {33, 32}, {1024, 1057}} {
		w.positions[0], w.positions[1] = lengths[0]-1, lengths[1]-1
		plan := planInferenceAttention(e, c, rows, max(lengths[0], lengths[1]))
		w.Scores = make([]float32, plan.lanes*plan.stride)
		w.attend(e, c, 1, rows, plan)
		want := append([]float32(nil), w.A...)
		borrowed := make([]float32, 3*plan.lanes*plan.stride+2)
		w.Logits = borrowed[1 : len(borrowed)-1]
		borrowed[0], borrowed[len(borrowed)-1] = -17, 19
		for _, buffer := range [][]float32{w.A, w.Scores, w.Logits} {
			for i := range buffer {
				buffer[i] = float32(math.NaN())
			}
		}
		plan.sharedKV = true
		w.attend(e, c, 1, rows, plan)
		exactWorkerFloats(t, w.A, want)
		if borrowed[0] != -17 || borrowed[len(borrowed)-1] != 19 {
			t.Fatal("score write outside borrowed logits")
		}
	}
}

func TestSevenKVDecodeBoundaries(t *testing.T) {
	c := Config{Vocab: 12 * 1024, Dim: 896, Hidden: 64, Heads: 14, KVHeads: 2, Layers: 1, Context: 1088, NormEps: 1e-5, RopeTheta: 10000}
	m, err := NewModel(c, 17)
	if err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		name            string
		format          string
		prefix, workers int
		chunk           []int
		shared          bool
	}{
		{"first eligible length", "f16", 1023, 4, []int{7}, true},
		{"short", "f16", 1022, 4, []int{7}, false},
		{"multirow prefill", "f16", 1022, 4, []int{7, 8}, false},
		{"different worker count", "f16", 1023, 2, []int{7}, false},
		{"fp32 cache", "f32", 1023, 4, []int{7}, false},
		{"insufficient borrowed scratch", "f16", 1024, 4, []int{7}, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			m.kvFormat = tc.format
			cache := m.NewCache()
			defer cache.Close()
			cache.ensurePages(tc.prefix)
			cache.Pos = tc.prefix
			e := newKernelExecutor(tc.workers)
			defer e.close()
			var w decodeWorkspace
			logits, err := m.prefillSelected(context.Background(), []*KVCache{cache}, [][]int{tc.chunk}, e, &w, []bool{false})
			if err != nil {
				t.Fatal(err)
			}
			for _, x := range logits {
				if x != 0 {
					t.Fatal("borrowed scores leaked into an unselected logits row")
				}
			}
			var sum float64
			for _, x := range w.Scores[:cache.Pos] {
				sum += float64(x)
			}
			// Shared scores are normalized. The per-head path leaves unnormalized exponentials.
			gotShared := math.Abs(sum-1) < 1e-5
			wantShared := tc.shared && runtime.GOOS == "darwin" && runtime.GOARCH == "arm64"
			if gotShared != wantShared || !(sum > 0) {
				t.Fatalf("score sum %g, expected shared=%t", sum, wantShared)
			}
			assertWorkspaceReferencesCleared(t, &w)
		})
	}
}
