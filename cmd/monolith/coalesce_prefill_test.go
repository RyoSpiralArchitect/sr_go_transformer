// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"context"
	"errors"
	"fmt"
	"net/http/httptest"
	"reflect"
	"slices"
	"strings"
	"sync"
	"testing"
)

func TestSharedPromptRows(t *testing.T) {
	for _, n := range []int{1, 2, 8, 15, 16, 17, 31, 32, 63, 64} {
		a := prefillTokens(n, 1)
		b := slices.Clone(a)
		if got := sharedPromptRows(a, b, false, false); got != n {
			t.Fatalf("ordinary chunk of %d shared %d", n, got)
		}
		if sharedPromptRows(a, b, true, false) != 0 || sharedPromptRows(a, b, false, true) != 0 ||
			sharedPromptRows(a, b[:n-1], true, true) != 0 {
			t.Fatalf("unaligned chunks of length %d", n)
		}
		want := 0
		if n >= 16 {
			want = n - 1
		}
		if sharedPromptRows(a, b, true, true) != want {
			t.Fatalf("identical ending of length %d", n)
		}
		for i := range b {
			b[i]++
			got := sharedPromptRows(a, b, true, true)
			if (i == n-1 && got != want) || (i != n-1 && got != 0) || sharedPromptRows(a, b, false, false) != 0 {
				t.Fatalf("length %d, mismatch at %d, shared %d", n, i, got)
			}
			b[i]--
		}
	}
}

// Fill the queue through Stream before starting the actor. Different seeds
// exercise independent sampling after the two final prompt rows.
func TestCoalescePrefillPair(t *testing.T) {
	a := strings.Repeat("a", 63)
	for _, tc := range []struct {
		name, second     string
		disabled         bool
		budget, expected int
	}{
		{"default", a, true, 64, 0},
		{"equal", a, false, 64, 63},
		{"last-token", a[:62] + "b", false, 64, 63},
		{"penultimate", a[:61] + "ba", false, 64, 48},
		{"shorter-tail", a[:62], false, 64, 48},
		{"one-final", a + "b", false, 64, 48},
		{"different-length", a[:31], false, 64, 16},
		{"no-rejoin", a[:15] + "b" + a[16:], false, 64, 16},
		{"different", "b" + a[1:], false, 64, 0},
		{"unequal-chunks", a, false, 31, 0},
	} {
		for _, kv := range []string{"f32", "f16"} {
			t.Run(kv+"/"+tc.name, func(t *testing.T) {
				m := workerTestModel(t, 2)
				m.kvFormat = kv
				cfg := prefixEngineConfig(m)
				cfg.PrefixCacheBytes = 0
				cfg.CoalescePrefill = !tc.disabled
				cfg.TokenBudget = tc.budget
				cfg.PrefillChunk = 16
				e, err := newEngine(m, Tokenizer{}, cfg)
				if err != nil {
					t.Fatal(err)
				}
				ctx := streamTestContext(t)
				var streams [2]*CompletionStream
				var expected [2]Completion
				for i, prompt := range []string{a, tc.second} {
					s := prefixSampling()
					s.Seed += uint64(i)
					expected[i], err = Generate(ctx, m, Tokenizer{}, prompt, s)
					if err != nil {
						t.Fatal(err)
					}
					streams[i], err = e.Stream(ctx, prompt, s)
					if err != nil {
						t.Fatal(err)
					}
				}
				go e.run()
				defer e.Close()
				for i, str := range streams {
					events, result, err := collectTestStream(t, ctx, str)
					if err != nil {
						t.Fatal(err)
					}
					assertStreamParity(t, events, result, expected[i])
					<-str.Released()
				}
				st := e.Stats()
				if st.CoalescedTokens != int64(tc.expected) || st.InputTokens+st.CoalescedTokens != int64(expected[0].PromptTokens+expected[1].PromptTokens) ||
					st.PrefixHits != 0 || st.PrefixBytes != 0 || st.PrefixTokens != 0 || st.KVAllocatedBytes > cfg.CacheBytes ||
					st.Released != 2 || st.Completed != 2 || st.KVReservedBytes != 0 || st.Active != 0 || st.AdmissionUsed != 0 || st.PeakTickTokens > int64(cfg.TokenBudget) {
					t.Fatalf("incorrect accounting %+v", st)
				}
				recorder := httptest.NewRecorder()
				e.Handler().ServeHTTP(recorder, httptest.NewRequest("GET", "/metrics", nil))
				if !strings.Contains(recorder.Body.String(), fmt.Sprintf("monolith_coalesced_tokens_total %d\n", tc.expected)) {
					t.Fatal("missing or incorrect coalescing counter")
				}
			})
		}
	}
}

