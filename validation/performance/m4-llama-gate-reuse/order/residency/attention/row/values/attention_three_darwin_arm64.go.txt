//go:build !purego

// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

func init() {
	if arm64FusedMulAdd {
		attentionThreeValuePage = attentionThreeValuePageNEON
	}
}

//go:noescape
func attentionThreeValuePageNEON(values *uint16, strideBytes, rows int, out, s0, s1, s2 *float32)
