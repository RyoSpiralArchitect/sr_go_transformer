//go:build !purego

package main

import "os"

func init() {
	mode, explicit := os.LookupEnv("MONOLITH_Q4_FFN_NEON")
	if !explicit && arm64FusedMulAdd {
		q4AutoProjections = true
		q4FFNFourDot = dotQ4FFNFourNEON
		q4PromptRange = q4PromptRangeNEON
		mode = "all+attention"
	}
	switch mode {
	case "all+attention":
		q4NativeAttention = true
		fallthrough
	case "all":
		q4NativeQuadDot = dotQ4FFNQuadNEON
		fallthrough
	case "1":
		q4NativePairDot = dotQ4FFNPairNEON
	}
}

// Each scale covers 64 floats and 32 packed bytes per row. The caller has
// checked the activation range and passes two complete input and output rows.
//
//go:noescape
func dotQ4FFNPairNEON(x0, x1 []float32, w0, w1 []byte, s0, s1 []float32) (a00, a01, a10, a11 float32)

// x contains whole 64-element blocks. packed and scales contain four
// consecutive rows with 32 packed bytes and one scale per block per row.
//
//go:noescape
func dotQ4FFNQuadNEON(x []float32, packed []byte, scales []float32) (a, b, c, d float32)

// Both inputs span complete 64-value groups. Packed bytes and scales contain
// four consecutive output rows; each destination receives four FP32 results.
//
//go:noescape
func dotQ4FFNFourNEON(x0, x1 []float32, packed []byte, scales []float32, y0, y1 *[4]float32)

// In each 32-output stripe, walk the prompt eight inputs at a time.
// The final stripe of inputs uses the existing pair and single-row kernels.
// The eligible shapes are multiples of 32 outputs and 64 input columns.
func q4PromptRangeNEON(job fp32Kernel, lo, hi int) {
	w := job.w
	in, out := w.Cols, w.Rows
	stride, groups := in/2, in/q8Block
	panels := (job.n + 7) / 8
	for task := lo; task < hi; task++ {
		tile, row := task/panels, (task%panels)*8
		if row+8 <= job.n {
			x := job.x[row*in : (row+8)*in]
			for o := tile * 32; o < (tile+1)*32; o += 2 {
				dotQ4PromptNEON(x, w.Q4.Values[o*stride:(o+2)*stride], w.Q4.Scales[o*groups:(o+2)*groups],
					job.y[row*out+o:(row+7)*out+o+2], out)
			}
			continue
		}
		for ; row+2 <= job.n; row += 2 {
			pair := fp32Kernel{x: job.x[row*in:], y: job.y[row*out:], w: w, n: 2}
			q4FFNFourRange(&pair, tile, tile+1)
		}
		if row < job.n {
			one := fp32Kernel{x: job.x[row*in:], y: job.y[row*out:], w: w, n: 1}
			linearQ4OutputQuadDirectRange(&one, tile, tile+1)
		}
	}
}

// Eight contiguous input rows, two complete weight rows and a strided
// output slice spanning all eight pairs. out is the output stride in floats.
//
//go:noescape
func dotQ4PromptNEON(x []float32, packed []byte, scales []float32, y []float32, out int)
