//go:build !purego

package main

import (
	"context"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"sync/atomic"
	"testing"
)

const testQ4NativeEnv = "MONOLITH_Q4_FFN_NEON"

var testQ4NativeDot = dotQ4FFNPairNEON
var testQ4NativeQuadDot = dotQ4FFNQuadNEON

func testQ4Automatic() bool {
	_, explicit := os.LookupEnv(testQ4NativeEnv)
	return !explicit && arm64FusedMulAdd
}

func testQ4NativeAvailable() bool { return true }

func BenchmarkQ4FFNQuadNEON(b *testing.B) {
	previous := q4NativeQuadDot
	q4NativeQuadDot = dotQ4FFNQuadNEON
	b.Cleanup(func() { q4NativeQuadDot = previous })
	for _, shape := range []struct {
		name      string
		cols, out int
	}{{"GateUp", 3072, 8192}, {"Down", 8192, 3072}} {
		w := newInferenceParamFormat("ffn", shape.out, shape.cols, true, "q4")
		for i := range w.Q4.Values {
			w.Q4.Values[i] = byte(i*37 + i/31)
		}
		for i := range w.Q4.Scales {
			w.Q4.Scales[i] = float32(1+i%13) / 127
		}
		x, y := make([]float32, shape.cols), make([]float32, shape.out)
		for i := range x {
			x[i] = float32(i%37-18) / 19
		}
		for _, workers := range []int{1, 4} {
			for _, mode := range []string{"Go", "NEON"} {
				b.Run(fmt.Sprintf("%s/workers%d/%s", shape.name, workers, mode), func(b *testing.B) {
					e := newKernelExecutor(workers)
					defer e.close()
					w.q4Native = mode == "NEON"
					linearQ4Into(e, y, x, w, 1)
					b.ReportAllocs()
					b.ResetTimer()
					for i := 0; i < b.N; i++ {
						linearQ4Into(e, y, x, w, 1)
					}
					b.StopTimer()
				})
			}
		}
	}
}

// Check the default loader's geometry and the actual row-count dispatch.
func TestQ4AutomaticDecode(t *testing.T) {
	if !testQ4Automatic() {
		t.Skip("automatic Darwin kernel is disabled")
	}
	for _, tc := range []struct {
		in, out int
		want    bool
	}{
		{768, 127, false}, {704, 128, false}, {769, 128, false}, {768, 128, true}, {896, 129, true},
	} {
		for _, format := range []string{"q4", "q8", "f32"} {
			w := newInferenceParamFormat("projection", tc.out, tc.in, true, format)
			selectNativeQ4(true, w)
			if w.q4Native != (tc.want && format == "q4") {
				t.Fatalf("%s %dx%d: native=%t", format, tc.out, tc.in, w.q4Native)
			}
		}
	}
	const in, out = 768, 257
	x, dense, _ := linearFixture(3, in, out)
	w := quantizeQ4TestParam(t, dense)
	plain := *w
	selectNativeQ4(true, w)
	quad, pair := q4NativeQuadDot, q4NativePairDot
	var calls atomic.Int64
	q4NativeQuadDot = func(x []float32, p []byte, s []float32) (float32, float32, float32, float32) {
		calls.Add(1)
		return quad(x, p, s)
	}
	q4NativePairDot = func(x, z []float32, p, q []byte, a, b []float32) (float32, float32, float32, float32) {
		calls.Add(1)
		return pair(x, z, p, q, a, b)
	}
	t.Cleanup(func() { q4NativeQuadDot, q4NativePairDot = quad, pair })
	for _, workers := range []int{1, 4} {
		e := newKernelExecutor(workers)
		for _, tc := range []struct {
			rows  int
			value float32
			calls int
		}{
			{1, 0.25, out / 4}, {2, 0.25, out / 2}, {3, 0.25, 0},
			{2, math.MaxFloat32 / 4096, 0}, {2, float32(math.Inf(1)), 0}, {2, math.Float32frombits(0x7fc12345), 0},
		} {
			x[0] = tc.value
			// Include another NaN payload in the other input row for the exceptional path.
			x[in] = 1
			if math.IsNaN(float64(tc.value)) {
				x[in] = math.Float32frombits(0xffc05025)
			}
			want, got := make([]float32, tc.rows*out), make([]float32, tc.rows*out)
			linearQ4Into(e, want, x, &plain, tc.rows)
			calls.Store(0)
			linearQ4Into(e, got, x, w, tc.rows)
			if calls.Load() != int64(tc.calls) || !w.q4Native {
				t.Fatalf("workers=%d rows=%d x=%g native calls=%d want=%d", workers, tc.rows, tc.value, calls.Load(), tc.calls)
			}
			for i := range want {
				if math.Float32bits(got[i]) != math.Float32bits(want[i]) {
					t.Fatalf("rows=%d index=%d got %08x want %08x", tc.rows, i, math.Float32bits(got[i]), math.Float32bits(want[i]))
				}
			}
		}
		e.close()
	}
}

