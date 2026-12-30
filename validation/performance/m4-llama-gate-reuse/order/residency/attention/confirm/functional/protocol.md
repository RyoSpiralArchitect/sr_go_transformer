# Functional test with synthetic weights

The [ordinary CLI trials](../cli/README.md) stopped on memory guards. No further full-model loads are part of this check. Use a deterministic fixture, compiled separately against the exact two Go runtimes. This is a test of code paths, not a benchmark or a test of trained-model quality. Do not mix it with any timings or use it as evidence of real CLI output agreement.

Keep the Llama dimensions (28 layers, width 3,072, hidden width 8,192, 24 query heads, eight KV heads and 128,256 vocabulary entries) and use FP16 KV. Bound the weight footprint by reusing one immutable block in every layer and giving the input and output heads overlapping views of a sparse packed Q4 table. Use a byte tokenizer with Llama-style BOS and no merges. The test only needs Go and the repository.

Run the ordinary Generate function with 1,024 prompt tokens, greedy sampling, four workers and 64 new tokens. Require the exact same serialized response, 64 IDs with more than one distinct value, and a length stop. Run direct forward checks with synthetic prefixes and verify all logits and the newly written KV rows. Test both sides of each length boundary (1,023, 1,024, 2,047 and 2,048), a two-worker call and a two-token call. Check for the extra scratch page only in the eligible candidate calls using a new workspace in each case.

Use uninstrumented runtime sources, a test-only fixture and default Apple M4 kernels. Run each executable alone with a 1 GiB Go memory target. Store only digests, counts, scratch sizes, source identities and the pass or failure. Keep this outside the ordinary test suite so CI never needs to run full-shape generation.
