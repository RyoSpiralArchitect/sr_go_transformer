// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0
package main

import (
	"bufio"
	"context"
	"fmt"
	"io"
	"math"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestServeCompletionTimeout(t *testing.T) {
	maxTimeout := time.Duration(math.MaxInt64) - completionReadTimeout - completionWriteGrace
	for _, value := range []string{"0s", "-1s", (maxTimeout + 1).String(), "9223372036854775807ns"} {
		if err := runServe(context.Background(), []string{"-request-timeout", value}, true); err == nil || !strings.Contains(err.Error(), "-request-timeout") {
			t.Fatalf("timeout %s: %v", value, err)
		}
	}
	for _, args := range [][]string{nil, {"-request-timeout", "30m"}, {"-request-timeout", maxTimeout.String()}} {
		if err := runServe(context.Background(), args, true); err != nil {
			t.Fatal(err)
		}
	}
	server, err := newCompletionServer("", defaultCompletionTimeout, completionReadTimeout, completionWriteGrace)
	if err != nil || server.ReadTimeout != 10*time.Second || server.WriteTimeout != 2*time.Minute+15*time.Second {
		t.Fatalf("default server timeouts: %+v, %v", server, err)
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

func TestServeCompletionAfterSlowBody(t *testing.T) {
	const timeout, grace = 250 * time.Millisecond, 10 * time.Millisecond
	e, err := NewEngine(testModel(t), Tokenizer{}, EngineConfig{MaxBatch: 1, Queue: 2, CacheBytes: 1 << 20})
	if err != nil {
		t.Fatal(err)
	}
	defer e.Close()
	server, err := newCompletionServer("", timeout, 4*time.Second, grace)
	if err != nil {
		t.Fatal(err)
	}
	server.Handler = e.handlerWithCompletionTimeout(timeout)
	srv := httptest.NewUnstartedServer(nil)
	srv.Config = server
	srv.Start()
	defer srv.Close()

	conn, err := net.DialTimeout("tcp", srv.Listener.Addr().String(), time.Second)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	if err := conn.SetDeadline(time.Now().Add(5 * time.Second)); err != nil {
		t.Fatal(err)
	}
	const body = `{"prompt":"a","max_tokens":1}`
	if _, err := fmt.Fprintf(conn, "POST /v1/completions HTTP/1.1\r\nHost: test\r\nExpect: 100-continue\r\nContent-Length: %d\r\n\r\n", len(body)); err != nil {
		t.Fatal(err)
	}
	reader := bufio.NewReader(conn)
	response, err := http.ReadResponse(reader, nil)
	if err != nil {
		t.Fatal(err)
	}
	response.Body.Close()
	if response.StatusCode != http.StatusContinue {
		t.Fatalf("expected server to start reading the body, got %s", response.Status)
	}
	// The old transport deadline expired while the handler was reading.
	time.Sleep(timeout + 2*grace)
	if _, err := io.WriteString(conn, body); err != nil {
		t.Fatal(err)
	}
	response, err = http.ReadResponse(reader, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer response.Body.Close()
	if response.StatusCode != http.StatusOK {
		t.Fatalf("completion after slow body: %s", response.Status)
	}
}
