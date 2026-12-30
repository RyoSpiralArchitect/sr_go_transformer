// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"math"
	"slices"
	"testing"
	"unsafe"
)

func TestThreeValuePageExact(t *testing.T) {
	if attentionThreeValuePage == nil {
		t.Skip("requires native FP16 value pages")
	}
	const hd = sharedKVHeadDim
	// A one-word shift exercises unaligned loads. Use both a padded stride
	// and the live cache layout. Only the addressed values may contribute.
	for _, stride := range []int{hd + 1, 1024} {
		backing := make([]uint16, pageTokens*stride+1)
		values := backing[1:]
		scores := make([]float32, 3*pageTokens+1)
		for i := range scores {
			scores[i] = float32(i*29%101+1) / 103
		}
		for rows := 1; rows <= pageTokens; rows++ {
			for i := range values {
				values[i] = 0x7e00
			}
			for r := 0; r < rows; r++ {
				for j := 0; j < hd; j++ {
					word := uint16((rows*pageTokens+r)*hd + j)
					if word&0x7c00 == 0x7c00 {
						word = 0x8000
					}
					values[r*stride+j] = word
				}
			}
			input := slices.Clone(values)
			weights := slices.Clone(scores)
			out := make([]float32, 3*hd+2)
			for i := range out {
				out[i] = float32(17*i%117-59) / 71
			}
			want := slices.Clone(out)
			for head := 0; head < 3; head++ {
				for r := 0; r < rows; r++ {
					for j := 0; j < hd; j++ {
						want[1+head*hd+j] += scores[1+head*pageTokens+r] * fromF16(values[r*stride+j])
					}
				}
			}
			attentionThreeValuePage(&values[0], stride*2, rows, &out[1], &scores[1], &scores[1+pageTokens], &scores[1+2*pageTokens])
			exactWorkerFloats(t, out, want)
			if !slices.Equal(values, input) || !slices.Equal(scores, weights) {
				t.Fatal("input overwritten")
			}
		}
	}
}

func TestThreeValuePageAllFiniteWords(t *testing.T) {
	if attentionThreeValuePage == nil {
		t.Skip("requires native FP16 value pages")
	}
	const hd = sharedKVHeadDim
	var v [hd]uint16
	var out, want [3 * hd]float32
	weight := float32(1)
	for base := 0; base < 1<<16; base += hd {
		for i := range v {
			u := uint16(base + i)
			if u&0x7c00 == 0x7c00 {
				u = 0
			}
			v[i] = u
			for head := 0; head < 3; head++ {
				// Negative zero lets the sign of a negative-zero input survive.
				out[head*hd+i] = math.Float32frombits(1 << 31)
				want[head*hd+i] = fromF16(u)
			}
		}
		attentionThreeValuePage(&v[0], hd*2, 1, &out[0], &weight, &weight, &weight)
		exactWorkerFloats(t, out[:], want[:])
	}
}

func TestThreeValueAttentionMatchesGo(t *testing.T) {
	if attentionThreeKeyPage == nil || attentionThreeValuePage == nil {
		t.Skip("requires native FP16 key and value pages")
	}
	const rows = 2
	c := Config{Dim: 3072, Heads: 24, KVHeads: 8, Layers: 2, Context: 1057}
	w, first := attentionLaneFixture(c, rows, c.Context)
	defer first.Close()
	other := first.Model.NewCache()
	defer other.Close()
	other.ensurePages(c.Context)
	for n, cache := range []*KVCache{first, other} {
		for k, p := range cache.Pages {
			for i := range p.Data {
				p.Data[i] = float32((i*37+k*19+n*17)%773-381) / 291
			}
		}
		convertAttentionFixtureToF16(cache)
		for _, p := range cache.Pages {
			copy(p.F16[3*c.KVDim()*pageTokens:], []uint16{0, 0x8000, 1, 0x83ff, 0x0400, 0x7bff, 0xfbff})
		}
		w.rowCaches[n] = cache
	}
	e := newKernelExecutor(4)
	defer e.close()
	for _, length := range []int{1024, 1025, 1055, 1056, 1057} {
		w.positions[0], w.positions[1] = length-1, max(1024, length-2)-1
		plan := planInferenceAttention(e, c, rows, length)
		plan.sharedKV = true
		n := plan.lanes * plan.stride
		w.Scores = make([]float32, n)
		w.Logits = make([]float32, 2*n)
		w.attend(e, c, 1, rows, plan)
		want := slices.Clone(w.A)
		for i := range w.A {
			w.A[i] = float32(math.NaN())
		}
		plan.threeHeads = true
		w.attend(e, c, 1, rows, plan)
		exactWorkerFloats(t, w.A, want)
		if got := testing.AllocsPerRun(3, func() {
			w.attend(e, c, 1, rows, plan)
		}); got != 0 {
			t.Fatalf("warm attention allocated %g", got)
		}
	}
}

func TestThreeHeadEligibility(t *testing.T) {
	c := Config{Dim: 3072, Heads: 24, KVHeads: 8, Hidden: 8192, Context: 4096}
	q := &Param{Rows: c.Dim, Cols: c.Dim, Q4: &q4Weights{}, q4Native: true}
	m := &Model{Config: c, Blocks: []Block{{Q: q}}}
	want := q4AutoProjections && attentionThreeKeyPage != nil && attentionThreeValuePage != nil
	if m.nativeThreeAttention("f16") != want || m.nativeThreeAttention("f32") {
		t.Fatal("wrong native KV format or platform")
	}
	for i, alter := range []func(){
		func() { m.Config.Heads = 12 },
		func() { m.Config.KVHeads = 4 },
		func() { m.Config.Hidden++ },
		func() { m.Config.Dim++ },
		func() { m.Position = &Param{} },
		func() { m.Blocks = nil },
		func() { m.Blocks[0].Q = nil },
		func() { m.Blocks[0].Q = &Param{Rows: c.Dim, Cols: c.Dim, q4Native: true} },
		func() { m.Blocks[0].Q = &Param{Rows: c.Dim, Cols: c.Dim, Q4: q.Q4} },
	} {
		m = &Model{Config: c, Blocks: []Block{{Q: q}}}
		alter()
		if m.nativeThreeAttention("f16") {
			t.Fatalf("unexpected three-head path in case %d", i)
		}
	}
	// The native path borrows two complete score vectors per lane.
	const rows = 16
	plan := planInferenceAttention(&kernelExecutor{workers: 4}, c, rows, 1025)
	required := 2 * plan.lanes * plan.stride
	for _, capacity := range []int{required - 1, required} {
		got := planSharedKVAttention(plan, c, "f16", rows, capacity, rows*c.Hidden)
		if got.sharedKV != (capacity >= required) || got.lanes != plan.lanes || got.stride != plan.stride {
			t.Fatalf("unexpected plan at %d logits: %+v", capacity, got)
		}
	}
}

func TestThreeValuePlanLayout(t *testing.T) {
	type existing struct {
		lanes, stride, work int
		sharedKV            bool
	}
	if unsafe.Sizeof(inferenceAttentionPlan{}) != unsafe.Sizeof(existing{}) {
		t.Fatal("attention plan grew")
	}
}
