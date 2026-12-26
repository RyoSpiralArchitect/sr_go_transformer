# Maximum page copy and zero page copy

Measure one joined kernel as a diagnostic after the ordinary panel.
Use Llama 3.2 3B layer zero at position 1,023 (31 earlier rows in the
current page) and 1,024 (empty page). Obtain the real last input
token from the original corpus and the next token from the snapshot's
first greedy ID. Load only their Q8 embedding rows, input RMSNorm and
three Q4 projections. Read the layer's FP16 history directly from the
same verified parent. Reconstruct the normalized inputs and rotary
transforms. Require the regenerated position 1,023 K and V to match
the frozen page before timing. Use the separate projection, RoPE,
store and attention path as the bitwise oracle for both positions.

Use the same runtime source as the four-arm comparison and one
four-worker blocking executor. Warm each combination, then run all
24 orders at both positions, alternating which position goes first.
For each observation time 32 repetitions of that layer on the same
input. Check all Q, K, V, A and row bits outside the interval. Require
one dispatch per repetition and the expected retained bytes. Check
AC, normal power, free memory and swap-outs before and during the run.
No full model allocation. Exclude setup and all warmups. Report paired
elapsed and CPU medians against F, wins, both order strata and both
halves. No candidate selection from this diagnostic.

The contrast changes input, position, address, stride and the length
of the scalar remainder in addition to the prior-row copy count.
This measures two realistic boundary cases. It cannot isolate raw
memory bandwidth or predict whole-model performance.
