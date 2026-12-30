//go:build !purego

// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"context"
	"math"
	"slices"
	"sync/atomic"
	"testing"
)

func TestThreeKeyPageExact(t *testing.T) {
	if !arm64FusedMulAdd {
		t.Skip("requires fused multiply-add")
	}
	const hd = 128
	q := make([]float32, 3*hd)
	for i := range q {
		q[i] = float32(i%103-51) / 67
	}
	scale := float32(1 / math.Sqrt(hd))
	for _, stride := range []int{129, 1024} {
		keys := make([]uint16, pageTokens*stride)
		// The 16 full pages exercise all finite FP16 values. Poison padding,
		// score guards and partial groups must remain untouched.
		for start := 0; start < 65536; start += pageTokens * hd {
			for i := range keys {
				keys[i] = 0x7e00
			}
			for r := 0; r < pageTokens; r++ {
				for j := 0; j < hd; j++ {
					v := uint16(start + r*hd + j)
					if v&0x7c00 == 0x7c00 {
						v = 0
					}
					keys[r*stride+j] = v
				}
			}
			before := slices.Clone(keys)
			for _, rows := range []int{1, 7, 8, 9, 15, 16, 23, 24, 31, 32} {
				const side = pageTokens + 2
				dst := make([]float32, side*3)
				for i := range dst {
					dst[i] = -123.125
				}
				want := slices.Clone(dst)
				for h := 0; h < 3; h++ {
					for r := 0; r < rows&^7; r++ {
						var v float32
						for j, f := range q[h*hd : (h+1)*hd] {
							v += f * fromF16(keys[r*stride+j])
						}
						want[h*side+r+1] = v * scale
					}
				}
				attentionThreeKeyPageNEON(&keys[0], stride*2, rows, &q[0], &dst[1], &dst[side+1], &dst[2*side+1], scale)
				exactWorkerFloats(t, want, dst)
			}
			if !slices.Equal(keys, before) {
				t.Fatal("keys changed")
			}
		}
	}
}

func TestThreePromptPages(t *testing.T) {
	if attentionThreeKeyPage == nil || attentionThreeValuePage == nil {
		t.Skip("requires native FP16")
	}
	c := Config{Dim: 3072, Heads: 24, KVHeads: 8, Layers: 2, Context: 129}
	const rows = 17
	w, first := attentionLaneFixture(c, rows, c.Context)
	defer first.Close()
	_, second := attentionLaneFixture(c, rows, c.Context)
	defer second.Close()
	for i, cache := range []*KVCache{first, second} {
		for p, page := range cache.Pages {
			for j := range page.Data {
				page.Data[j] += float32((j*p+i*3)%23) / 41
			}
		}
		convertAttentionFixtureToF16(cache)
		for _, page := range cache.Pages {
			for off := 0; off < len(page.F16); off += pageTokens * c.KVDim() {
				copy(page.F16[off:], []uint16{1, 0x83ff, 0x8000, 0x0400, 0x7bff, 0xfbff})
			}
		}
	}
	for i, n := range []int{1, 2, 7, 8, 9, 15, 16, 31, 32, 33, 63, 64, 65, 96, 98, 128, 129} {
		w.positions[i] = n - 1
		if i%2 == 1 {
			w.rowCaches[i] = second
		}
	}
	for _, workers := range []int{1, 3, 4, 9} {
		e := newKernelExecutor(workers)
		base := planInferenceAttention(e, c, rows, c.Context)
		size := base.lanes * base.stride
		w.Scores = make([]float32, size)
		w.Logits = make([]float32, 2*size)
		w.attend(e, c, 1, rows, base)
		want := slices.Clone(w.A)
		for i := range w.A {
			w.A[i] = float32(math.NaN())
		}
		native := planSharedKVAttention(base, c, "f16", rows, len(w.Logits), 0)
		if !native.sharedKV {
			t.Fatal("insufficient scratch")
		}
		native.threeHeads = true
		w.attend(e, c, 1, rows, native)
		exactWorkerFloats(t, want, w.A)
		if got := testing.AllocsPerRun(3, func() { w.attend(e, c, 1, rows, native) }); got != 0 {
			t.Fatal("allocations", got)
		}
		e.close()
	}
}

func TestThreePageDispatch(t *testing.T) {
	c := Config{Vocab: 1024, Dim: 3072, Hidden: 8192, Heads: 24, KVHeads: 8, Layers: 1,
		Context: 65, RopeTheta: 10000, NormEps: 1e-5}
	m := allocateModelStorageFormat(c, nil, "q4-mixed")
	if m.nativeThreeAttention("f32") || m.nativeThreeAttention("f16") != testQ4Automatic() {
		t.Fatal("unexpected three-head selection")
	}
	if !testQ4Automatic() {
		return
	}
	m.kvFormat = "f16"
	b := m.Blocks[0]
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
	for _, p := range []*Param{b.Q, b.K, b.V, b.O, b.Gate, b.Up, b.Down} {
		for i := range p.Q4.Values {
			p.Q4.Values[i] = byte(i*19 + i/47)
		}
		for i := range p.Q4.Scales {
			p.Q4.Scales[i] = 1.0 / 1024
		}
	}
	e := newKernelExecutor(4)
	defer e.close()
	k, v := attentionThreeKeyPage, attentionThreeValuePage
	defer func() { attentionThreeKeyPage, attentionThreeValuePage = k, v }()
	var keys, values atomic.Int64
	read := func(native bool) ([]float32, []uint16, int64) {
		if native {
			attentionThreeKeyPage = func(p *uint16, stride, n int, q, a, b, c *float32, scale float32) {
				keys.Add(1)
				k(p, stride, n, q, a, b, c, scale)
			}
			attentionThreeValuePage = func(p *uint16, stride, n int, o, a, b, c *float32) {
				values.Add(1)
				v(p, stride, n, o, a, b, c)
			}
		} else {
			attentionThreeKeyPage = nil
		}
		a, b := m.NewCache(), m.NewCache()
		defer a.Close()
		defer b.Close()
		ws := new(decodeWorkspace)
		var logits []float32
		for _, batch := range [][][]int{{{1, 2, 3, 4, 5, 6, 7, 8, 9}, {10, 11}}, {{12}, {13}}} {
			z, err := m.prefillSelected(context.Background(), []*KVCache{a, b}, batch, e, ws, []bool{true, len(batch[0]) == 1})
			if err != nil {
				t.Fatal(err)
			}
			logits = append(logits, z...)
		}
		if a.Pos != 10 || b.Pos != 3 {
			t.Fatal("cursor")
		}
		pages := append(slices.Clone(a.Pages[0].F16), b.Pages[0].F16...)
		return logits, pages, ws.floatBytes()
	}
	ref, pages, bytes := read(false)
	got, cache, size := read(true)
	exactWorkerFloats(t, ref, got)
	if !slices.Equal(pages, cache) || size != bytes || keys.Load() != 24 || values.Load() != 104 {
		t.Fatalf("KV, workspace or dispatch count changed, keys %d values %d", keys.Load(), values.Load())
	}
	for _, f := range got[c.Vocab : 2*c.Vocab] {
		if f != 0 {
			t.Fatal("stale scratch escaped")
		}
	}
}
