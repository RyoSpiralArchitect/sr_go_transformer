// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0
package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestServeCompletionTimeout(t *testing.T) {
	for _, value := range []string{"0s", "-1s", "9223372036854775807ns"} {
		if err := runServe(context.Background(), []string{"-request-timeout", value}, true); err == nil || !strings.Contains(err.Error(), "-request-timeout") {
			t.Fatalf("timeout %s: %v", value, err)
		}
	}
	if err := runServe(context.Background(), []string{"-request-timeout", "30m"}, true); err != nil {
		t.Fatal(err)
	}
	e, err := NewEngine(testModel(t), Tokenizer{}, EngineConfig{MaxBatch: 1, Queue: 2, CacheBytes: 1 << 20})
	if err != nil {
		t.Fatal(err)
	}
	defer e.Close()
	for _, stream := range []string{"false", "true"} {
		r := httptest.NewRequest("POST", "/v1/completions", strings.NewReader(`{"prompt":"a","max_tokens":1,"stream":`+stream+`}`))
		w := httptest.NewRecorder()
		e.handlerWithCompletionTimeout(time.Nanosecond).ServeHTTP(w, r)
		if w.Code != http.StatusRequestTimeout || !strings.Contains(w.Body.String(), `"code":"timeout"`) {
			t.Fatalf("stream=%s: %d %s", stream, w.Code, w.Body)
		}
	}
}