func TestCoalesceAfterSnapshotAdmission(t *testing.T) {
	m := promptPrefillTestModel(t, "q4")
	m.kvFormat = "f16"
	page := int64(2 * pageTokens * m.Config.KVDim() * m.Config.Layers * 2)
	s := prefixSampling()
	prompt := strings.Repeat("a", 63)
	ids := Tokenizer{}.Encode(prompt, true, false)
	ctx := context.Background()
	warm := m.NewCache()
	defer warm.Close()
	if _, err := m.PrefillBatch(ctx, []*KVCache{warm}, [][]int{ids[:37]}); err != nil {
		t.Fatal(err)
	}
	want, err := Generate(ctx, m, Tokenizer{}, prompt, s)
	if err != nil {
		t.Fatal(err)
	}
	for _, test := range []struct {
		sessions, mutable int
		reuse, rejected   int64
	}{
		{2, 6, 16, 0}, // One full prompt chunk after two identical 37-row restores.
		{2, 5, 0, 1},  // Even an exact match needs a full independent reservation.
		{3, 9, 0, 0},  // The optimization is limited to pairs.
	} {
		t.Run(fmt.Sprintf("%d-sessions-%d-pages", test.sessions, test.mutable), func(t *testing.T) {
			cfg := EngineConfig{MaxBatch: 3, Queue: 3, CacheBytes: int64(test.mutable+2) * page, PrefixCacheBytes: 2 * page, PrefixCacheTail: true, KernelWorkers: 2, CoalescePrefill: true}
			e, err := newEngine(m, Tokenizer{}, cfg)
			if err != nil {
				t.Fatal(err)
			}
			e.prefix.capture(m, warm, ids, 2)
			ctx := streamTestContext(t)
			streams := make([]*CompletionStream, test.sessions)
			for i := range streams {
				streams[i], err = e.Stream(ctx, prompt, s)
				if err != nil {
					t.Fatal(err)
				}
			}
			go e.run()
			defer e.Close()
			for i, str := range streams {
				events, got, err := collectTestStream(t, ctx, str)
				if test.rejected == 1 && i == 1 {
					if !errors.Is(err, ErrBusy) || len(events) != 0 {
						t.Fatal("oversubscribed", err)
					}
				} else {
					if err != nil {
						t.Fatal(err)
					}
					assertStreamParity(t, events, got, want)
				}
				<-str.Released()
			}
			st := e.Stats()
			completed := int64(test.sessions) - test.rejected
			if st.CoalescedTokens != test.reuse || st.PrefixHits != completed || st.PrefixTokens != 37*completed ||
				st.InputTokens+st.CoalescedTokens+st.PrefixTokens != completed*64 ||
				st.Completed != completed || st.Rejected != test.rejected || st.KVReservedBytes != 0 ||
				st.KVAllocatedBytes > cfg.CacheBytes || st.PrefixBytes != 2*page || st.AdmissionUsed != 0 {
				t.Fatal(st)
			}
			if err := e.ClearPrefix(ctx); err != nil || e.Stats().PrefixBytes != 0 {
				t.Fatal("snapshot still borrowed", err)
			}
		})
	}
}

