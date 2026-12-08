//go:build !purego

// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0

package main

func init() {
	if arm64FusedMulAdd {
		attentionSevenKeys = scoreSevenKeys
	}
}

func scoreSevenKeys(q []float32, pages []*kvPage, base, stride int, s0, s1, s2, s3 []float32) {
	var packed [64][4]float32
	for j := range packed {
		packed[j][0], packed[j][1], packed[j][2] = q[j], q[64+j], q[128+j]
		if s3 != nil {
			packed[j][3] = q[192+j]
		}
	}
	var sums [pageTokens][4]float32
	for n, page := range pages {
		start := n * pageTokens
		rows := min(pageTokens, len(s0)-start)
		sevenKeyPage(&packed, &page.F16[base], 2*stride, rows, &sums)
		for j, v := range sums[:rows] {
			i := start + j
			s0[i], s1[i], s2[i] = v[0]*0.125, v[1]*0.125, v[2]*0.125
			if s3 != nil {
				s3[i] = v[3] * 0.125
			}
		}
	}
}

//go:noescape
func sevenKeyPage(packed *[64][4]float32, keys *uint16, strideBytes, rows int, sums *[pageTokens][4]float32)
