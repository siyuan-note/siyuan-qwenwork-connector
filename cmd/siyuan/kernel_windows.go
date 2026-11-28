//go:build windows

// SiYuan - https://github.com/siyuan-note/siyuan
// Copyright (c) 2020-present, b3log.org
// SPDX-License-Identifier: AGPL-3.0-or-later

package main

import (
	"path/filepath"
	"strings"

	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/registry"
)

// windowsInstallRoots locates SiYuan install directories without spawning any
// external program. Shelling out to reg.exe or where.exe is unreliable: security
// products block those binaries, and GUI-launched clients often inherit a PATH
// without the SiYuan directory.
//
// The uninstall entry covers custom install paths; the fixed-drive scan covers
// installations whose uninstall entry is missing or was written by an older
// installer. Only DRIVE_FIXED volumes are touched so a disconnected network
// drive cannot stall the call.
func windowsInstallRoots() []string {
	var roots []string
	seen := map[string]bool{}
	add := func(dir string) {
		dir = strings.TrimSpace(dir)
		if dir == "" {
			return
		}
		key := strings.ToLower(filepath.Clean(dir))
		if seen[key] {
			return
		}
		seen[key] = true
		roots = append(roots, dir)
	}

	const uninstallKey = `Software\Microsoft\Windows\CurrentVersion\Uninstall\SiYuan`
	for _, hive := range []registry.Key{registry.CURRENT_USER, registry.LOCAL_MACHINE} {
		for _, view := range []uint32{registry.WOW64_64KEY, registry.WOW64_32KEY} {
			key, err := registry.OpenKey(hive, uninstallKey, registry.READ|view)
			if err != nil {
				continue
			}
			icon, _, err := key.GetStringValue("DisplayIcon")
			key.Close()
			if err != nil {
				continue
			}
			// DisplayIcon may carry an index suffix: "C:\...\SiYuan.exe",0
			if i := strings.Index(icon, `",`); i > 0 {
				icon = icon[:i]
			}
			add(filepath.Dir(strings.Trim(icon, `"`)))
		}
	}

	if mask, err := windows.GetLogicalDrives(); err == nil {
		for i := 0; i < 26; i++ {
			if mask&(1<<uint(i)) == 0 {
				continue
			}
			root := string(rune('A'+i)) + `:\`
			ptr, err := windows.UTF16PtrFromString(root)
			if err != nil || windows.GetDriveType(ptr) != windows.DRIVE_FIXED {
				continue
			}
			for _, sub := range []string{
				`Program Files\SiYuan`,
				`Program Files (x86)\SiYuan`,
				`SiYuan`,
				`Apps\SiYuan`,
			} {
				add(root + sub)
			}
		}
	}
	return roots
}