// The wrapped request is staged before the actor starts. Trigger admission,
// invalidation or cancellation at a committed tick, without a timer or a
// production test hook. Wait for release before inspecting either request.
type afterPromptTick struct {
	context.Context
	engine *Engine
	tick   int64
	once   sync.Once
	action func()
}

func (c *afterPromptTick) Err() error {
	if c.engine.stats.Ticks.Load() >= c.tick {
		c.once.Do(c.action)
	}
	return c.Context.Err()
}

func TestCoalesceStaggeredAndInterrupted(t *testing.T) {
	for _, tc := range []struct {
		name     string
		delay    int64
		expected int64
	}{
		{"staggered", 1, 63}, {"late", 2, 0}, {"bos-only", 1, 1},
		{"partial", 1, 15}, {"shorter", 1, 0}, {"longer", 1, 8},
		{"partial-clear", 1, 0}, {"cancel-partial", 1, 8},
		{"clear-at-admission", 1, 0}, {"clear-after-copy", 1, 32}, {"cancel-leader", 1, 32},
		{"clear-before-logits", 1, 63}, {"cancel-before-logits", 1, 63},
	} {
		t.Run(tc.name, func(t *testing.T) {
			m := workerTestModel(t, 2)
			m.kvFormat = "f16"
			page := int64(2 * pageTokens * m.Config.KVDim() * m.Config.Layers * 2)
			cfg := EngineConfig{MaxBatch: 2, Queue: 2, CacheBytes: 6 * page, KernelWorkers: 2, CoalescePrefill: true}
			e, err := newEngine(m, Tokenizer{}, cfg)
			if err != nil {
				t.Fatal(err)
			}
			e.clearPrefix = make(chan chan struct{}, 1)
			ctx := streamTestContext(t)
			s := prefixSampling()
			prompt := strings.Repeat("a", 63)
			other := prompt[:62] + "b"
			switch tc.name {
			case "bos-only":
				other = "c" + prompt[1:]
			case "partial", "partial-clear":
				other = prompt[:14] + "c" + prompt[15:]
			case "shorter":
				other = prompt[:14] + "c" + prompt[15:60]
			case "longer":
				other = prompt[:7] + "c" + prompt[8:] + "a"
			case "cancel-partial":
				other = prompt[:7] + "c" + prompt[8:]
			}
			want, err := Generate(ctx, m, Tokenizer{}, other, s)
			if err != nil {
				t.Fatal(err)
			}
			first, err := e.Stream(ctx, prompt, s)
			if err != nil {
				t.Fatal(err)
			}
			var second *CompletionStream
			var submitErr error
			done := make(chan struct{})
			first.request.Ctx = &afterPromptTick{Context: first.request.Ctx, engine: e, tick: tc.delay, action: func() {
				second, submitErr = e.Stream(ctx, other, s)
				if submitErr != nil {
					return
				}
				if tc.name == "clear-at-admission" || tc.name == "partial-clear" {
					e.clearPrefix <- done
				}
				var tick int64
				switch tc.name {
				case "clear-after-copy", "cancel-leader", "cancel-partial":
					tick = 2
				case "clear-before-logits", "cancel-before-logits":
					tick = 4
				}
				if tick > 0 {
					second.request.Ctx = &afterPromptTick{Context: second.request.Ctx, engine: e, tick: tick, action: func() {
						if strings.HasPrefix(tc.name, "clear-") {
							e.clearPrefix <- done
						} else {
							first.Close()
						}
					}}
				}
			}}
			go e.run()
			defer e.Close()
			select {
			case <-first.Released():
			case <-ctx.Done():
				t.Fatal(ctx.Err())
			}
			_, err = first.Wait()
			canceled := strings.HasPrefix(tc.name, "cancel-")
			if (canceled && !errors.Is(err, context.Canceled)) || (!canceled && err != nil) {
				t.Fatal("unexpected leader result", err)
			}
			if submitErr != nil || second == nil {
				t.Fatal("second request", submitErr)
			}
			select {
			case <-second.Released():
			case <-ctx.Done():
				t.Fatal(ctx.Err())
			}
			got, err := second.Wait()
			if err != nil || !reflect.DeepEqual(got, want) {
				t.Fatal("incorrect follower result", err, got, want)
			}
			if strings.HasPrefix(tc.name, "clear-") || tc.name == "partial-clear" {
				select {
				case <-done:
				default:
					t.Fatal("invalidation not applied")
				}
			}
			st := e.Stats()
			if st.CoalescedTokens != tc.expected || st.Released != 2 || st.KVReservedBytes != 0 || st.KVAllocatedBytes > 6*page ||
				st.Active != 0 || st.AdmissionUsed != 0 || st.Failed != 0 || st.Completed+st.Canceled != 2 {
				t.Fatalf("lifetime or reuse %+v", st)
			}
		})
	}
}

