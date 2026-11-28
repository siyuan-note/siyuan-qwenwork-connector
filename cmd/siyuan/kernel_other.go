//go:build !windows

// SiYuan - https://github.com/siyuan-note/siyuan
// Copyright (c) 2020-present, b3log.org
// SPDX-License-Identifier: AGPL-3.0-or-later

package main

// windowsInstallRoots has no meaning outside Windows; the non-Windows branch of
// kernelCandidates uses fixed application paths instead.
func windowsInstallRoots() []string {
	return nil
}
