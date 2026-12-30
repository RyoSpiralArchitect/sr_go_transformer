//go:build !purego

// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

func init() {
	if arm64FusedMulAdd {
		attentionThreeKeyPage = attentionThreeKeyPageNEON
	}
}

//go:noescape
func attentionThreeKeyPageNEON(keys *uint16, strideBytes, rows int, q, s0, s1, s2 *float32, scale float32)