func TestCoalescePartialAdmissionBounds(t *testing.T) {
	m := workerTestModel(t, 2)
	ids := prefillTokens(64, 1)
	a := m.NewCache()
	defer a.Close()
	if _, err := m.PrefillBatch(context.Background(), []*KVCache{a}, [][]int{ids[:16]}); err != nil {
		t.Fatal(err)
	}
	lead := engineSession{Request: &engineRequest{IDs: ids}, Cache: a, Cursor: 16}
	for mismatch := 0; mismatch <= 16; mismatch++ {
		b := m.NewCache()
		other := slices.Clone(ids)
		other[mismatch] ^= 1
		next := engineSession{Request: &engineRequest{IDs: other}, Cache: b}
		e := Engine{Config: EngineConfig{PrefillChunk: 16, TokenBudget: 16}}
		paired := e.alignPrompts(&lead, &next)
		if paired != (mismatch == 16) || next.Cursor != mismatch || b.Pos != mismatch ||
			e.stats.CoalescedTokens.Load() != int64(mismatch) || a.Pos != 16 || lead.Cursor != 16 {
			t.Fatalf("mismatch at %d, paired %t, position %d", mismatch, paired, b.Pos)
		}
		b.Close()
	}
}

func TestCoalescePartialAcrossPage(t *testing.T) {
	for _, format := range []string{"f16", "f32"} {
		t.Run(format, func(t *testing.T) {
			ctx := context.Background()
			m := workerTestModel(t, 2)
			m.kvFormat = format
			a, b, control := m.NewCache(), m.NewCache(), m.NewCache()
			defer a.Close()
			defer b.Close()
			defer control.Close()
			ids := prefillTokens(87, 2)
			other := slices.Clone(ids)
			other[67] ^= 1
			forward := func(c *KVCache, chunk []int) []float32 {
				logits, err := m.PrefillBatch(ctx, []*KVCache{c}, [][]int{chunk})
				if err != nil {
					t.Fatal(err)
				}
				return logits
			}
			forward(a, ids[:59])
			snapshot := prefixSnapshot{includeTail: true}
			snapshot.capture(m, a, ids, 2)
			snapshot.restore(b, other)
			forward(a, ids[59:75])
			lead := engineSession{Request: &engineRequest{IDs: ids}, Cache: a, Cursor: a.Pos}
			next := engineSession{Request: &engineRequest{IDs: other}, Cache: b, Cursor: b.Pos}
			e := Engine{Config: EngineConfig{PrefillChunk: 16, TokenBudget: 16}}
			unchanged := func() {
				t.Helper()
				if e.alignPrompts(&lead, &next) || next.Cursor != 59 || b.Pos != 59 || len(b.Pages) != 2 || e.stats.CoalescedTokens.Load() != 0 {
					t.Fatal("unexpected admission copy")
				}
			}
			other[6] ^= 1
			unchanged() // Restored history does not agree.
			other[6] ^= 1
			e.Config.TokenBudget--
			unchanged()
			e.Config.TokenBudget++
			next.PrefixEpoch++
			unchanged()
			next.PrefixEpoch--
			if e.alignPrompts(&lead, &next) || next.Cursor != 67 || b.Pos != 67 || e.stats.CoalescedTokens.Load() != 8 {
				t.Fatal("expected a one-time eight-row copy without pairing")
			}
			if b.sharedPages != 1 || b.Pages[0] != snapshot.pages[0] || snapshot.borrowers != 1 || len(b.Pages) != 3 {
				t.Fatal("borrowed prefix or private tail lost")
			}
			for _, p := range b.Pages[1:] {
				if slices.Contains(a.Pages, p) || slices.Contains(snapshot.pages, p) {
					t.Fatal("private tail aliases another cache")
				}
			}
			// Compare every plane before writing the suffix. This also checks
			// that the leader's eight rows after divergence were never copied.
			forward(control, other[:67])
			for i, p := range b.Pages {
				exactWorkerFloats(t, p.Data, control.Pages[i].Data)
				if !slices.Equal(p.F16, control.Pages[i].F16) {
					t.Fatal("changed prefix or uncommitted FP16 data")
				}
			}
			a.Close()
			got := forward(b, other[67:])
			want := forward(control, other[67:])
			exactWorkerFloats(t, got, want)
		})
	}
}

