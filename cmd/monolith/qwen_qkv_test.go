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
		if work.qkvBlock != nil {
			t.Fatal("grouped projection retained a borrowed block")
		}
	}
}
