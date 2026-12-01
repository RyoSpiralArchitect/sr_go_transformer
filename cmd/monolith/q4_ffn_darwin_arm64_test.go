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

// Hold the real queued ranges in the test so the only runnable computation is
// the owner. Release acknowledgements individually and compare the full output.
func TestQ4DecodeOwnerPartition(t *testing.T) {
	if !testQ4Automatic() {
		t.Skip("automatic Darwin kernels are disabled")
	}
	const in = 1024
	for _, tc := range []struct {
		outputs, rows, workers int
		owner                  bool
	}{
		{1024, 1, 4, true}, {1025, 1, 4, true}, {1023, 1, 4, false},
		{1025, 2, 4, false}, {1025, 1, 3, false},
	} {
		t.Run(fmt.Sprintf("%dx%d/w%d", tc.outputs, tc.rows, tc.workers), func(t *testing.T) {
			x, dense, _ := linearFixture(tc.rows, in, tc.outputs)
			w := quantizeQ4TestParam(t, dense)
			selectNativeQ4(true, w)
			want, got := make([]float32, tc.rows*tc.outputs), make([]float32, tc.rows*tc.outputs)
			linearQ4Into(newKernelExecutor(1), want, x, w, tc.rows)
			tiles := (tc.outputs + 31) / 32
			e := &kernelExecutor{workers: tc.workers, jobs: make(chan kernelJob), completed: make(chan struct{}, tc.workers)}
			entered := make(chan [2]int, tc.workers)
			e.q4Fn = func(lo, hi int) {
				entered <- [2]int{lo, hi}
				linearQ4Range(&e.linear, lo, hi)
			}
			done := make(chan struct{})
			go func() { linearQ4Into(e, got, x, w, tc.rows); close(done) }()
			deadline := streamTestContext(t).Done()
			var jobs []kernelJob
			var owner [2]int
		collect:
			for len(jobs) < tc.workers {
				select {
				case job := <-e.jobs:
					jobs = append(jobs, job)
				case owner = <-entered:
					break collect
				case <-deadline:
					t.Fatal("projection did not dispatch all ranges")
				}
			}
			for i, job := range jobs {
				if job.lo != tiles*i/tc.workers || job.hi != tiles*(i+1)/tc.workers {
					t.Errorf("unexpected worker range %d..%d", job.lo, job.hi)
				}
				job.fn(job.lo, job.hi)
				select {
				case <-done:
					t.Fatal("projection returned before all replies")
				default:
				}
				e.completed <- struct{}{}
			}
			select {
			case <-done:
			case <-deadline:
				t.Fatal("projection did not join")
			}
			if tc.owner {
				if len(jobs) != tc.workers-1 || owner != [2]int{tiles * (tc.workers - 1) / tc.workers, tiles} {
					t.Fatalf("%d jobs, owner range %v", len(jobs), owner)
				}
			} else if len(jobs) != tc.workers || owner != [2]int{} {
				t.Fatalf("fallback dispatched %d jobs, owner range %v", len(jobs), owner)
			}
			if e.linear.w != nil || e.linear.x != nil || e.linear.y != nil || e.linear.n != 0 {
				t.Fatal("borrowed projection retained after join")
			}
			exactWorkerFloats(t, got, want)
		})
	}
}