func TestCoalesceWithBorrowedPages(t *testing.T) {
	for _, format := range []string{"f32", "f16"} {
		m := workerTestModel(t, 2)
		m.kvFormat = format
		// Fill the final page on continuation before comparing entire pages.
		ids := prefillTokens(128, 1)
		a, b := m.NewCache(), m.NewCache()
		ctx := context.Background()
		if _, err := m.PrefillBatch(ctx, []*KVCache{a}, [][]int{ids[:37]}); err != nil {
			t.Fatal(err)
		}
		snapshot := prefixSnapshot{includeTail: true}
		snapshot.capture(m, a, ids, 2)
		snapshot.restore(b, ids)
		if b.Pos != 37 || b.sharedPages != 1 || b.Pages[0] != snapshot.pages[0] {
			t.Fatal("missing borrowed prefix")
		}
		if _, err := m.PrefillBatch(ctx, []*KVCache{a}, [][]int{ids[37:98]}); err != nil {
			t.Fatal(err)
		}
		b.ensurePages(98)
		// Place a marker just past the committed region to detect an over-copy.
		end := b.Pages[3]
		kd := m.Config.KVDim()
		for i := range end.Data {
			end.Data[i] = 12345
		}
		for i := range end.F16 {
			end.F16[i] = 12345
		}
		b.appendPromptKV(a)
		if b.Pos != 98 || b.Pages[0] != snapshot.pages[0] || snapshot.borrowers != 1 {
			t.Fatal("copy disturbed ownership")
		}
		for i := 1; i < len(b.Pages); i++ {
			if slices.Contains(a.Pages, b.Pages[i]) || slices.Contains(snapshot.pages, b.Pages[i]) {
				t.Fatal("mutable alias")
			}
		}
		for offset := 0; offset < len(end.Data)+len(end.F16); offset += pageTokens * kd {
			for i := offset + 2*kd; i < offset+pageTokens*kd; i++ {
				if format == "f16" && end.F16[i] != 12345 || format == "f32" && end.Data[i] != 12345 {
					t.Fatal("copied beyond commit")
				}
			}
		}
		got, err := m.PrefillBatch(ctx, []*KVCache{a, b}, [][]int{ids[98:], ids[98:]})
		if err != nil {
			t.Fatal(err)
		}
		exactWorkerFloats(t, got[:m.Config.Vocab], got[m.Config.Vocab:])
		for i, p := range b.Pages {
			exactWorkerFloats(t, p.Data, a.Pages[i].Data)
			if !slices.Equal(p.F16, a.Pages[i].F16) {
				t.Fatal("different FP16 page", i)
			}
		}
		b.Close()
		a.Close()
		if snapshot.borrowers != 0 {
			t.Fatal("borrowed pages leaked")
		}
	}
}
