// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"context"
	"math"
	"runtime"
	"slices"
	"sync/atomic"
	"testing"
)

func TestLongPromptAttention(t *testing.T) {
	c := Config{Vocab: 12 * 1056, Dim: 896, Hidden: 64, Heads: 14, KVHeads: 2, Layers: 2, Context: 1088, NormEps: 1e-5, RopeTheta: 10000}
	m, err := NewModel(c, 17)
	if err != nil {
		t.Fatal(err)
	}
	m.kvFormat = "f16"
	e := newKernelExecutor(4)
	defer e.close()
	scalar := newKernelExecutor(1)
	defer scalar.close()

	newCaches := func(t *testing.T, prefix []int) []*KVCache {
		t.Helper()
		caches := make([]*KVCache, len(prefix))
		for i, length := range prefix {
			cache := m.NewCache()
			t.Cleanup(cache.Close)
			cache.ensurePages(length)
			cache.Pos = length
			// Use distinct histories across sessions, pages and layers.
			for pos := 0; pos < length; pos += pageTokens {
				for layer := 0; layer < c.Layers; layer++ {
					k, v := cache.rowF16(layer, pos)
					for j := range k {
						k[j] = toF16(float32((pos+j+layer)%19-9) / 16)
						v[j] = toF16(float32((pos+j+11*i+layer)%29-14) / 8)
					}
				}
			}
			caches[i] = cache
		}
		return caches
	}
	prefill := func(t *testing.T, w *decodeWorkspace, executor *kernelExecutor, caches []*KVCache, chunks [][]int, selected []bool) []float32 {
		t.Helper()
		logits, err := m.prefillPrompt(context.Background(), caches, chunks, executor, w, selected)
		if err != nil {
			t.Fatal(err)
		}
		assertWorkspaceReferencesCleared(t, w)
		return logits
	}
	checkRoute := func(t *testing.T, w *decodeWorkspace, eligible bool) {
		t.Helper()
		// With four lanes the last query in lane zero is the same for both
		// kernels. Only the shared kernel leaves normalized scores in scratch.
		last := (len(w.X)/c.Dim - 1) / 4
		var sum float64
		for _, x := range w.Scores[:w.positions[last]+1] {
			sum += float64(x)
		}
		want := eligible && runtime.GOOS == "darwin" && runtime.GOARCH == "arm64"
		if got := math.Abs(sum-1) < 1e-5; got != want || !(sum > 0) {
			t.Fatalf("lane zero score sum %g, want shared=%t", sum, want)
		}
	}
	for _, tc := range []struct {
		name     string
		prefix   []int
		chunks   [][]int
		selected []bool
	}{
		{"single", []int{1024}, [][]int{{7, 8, 9}}, []bool{true}},
		{"ragged mixed heads", []int{1024, 1055}, [][]int{{7, 8, 9}, {31, 32}}, []bool{false, true}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			caches := newCaches(t, tc.prefix)
			var shared decodeWorkspace
			logits := prefill(t, &shared, e, caches, tc.chunks, tc.selected)
			checkRoute(t, &shared, true)

			// A tokenwise, single-worker reference can only see its own prefix.
			refs := newCaches(t, tc.prefix)
			row := 0
			for i, chunk := range tc.chunks {
				if caches[i].Pos != tc.prefix[i]+len(chunk) {
					t.Fatalf("session %d committed position %d", i, caches[i].Pos)
				}
				var ref decodeWorkspace
				for j, token := range chunk {
					last := j == len(chunk)-1
					want := prefill(t, &ref, scalar, refs[i:i+1], [][]int{{token}}, []bool{last && tc.selected[i]})
					exactWorkerFloats(t, shared.X[row*c.Dim:(row+1)*c.Dim], ref.X)
					if last {
						exactWorkerFloats(t, logits[i*c.Vocab:(i+1)*c.Vocab], want)
					}
					for layer := 0; layer < c.Layers; layer++ {
						k, v := caches[i].rowF16(layer, tc.prefix[i]+j)
						rk, rv := refs[i].rowF16(layer, tc.prefix[i]+j)
						if !slices.Equal(k, rk) || !slices.Equal(v, rv) {
							t.Fatalf("session %d token %d layer %d differs from tokenwise KV", i, j, layer)
						}
					}
					row++
				}
			}

			// Change only the last token of the first chunk. Every earlier row
			// and every row in the other session must remain bit-identical.
			changed := slices.Clone(tc.chunks)
			changed[0] = slices.Clone(changed[0])
			at := len(changed[0]) - 1
			changed[0][at]++
			var altered decodeWorkspace
			prefill(t, &altered, e, newCaches(t, tc.prefix), changed, tc.selected)
			exactWorkerFloats(t, shared.X[:at*c.Dim], altered.X[:at*c.Dim])
			exactWorkerFloats(t, shared.X[(at+1)*c.Dim:], altered.X[(at+1)*c.Dim:])
			if slices.Equal(shared.X[at*c.Dim:(at+1)*c.Dim], altered.X[at*c.Dim:(at+1)*c.Dim]) {
				t.Fatal("changed token produced the same residual")
			}
		})
	}
	for _, tc := range []struct {
		name   string
		prefix []int
		chunks [][]int
		shared bool
	}{
		{"one short prefix", []int{1053, 1023}, [][]int{{1, 2}, {3, 4}}, false},
		{"one decode row", []int{1053, 1024}, [][]int{{1}, {3, 4}}, false},
		{"last 32 of 1024", []int{992}, [][]int{make([]int, 32)}, false},
		{"last page exceeds logits scratch", []int{1055}, [][]int{{7, 8}}, false},
		{"32 tokens per session", []int{1024, 1024}, [][]int{{7, 8}, make([]int, 32)}, true},
		{"33 tokens in one session", []int{1024, 1024}, [][]int{{7, 8}, make([]int, 33)}, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var w decodeWorkspace
			prefill(t, &w, e, newCaches(t, tc.prefix), tc.chunks, make([]bool, len(tc.prefix)))
			checkRoute(t, &w, tc.shared)
		})
	}
	t.Run("restore existing callback on success and validation failure", func(t *testing.T) {
		var w decodeWorkspace
		var calls atomic.Int64
		w.attentionFn = func(lo, hi int) {
			calls.Add(1)
			attentionRange(&w.attention, lo, hi)
		}
		caches := newCaches(t, []int{1024, 1024})
		chunks := [][]int{{7, 8}, {9, 10}}
		eligible := m.canSharePromptKV(caches, chunks, e)
		prefill(t, &w, e, caches, chunks, nil)
		if (calls.Load() == 0) != eligible {
			t.Fatalf("eligible=%v, previous callback calls=%d", eligible, calls.Load())
		}
		chunks[1][1] = c.Vocab
		if _, err := m.prefillPrompt(context.Background(), caches, chunks, e, &w, nil); err == nil || caches[0].Pos != 1026 || caches[1].Pos != 1026 {
			t.Fatal("invalid prompt changed committed KV or returned success")
		}
		calls.Store(0)
		if _, err := m.prefillBorrowed(context.Background(), caches, [][]int{{7}, {9}}, e, &w); err != nil {
			t.Fatal(err)
		}
		if calls.Load() == 0 {
			t.Fatal("next decode did not use its original worker callback")
		}
	})
	t.Run("no fixed worker pool", func(t *testing.T) {
		previous := runtime.GOMAXPROCS(4)
		defer runtime.GOMAXPROCS(previous)
		var w decodeWorkspace
		caches := newCaches(t, []int{1024})
		prefill(t, &w, nil, caches, [][]int{{7, 8}}, []bool{false})
		checkRoute(t, &w, false)
		prefill(t, &w, nil, caches, [][]int{{9}}, []bool{false})
		checkRoute(t, &w, true) // Single-token decode already supports this pool configuration.
	})
}