// Exercise the GPT-2 loader with eligible shapes, including a Q4 vocabulary
// matrix that would qualify by size alone but must stay portable.
func TestQ4AutomaticGPT2Loader(t *testing.T) {
	if !testQ4Automatic() {
		t.Skip("automatic Darwin kernel is disabled")
	}
	dir := t.TempDir()
	hfWriteJSON(t, filepath.Join(dir, "config.json"), map[string]any{
		"model_type": "gpt2", "architectures": []string{"GPT2LMHeadModel"},
		"vocab_size": 258, "n_embd": 768, "n_inner": 768, "n_layer": 1,
		"n_head": 12, "n_positions": 16, "bos_token_id": 1, "eos_token_id": 2,
	})
	h, c, err := readHFConfig(dir, 16)
	if err != nil {
		t.Fatal(err)
	}
	header := make(map[string]any)
	size := 0
	for _, spec := range gpt2Specs(c, h) {
		length := 2 // F16 bytes per element
		for _, dim := range spec.Shape {
			length *= dim
		}
		header[spec.Name] = hfTensor{DType: "F16", Shape: spec.Shape, Offsets: []int64{int64(size), int64(size + length)}}
		size += length
	}
	hfWriteShard(t, filepath.Join(dir, "model.safetensors"), header, make([]byte, size))
	m, _, err := loadHFModelFormat(context.Background(), dir, 16, 32, "q4")
	if err != nil {
		t.Fatal(err)
	}
	b := m.Blocks[0]
	selected := map[*Param]bool{b.Q: true, b.K: true, b.V: true, b.O: true, b.Gate: true, b.Down: true}
	for _, p := range m.Params {
		if p.q4Native != selected[p] {
			t.Fatalf("%s native=%t, want %t", p.Name, p.q4Native, selected[p])
		}
	}
}

// The unaligned slices also check the first and last packed nibble of a block.
func TestQ4DownWidePairBits(t *testing.T) {
	for _, blocks := range []int{0, 1, 3, 128} {
		size := blocks * q8Block
		x, z := make([]float32, size+1), make([]float32, size+1)
		p, q := make([]byte, size/2+1), make([]byte, size/2+1)
		a, b := make([]float32, blocks), make([]float32, blocks)
		for i := range a {
			a[i], b[i] = float32(i%7+1)/9, float32(i%11+1)/13
		}
		for i := range p {
			p[i], q[i] = byte(73*i+i/3), byte(197*i+5)
		}
		for i := range x {
			x[i], z[i] = float32(i%83-41)/17, float32(i%97-48)/11
		}
		if size > 0 {
			x[1], z[1] = math.SmallestNonzeroFloat32, math.Float32frombits(1<<31)
			x[size], z[size] = 0x1p90, -0x1p90
		}
		a0, a1, a2, a3 := dotQ4FFNPairNEON(x[1:], z[1:], p[1:], q[1:], a, b)
		b0, b1, b2, b3 := dotQ4DownPairWideNEON(x[1:], z[1:], p[1:], q[1:], a, b)
		exactWorkerFloats(t, []float32{a0, a1, a2, a3}, []float32{b0, b1, b2, b3})
	}
}

func TestQ4DownWideDecodeRouting(t *testing.T) {
	if (q4DownWidePairDot != nil) != testQ4Automatic() {
		t.Fatal("wide Down registration disagrees with automatic mode")
	}
	if q4DownWidePairDot == nil {
		return
	}
	const in, out = 8192, 3072
	w := newInferenceParamFormat("down", out, in, true, "q4")
	selectNativeQ4(true, w)
	for i := range w.Q4.Values {
		w.Q4.Values[i] = byte(37*i + i/31)
	}
	for i := range w.Q4.Scales {
		w.Q4.Scales[i] = float32(1+i%13) / 7
	}
	var calls atomic.Int64
	original := q4DownWidePairDot
	q4DownWidePairDot = func(x, z []float32, p, q []byte, s, u []float32) (float32, float32, float32, float32) {
		calls.Add(1)
		return original(x, z, p, q, s, u)
	}
	t.Cleanup(func() { q4DownWidePairDot = original })
	for _, tc := range []struct {
		name                             string
		workers, rows, sessions, outputs int
		extreme                          float32
		pairs                            int64
	}{
		{"two-sessions", 4, 2, 2, out, 0, out / 2},
		{"single-token", 4, 1, 1, out, 0, 0},
		{"single-prompt-two-tokens", 4, 2, 1, out, 0, 0},
		{"mixed-prefill", 4, 3, 2, out, 0, 0},
		{"one-worker", 1, 2, 2, out, 0, 0},
		{"three-workers", 3, 2, 2, out, 0, 0},
		{"direct", 0, 2, 2, out, 0, 0},
		{"other-output-shape", 4, 2, 2, out - 1, 0, 0},
		{"overflow-fallback", 4, 2, 2, out, math.MaxFloat32, 0},
		{"nan-fallback", 4, 2, 2, out, math.Float32frombits(0xffc05555), 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var e *kernelExecutor
			if tc.workers > 0 {
				e = newKernelExecutor(tc.workers)
				defer e.close()
			}
			weight := *w
			weight.Rows = tc.outputs
			x := make([]float32, tc.rows*in)
			for i := range x {
				x[i] = float32(i%37-18) / 19
			}
			x[0] = tc.extreme
			want, got := make([]float32, tc.rows*weight.Rows), make([]float32, tc.rows*weight.Rows)
			calls.Store(0)
			linearIntoWithExecutor(e, want, x, &weight, tc.rows)
			if calls.Load() != 0 {
				t.Fatal("generic projection selected wide Down")
			}
			linearDecodeDown(e, got, x, &weight, tc.rows, tc.sessions)
			if count := calls.Load(); count != tc.pairs {
				t.Fatalf("wide pair calls = %d, want %d", count, tc.pairs)
			}
			for i := range want {
				if math.Float32bits(got[i]) != math.Float32bits(want[i]) {
					t.Fatalf("output[%d] = %08x, want %08x", i, math.Float32bits(got[i]), math.Float32bits(want[i]))
				}
			}
			if tc.pairs != 0 {
				if allocs := testing.AllocsPerRun(3, func() { linearDecodeDown(e, got, x, &weight, tc.rows, tc.sessions) }); allocs != 0 {
					t.Fatalf("got %v steady-state allocations", allocs)
				}
			}
		})
	}
}
