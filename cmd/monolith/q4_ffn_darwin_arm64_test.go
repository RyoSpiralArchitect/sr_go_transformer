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

// Compare every residual row count and nonzero task start with the Go
// four-lane reference. Deliberately offset the input and destination.
func TestQ4PromptTiles(t *testing.T) {
	if !testQ4Automatic() {
		t.Skip("requires automatic NEON")
	}
	const out = 96
	for _, in := range []int{64, 128, 3072, 8192} {
		w := promptTestWeight(in, out)
		for n := 3; n <= 17; n++ {
			if in > 128 && n != 17 {
				continue
			}
			x := make([]float32, 1+n*in)[1:]
			for i := range x {
				x[i] = float32(i%179-89) / 113
			}
			want, got := make([]float32, 2+n*out), make([]float32, 2+n*out)
			plain := *w
			plain.q4Native = false
			linearQ4Into(nil, want[1:], x, &plain, n)
			job := fp32Kernel{x: x, y: got[1 : 1+n*out], w: w, n: n}
			tasks := (n + 7) / 8 * (out / 32)
			for hi := tasks; hi > 0; hi-- {
				q4PromptRangeNEON(job, hi-1, hi)
			}
			exactWorkerFloats(t, want, got)
		}
	}
}

func promptTestWeight(in, out int) *Param {
	w := newInferenceParamFormat("prompt", out, in, true, "q4")
	w.q4Native = true
	for i := range w.Q4.Values {
		w.Q4.Values[i] = byte(i*37 + i/31)
	}
	for i := range w.Q4.Scales {
		w.Q4.Scales[i] = float32(1+i%19) / 127
	}
	return w
}

func TestQ4PromptDispatch(t *testing.T) {
	if (q4PromptRange != nil) != testQ4Automatic() {
		t.Fatal("unexpected multi-row kernel registration")
	}
	if !testQ4Automatic() {
		return
	}
	for _, shape := range []struct {
		in, out int
		want    bool
	}{
		{3072, 8192, true}, {8192, 3072, true}, {3072, 3072, true}, {3072, 1024, true},
		{3072, 1025, false}, {3071, 8192, false}, {3072, 128256, false}, {896, 4864, false},
	} {
		w := &Param{Cols: shape.in, Rows: shape.out, q4Native: true}
		if useQ4Prompt(w, 1) || useQ4Prompt(w, 2) || useQ4Prompt(w, 3) != shape.want {
			t.Fatal(shape)
		}
		w.q4Native = false
		if useQ4Prompt(w, 8) {
			t.Fatal("disabled weight", shape)
		}
	}
	const in, out = 3072, 1024
	w := promptTestWeight(in, out)
	plain := *w
	plain.q4Native = false
	var tasks atomic.Int64
	saved := q4PromptRange
	q4PromptRange = func(job fp32Kernel, lo, hi int) {
		tasks.Add(int64(hi - lo))
		saved(job, lo, hi)
	}
	t.Cleanup(func() { q4PromptRange = saved })
	e := newKernelExecutor(4)
	defer e.close()
	for _, tc := range []struct {
		n        int
		value    float32
		panels   int
		executor *kernelExecutor
	}{
		{3, 1, 1, nil}, {17, -1, 3, e},
		{3, math.MaxFloat32 / 4096, 0, e}, {3, float32(math.Inf(-1)), 0, e},
		{9, math.Float32frombits(0x7fc12345), 0, e},
	} {
		x := make([]float32, tc.n*in)
		for i := range x {
			x[i] = float32(i%71-35) / 37
		}
		x[len(x)-1] = tc.value
		want, got := make([]float32, tc.n*out), make([]float32, tc.n*out)
		linearQ4Into(tc.executor, want, x, &plain, tc.n)
		tasks.Store(0)
		linearQ4Into(tc.executor, got, x, w, tc.n)
		if tasks.Load() != int64(tc.panels*out/32) || !w.q4Native {
			t.Fatal("bad dispatch", tc, tasks.Load())
		}
		// The fallback must also preserve nonfinite results and NaN payloads.
		for i := range want {
			if math.Float32bits(want[i]) != math.Float32bits(got[i]) {
				t.Fatalf("n=%d index=%d got %08x want %08x", tc.n, i, math.Float32bits(got[i]), math.Float32bits(want[i]))
			}
		}
	}
	if e.linear.w != nil || e.linear.x != nil || e.linear.y != nil {
		t.Fatal("worker retained a prompt")
	}
}

func TestQ4PromptSteadyAllocation(t *testing.T) {
	if !testQ4Automatic() {
		t.Skip("requires automatic NEON")
	}
	w := promptTestWeight(3072, 1024)
	// Eight-row panels and a two-row plus one-row tail share the same job.
	const n = 11
	x, y := make([]float32, n*w.Cols), make([]float32, n*w.Rows)
	for _, workers := range []int{1, 4} {
		e := newKernelExecutor(workers)
		linearQ4Into(e, y, x, w, n)
		got := testing.AllocsPerRun(3, func() { linearQ4Into(e, y, x, w, n) })
		e.close()
		if got != 0 {
			t.Fatalf("%d workers allocated %g objects per warm prompt projection", workers, got)
		}
		assertQ4InvocationCleared(t, e)
	}
}

func BenchmarkQ4PromptGateUp(b *testing.B) {
	if !testQ4Automatic() {
		b.Skip("requires automatic NEON")
	}
	const in, out = 3072, 8192
	gate, up := promptTestWeight(in, out), promptTestWeight(in, out)
	for _, n := range []int{16, 64} {
		x, g, u := make([]float32, n*in), make([]float32, n*out), make([]float32, n*out)
		for i := range x {
			x[i] = float32(i%179-89) / 113
		}
		for _, workers := range []int{1, 4} {
			for _, native := range []bool{false, true} {
				b.Run(fmt.Sprintf("rows%d/workers%d/native%t", n, workers, native), func(b *testing.B) {
					e := newKernelExecutor(workers)
					defer e.close()
					gate.q4Native, up.q4Native = native, native
					project := func() {
						linearQ4Into(e, g, x, gate, n)
						linearQ4Into(e, u, x, up, n)
					}
					project()
					b.ReportAllocs()
					b.ResetTimer()
					for i := 0; i < b.N; i++ {
						project()
					}
					b.StopTimer()
				})
			}
		}
	}
}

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
