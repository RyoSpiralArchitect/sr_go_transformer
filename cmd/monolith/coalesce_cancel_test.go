// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"context"
	"errors"
	"reflect"
	"strings"
	"testing"
)

// Cancel the follower after the actor copies the second chunk, but before
// it consumes that request's result. The copy already used its private KV.
func TestCoalesceCanceledFollowerCountsCommittedCopy(t *testing.T) {
	m := workerTestModel(t, 2)
	m.kvFormat = "f16"
	page := int64(2 * pageTokens * m.Config.KVDim() * m.Config.Layers * 2)
	cfg := EngineConfig{MaxBatch: 2, Queue: 2, CacheBytes: 6 * page, KernelWorkers: 2, CoalescePrefill: true}
	e, err := newEngine(m, Tokenizer{}, cfg)
	if err != nil {
		t.Fatal(err)
	}
	ctx := streamTestContext(t)
	prompt, sampling := strings.Repeat("a", 63), prefixSampling()
	want, err := Generate(ctx, m, Tokenizer{}, prompt, sampling)
	if err != nil {
		t.Fatal(err)
	}
	first, err := e.Stream(ctx, prompt, sampling)
	if err != nil {
		t.Fatal(err)
	}
	var second *CompletionStream
	var submitErr error
	first.request.Ctx = &afterPromptTick{Context: first.request.Ctx, engine: e, tick: 1, action: func() {
		second, submitErr = e.Stream(ctx, prompt, sampling)
		if submitErr == nil {
			second.request.Ctx = &afterPromptTick{Context: second.request.Ctx, engine: e, tick: 2, action: second.Close}
		}
	}}
	go e.run()
	defer e.Close()
	select {
	case <-first.Released():
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	if got, err := first.Wait(); err != nil || !reflect.DeepEqual(got, want) {
		t.Fatal("leader result", err, got, want)
	}
	if submitErr != nil || second == nil {
		t.Fatal("second request", submitErr)
	}
	select {
	case <-second.Released():
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	if _, err := second.Wait(); !errors.Is(err, context.Canceled) {
		t.Fatal("follower result", err)
	}
	st := e.Stats()
	if st.CoalescedTokens != 32 || st.InputTokens != 64 || st.Completed != 1 || st.Canceled != 1 ||
		st.Released != 2 || st.KVReservedBytes != 0 || st.Active != 0 || st.AdmissionUsed != 0 {
		t.Fatalf("committed 16 rows at admission and 16 on the next tick: %+v", st)
	}
}
