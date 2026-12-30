package main

import (
	"math"
	"testing"
)

func TestQwenQKVGroupedProjection(t *testing.T) {
	const dim, kvDim = 896, 128
	x, query, _ := linearFixture(1, dim, dim)
	_, key, _ := linearFixture(1, dim, kvDim)
	_, value, _ := linearFixture(1, dim, kvDim)
	for i := range value.Data {
		value.Data[i] = -value.Data[i]
	}
	block := Block{
		Q: quantizeQ4TestParam(t, query),
		K: quantizeQ4TestParam(t, key),
		V: quantizeQ4TestParam(t, value),
	}
	work := decodeWorkspace{N: x, Q: make([]float32, dim), K: make([]float32, kvDim), V: make([]float32, kvDim)}
	executor := newKernelExecutor(4)
	defer executor.close()
	for _, weight := range []*Param{block.Q, block.K, block.V} {
		selectNativeQ4(true, weight)
	}
	for pass := 0; pass < 2; pass++ {
		x[0] = float32(pass) * -0.75
		work.projectQwenQKV(executor, &block)
		for _, projection := range []struct {
			name   string
			actual []float32
			weight *Param
		}{
			{"Q", work.Q, block.Q},
			{"K", work.K, block.K},
			{"V", work.V, block.V},
		} {
			expected := make([]float32, len(projection.actual))
			linearQ4Into(executor, expected, x, projection.weight, 1)
			for i, want := range expected {
				if got := projection.actual[i]; math.Float32bits(got) != math.Float32bits(want) {
					t.Fatalf("%s row %d got %08x, want %08x", projection.name, i, math.Float32bits(got), math.Float32bits(want))
				}
			}
		}
		if work.projectionBlock != nil {
			t.Fatal("grouped projection retained a borrowed block")
		}
	}
}

func TestQwenGateUpGroupedProjection(t *testing.T) {
	const dim, hidden = 896, 4864
	x, gate, _ := linearFixture(1, dim, hidden)
	_, up, _ := linearFixture(1, dim, hidden)
	for i := range up.Data {
		up.Data[i] = -up.Data[i]
	}
	block := Block{Gate: quantizeQ4TestParam(t, gate), Up: quantizeQ4TestParam(t, up)}
	selectNativeQ4(true, block.Gate)
	selectNativeQ4(true, block.Up)
	work := decodeWorkspace{N: x, G: make([]float32, hidden), U: make([]float32, hidden)}
	executor := newKernelExecutor(4)
	defer executor.close()
	work.projectGroupedGateUp(executor, &block)
	for _, projection := range []struct {
		actual []float32
		weight *Param
	}{
		{work.G, block.Gate},
		{work.U, block.Up},
	} {
		want := make([]float32, hidden)
		linearQ4Into(executor, want, x, projection.weight, 1)
		for i, expected := range want {
			if math.Float32bits(projection.actual[i]) != math.Float32bits(expected) {
				t.Fatalf("%s row %d got %08x, want %08x", projection.weight.Name, i,
					math.Float32bits(projection.actual[i]), math.Float32bits(expected))
			}
		}
	}
	if work.projectionBlock != nil {
		t.Fatal("grouped projection retained a borrowed block")
	}
}

func TestLlamaGateUpGroupedProjection(t *testing.T) {
	const dim, hidden = 3072, 8192
	// Fill the packed matrices directly to avoid allocating two full FP32 copies.
	weight := func(seed int) *Param {
		q := &q4Weights{Values: make([]byte, hidden*dim/2), Scales: make([]float32, hidden*dim/q8Block)}
		for i := range q.Values {
			q.Values[i] = byte((i*seed+i/31)%15 | ((i/7+seed)%15)<<4)
		}
		for i := range q.Scales {
			q.Scales[i] = float32(1+(i+seed)%29) / 1024
		}
		return &Param{Rows: hidden, Cols: dim, Q4: q}
	}
	a, b := weight(3), weight(11)
	selectNativeQ4(true, a, b)
	work := decodeWorkspace{N: make([]float32, dim), G: make([]float32, hidden), U: make([]float32, hidden)}
	for i := range work.N {
		work.N[i] = float32(i%23-11) / 16
	}
	e := newKernelExecutor(4)
	defer e.close()
	wantA, wantB := make([]float32, hidden), make([]float32, hidden)
	linearQ4Into(e, wantA, work.N, a, 1)
	linearQ4Into(e, wantB, work.N, b, 1)
	// Reuse the callback with a different block and swapped weights.
	blocks := [2]Block{{Gate: a, Up: b}, {Gate: b, Up: a}}
	for pass := range blocks {
		work.projectGroupedGateUp(e, &blocks[pass])
		if work.projectionBlock != nil {
			t.Fatal("grouped projection retained a borrowed block")
		}
		for i := range work.G {
			if math.Float32bits(work.G[i]) != math.Float32bits(wantA[i]) ||
				math.Float32bits(work.U[i]) != math.Float32bits(wantB[i]) {
				t.Fatalf("pass %d row %d differs from separate Gate/Up", pass, i)
			}
		}
		wantA, wantB = wantB, wantA
	}
}
