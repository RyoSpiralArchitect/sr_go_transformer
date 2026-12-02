// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"context"
	"math"
	"sync/atomic"
	"testing"
)

func TestQ4FourAttentionDecode(t *testing.T) {
	c := Config{Vocab: baseVocab, Dim: 3072, Hidden: 8192, Heads: 24, KVHeads: 8, Layers: 1, Context: 4, RopeTheta: 10000, NormEps: 1e-5}
	m := allocateModelStorageFormat(c, nil, "q4-mixed")
	b := &m.Blocks[0]
	for _, p := range []*Param{b.N1, b.N2, m.Final} {
		for i := range p.Data {
			p.Data[i] = 1
		}
	}
	for i := range m.Emb.Q8.Values {
		m.Emb.Q8.Values[i] = int8(i%53 - 26)
	}
	for i := range m.Emb.Q8.Scales {
		m.Emb.Q8.Scales[i] = 1.0 / 32
	}
	// Distinct scales identify each projection from inside the native dot.
	for role, p := range []*Param{b.Q, b.K, b.V, b.O} {
		for i := range p.Q4.Values {
			p.Q4.Values[i] = byte(i*19 + i/47)
		}
		for i := range p.Q4.Scales {
			p.Q4.Scales[i] = float32(role+1) / 128
		}
	}
	four := newKernelExecutor(4)
	defer four.close()
	read := func(chunks [][]int, e *kernelExecutor) []float32 {
		t.Helper()
		caches := make([]*KVCache, len(chunks))
		for i := range caches {
			caches[i] = m.NewCache()
			defer caches[i].Close()
		}
		got, err := m.prefillBorrowed(context.Background(), caches, chunks, e, new(decodeWorkspace))
		if err != nil {
			t.Fatal(err)
		}
		return got
	}
	two := [][]int{{1}, {2}}
	dot := q4FFNFourDot
	if dot == nil {
		// Explicit modes and pure Go use their ordinary batched routes.
		exactWorkerFloats(t, read(two, four), read(two, nil))
		return
	}
	defer func() { q4FFNFourDot = dot }()
	var counts [4]atomic.Int64
	counted := func(x, z []float32, p []byte, s []float32, y0, y1 *[4]float32) {
		if s[0] != 0 { // The three FFN matrices have zero scales.
			counts[int(s[0]*128)-1].Add(1)
		}
		dot(x, z, p, s, y0, y1)
	}
	check := func(chunks [][]int, want [4]int64) {
		t.Helper()
		q4FFNFourDot = counted
		got := read(chunks, four)
		for i := range counts {
			if n := counts[i].Swap(0); n != want[i] {
				t.Fatalf("role %d: got %d four-output calls, want %d", i, n, want[i])
			}
		}
		q4FFNFourDot = nil
		exactLinearBits(t, got, read(chunks, four))
	}
	check(two, [4]int64{768, 256, 256, 768})
	check([][]int{{1, 2}}, [4]int64{})
	b.K.q4Native = false
	check(two, [4]int64{0, 0, 0, 768})
	b.K.q4Native = true
	b.VB = &Param{Data: []float32{float32(math.Inf(1))}}
	check(two, [4]int64{768, 256, 256, 0})
	b.VB = nil
	b.N1.Data[0] = math.Float32frombits(0x7fc01234)
	check(two, [4]int64{})
}
