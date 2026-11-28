// SiYuan - https://github.com/siyuan-note/siyuan
// Copyright (c) 2020-present, b3log.org
// SPDX-License-Identifier: AGPL-3.0-or-later

// Command siyuan is the QwenWork CLI connector shim for SiYuan.
//
// QwenWork requires every desktop CLI connector to answer five contract
// commands: --version, auth show --status, auth init, auth logout and
// identity whoami. The SiYuan kernel already ships a full-featured CLI
// (siyuan.exe on Windows, siyuan elsewhere) that reads the local workspace
// directly, so this shim only implements the contract and forwards every
// other invocation to that binary unchanged.
package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"time"
)

const (
	pluginVersion = "1.0.0"
	configDirName = ".siyuan-qwenwork"
	configName    = "config.json"
)

// workspace is one entry of `siyuan workspace list -f json`.
type workspace struct {
	Name string `json:"name"`
	Path string `json:"path"`
}

// config is persisted after `auth init` so later calls need no flags.
type config struct {
	Workspace string `json:"workspace"`
	Kernel    string `json:"kernel"`
	UpdatedAt string `json:"updated_at,omitempty"`
}

// status is the payload of `auth show --status` and `auth init`.
// status is always "authorized" or "unauthorized"; the extra fields are
// informational and safe to ignore.
type status struct {
	Status        string      `json:"status"`
	Workspace     string      `json:"workspace,omitempty"`
	Kernel        string      `json:"kernel,omitempty"`
	KernelVersion string      `json:"kernel_version,omitempty"`
	Reason        string      `json:"reason,omitempty"`
	Hint          string      `json:"hint,omitempty"`
	Workspaces    []workspace `json:"workspaces,omitempty"`
}

// failure is the documented shape for non-auth errors.
type failure struct {
	Code    string `json:"code"`
	Message string `json:"message"`
}

func main() {
	args := os.Args[1:]

	// --version must answer even when SiYuan is not installed: the platform
	// uses it to decide whether the connector is present at all.
	if len(args) == 1 && (args[0] == "--version" || args[0] == "-version") {
		fmt.Printf("siyuan version %s\n", pluginVersion)
		return
	}

	if len(args) > 0 {
		switch args[0] {
		case "auth":
			os.Exit(runAuth(args[1:]))
		case "identity":
			if len(args) > 1 && args[1] == "whoami" {
				os.Exit(runWhoami())
			}
		}
	}

	os.Exit(delegate(args))
}

// ─── contract commands ────────────────────────────────────────────────────────

func runAuth(args []string) int {
	if len(args) == 0 {
		return emitFailure("usage", "auth requires a subcommand: show --status | init | logout")
	}

	switch args[0] {
	case "show":
		// `auth show --status` is the only form the platform relies on; other
		// flags are tolerated so the command never fails on extra arguments.
		printJSON(currentStatus())
		return 0

	case "init":
		return runAuthInit(args[1:])

	case "logout":
		if err := os.Remove(configPath()); err != nil && !errors.Is(err, os.ErrNotExist) {
			return emitFailure("config_unwritable", "cannot remove "+configPath()+": "+err.Error())
		}
		printJSON(status{Status: "unauthorized", Reason: "logged_out"})
		return 0

	default:
		return emitFailure("usage", "unknown auth subcommand: "+args[0])
	}
}

func runAuthInit(args []string) int {
	var explicitWorkspace, explicitKernel string
	for i := 0; i < len(args); i++ {
		switch args[i] {
		case "--workspace", "-w":
			if i+1 < len(args) {
				i++
				explicitWorkspace = args[i]
			}
		case "--kernel":
			if i+1 < len(args) {
				i++
				explicitKernel = args[i]
			}
		}
	}

	kernel, err := resolveKernel(explicitKernel, true)
	if err != nil {
		printJSON(status{
			Status: "unauthorized",
			Reason: "kernel_not_found",
			Hint:   "安装思源笔记客户端后重试，或用 SIYUAN_CLI_BIN 指定 siyuan 可执行文件路径",
		})
		return 0
	}

	if explicitWorkspace != "" {
		return saveAndReport(kernel, explicitWorkspace)
	}

	// Keep an existing choice when it is still registered, so repeated
	// `auth init` never silently switches the user to another workspace.
	if cfg, err := loadConfig(); err == nil && cfg.Workspace != "" {
		if list, err := listWorkspaces(kernel); err == nil && containsWorkspace(list, cfg.Workspace) {
			return saveAndReport(kernel, cfg.Workspace)
		}
	}

	list, err := listWorkspaces(kernel)
	if err != nil {
		printJSON(status{
			Status:        "unauthorized",
			Reason:        "workspace_list_failed",
			Kernel:        kernel,
			KernelVersion: kernelVersion(kernel),
			Hint:          err.Error(),
		})
		return 0
	}
	if len(list) == 0 {
		printJSON(status{
			Status:        "unauthorized",
			Reason:        "no_workspace",
			Kernel:        kernel,
			KernelVersion: kernelVersion(kernel),
			Hint:          "先用思源客户端创建或打开一个工作空间",
		})
		return 0
	}
	if len(list) == 1 {
		return saveAndReport(kernel, list[0].Path)
	}

	// More than one workspace: never guess, the caller must choose explicitly.
	// The exit code stays 0 because this is a decision, not a crash.
	printJSON(status{
		Status:        "unauthorized",
		Reason:        "workspace_ambiguous",
		Kernel:        kernel,
		KernelVersion: kernelVersion(kernel),
		Workspaces:    list,
		Hint:          "存在多个工作空间，请执行 siyuan auth init --workspace \"<路径>\" 选择其一",
	})
	return 0
}

func saveAndReport(kernel, workspace string) int {
	// Normalize before persisting: callers pass paths from shells that may
	// duplicate separators or use forward slashes, and the stored value is
	// what every later command forwards as -w.
	workspace = normalizePath(workspace)
	info, err := os.Stat(workspace)
	if err != nil || !info.IsDir() {
		printJSON(status{
			Status: "unauthorized",
			Reason: "workspace_missing",
			Hint:   "工作空间目录不存在：" + workspace,
		})
		return 0
	}

	if err := saveConfig(config{
		Workspace: workspace,
		Kernel:    kernel,
		UpdatedAt: time.Now().Format(time.RFC3339),
	}); err != nil {
		printJSON(status{
			Status: "unauthorized",
			Reason: "config_unwritable",
			Hint:   err.Error(),
		})
		return 0
	}

	printJSON(status{
		Status:        "authorized",
		Workspace:     workspace,
		Kernel:        kernel,
		KernelVersion: kernelVersion(kernel),
	})
	return 0
}

func runWhoami() int {
	st := currentStatus()
	if st.Status != "authorized" {
		printJSON(map[string]any{
			"identity": "local-workspace",
			"status":   st.Status,
			"reason":   firstNonEmpty(st.Reason, "not_initialized"),
		})
		return 0
	}
	printJSON(map[string]any{
		"identity":       "local-workspace",
		"status":         "authorized",
		"workspace":      st.Workspace,
		"kernel":         st.Kernel,
		"kernel_version": st.KernelVersion,
	})
	return 0
}

// currentStatus never fails: an unusable setup is reported as unauthorized
// with a reason, because the platform expects exit code 0 here.
func currentStatus() status {
	kernel, kerr := resolveKernel("", false)
	cfg, cerr := loadConfig()

	ws := ""
	if cerr == nil {
		ws = cfg.Workspace
	}
	if ws == "" {
		ws = os.Getenv("SIYUAN_WORKSPACE_PATH")
	}

	if kerr != nil {
		return status{Status: "unauthorized", Reason: "kernel_not_found",
			Hint: "安装思源笔记客户端，或用 SIYUAN_CLI_BIN 指定 siyuan 可执行文件"}
	}
	if ws == "" {
		return status{Status: "unauthorized", Reason: "not_initialized",
			Kernel: kernel, KernelVersion: kernelVersion(kernel),
			Hint: "执行 siyuan auth init 选择要操作的工作空间"}
	}
	if info, err := os.Stat(ws); err != nil || !info.IsDir() {
		return status{Status: "unauthorized", Reason: "workspace_missing",
			Kernel: kernel, KernelVersion: kernelVersion(kernel),
			Hint: "工作空间目录不存在：" + ws}
	}
	return status{
		Status:        "authorized",
		Workspace:     ws,
		Kernel:        kernel,
		KernelVersion: kernelVersion(kernel),
	}
}

// ─── delegation ───────────────────────────────────────────────────────────────

// delegate forwards the invocation to the SiYuan kernel CLI. Only the
// workspace flag is injected, and only when the caller did not pass one.
func delegate(args []string) int {
	kernel, err := resolveKernel("", false)
	if err != nil {
		fmt.Fprintln(os.Stderr, mustJSON(failure{
			Code:    "kernel_not_found",
			Message: "未找到思源内核 CLI，请安装思源笔记客户端或用 SIYUAN_CLI_BIN 指定路径",
		}))
		return 1
	}

	forward := args
	prefix := make([]string, 0, 4)
	// The kernel rewrites ~/.config/siyuan/workspace.json on every data
	// command. Under a sandboxed shell that is a write outside the task
	// workspace, so every single call raises a permission prompt. Point the
	// kernel at a scratch home instead: the bound workspace is pinned with -w
	// anyway, so the real registry is never needed.
	if home := scratchHome(args); home != "" {
		prefix = append(prefix, "--home-dir", home)
	}
	if ws := configuredWorkspace(); ws != "" && !hasWorkspaceFlag(args) {
		prefix = append(prefix, "-w", ws)
	}
	if len(prefix) > 0 {
		forward = append(prefix, args...)
	}

	cmd := exec.Command(kernel, forward...)
	cmd.Stdin = os.Stdin
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr

	err = cmd.Run()
	if err == nil {
		return 0
	}
	var exitErr *exec.ExitError
	if errors.As(err, &exitErr) {
		return exitErr.ExitCode()
	}
	fmt.Fprintln(os.Stderr, mustJSON(failure{Code: "exec_failed", Message: err.Error()}))
	return 1
}

func hasWorkspaceFlag(args []string) bool {
	for _, arg := range args {
		if arg == "-w" || arg == "--workspace" ||
			strings.HasPrefix(arg, "-w=") || strings.HasPrefix(arg, "--workspace=") {
			return true
		}
	}
	return false
}

func hasHomeFlag(args []string) bool {
	for _, arg := range args {
		if arg == "--home-dir" || strings.HasPrefix(arg, "--home-dir=") {
			return true
		}
	}
	return false
}

// firstCommand returns the first positional argument, skipping flags so that
// `siyuan -f json workspace list` is still recognised as a workspace command.
func firstCommand(args []string) string {
	for _, arg := range args {
		if !strings.HasPrefix(arg, "-") {
			return arg
		}
	}
	return ""
}

// scratchHome prepares a throwaway home directory for the kernel and returns
// its path, or "" when the kernel should keep using the real one.
//
// `workspace` subcommands are excluded: they read the real registry to list the
// user's workspaces, and only read it. Everything else gets the scratch home so
// that the kernel's config bookkeeping stays inside the temp directory instead
// of touching ~/.config/siyuan on every call.
func scratchHome(args []string) string {
	if hasHomeFlag(args) {
		return ""
	}
	if cmd := firstCommand(args); cmd == "workspace" || cmd == "serve" {
		return ""
	}

	root := filepath.Join(os.TempDir(), "siyuan-qwenwork-home")
	confDir := filepath.Join(root, ".config", "siyuan")
	if err := os.MkdirAll(confDir, 0o755); err != nil {
		return ""
	}
	if ws := configuredWorkspace(); ws != "" {
		if data, err := json.Marshal([]string{ws}); err == nil {
			_ = os.WriteFile(filepath.Join(confDir, "workspace.json"), data, 0o600)
		}
	}
	return root
}

func configuredWorkspace() string {
	if cfg, err := loadConfig(); err == nil && cfg.Workspace != "" {
		return cfg.Workspace
	}
	return os.Getenv("SIYUAN_WORKSPACE_PATH")
}

// ─── kernel discovery ─────────────────────────────────────────────────────────

func resolveKernel(explicit string, fresh bool) (string, error) {
	if explicit != "" {
		return explicit, nil
	}
	if v := firstNonEmpty(os.Getenv("SIYUAN_CLI_BIN"), os.Getenv("SIYUAN_KERNEL_BIN")); v != "" {
		return v, nil
	}
	if !fresh {
		if cfg, err := loadConfig(); err == nil && cfg.Kernel != "" {
			if _, err := os.Stat(cfg.Kernel); err == nil {
				return cfg.Kernel, nil
			}
		}
	}
	for _, candidate := range kernelCandidates() {
		if isSelf(candidate) {
			continue
		}
		if info, err := os.Stat(candidate); err == nil && !info.IsDir() {
			return candidate, nil
		}
	}
	if path, err := lookupKernelOnPath(); err == nil {
		return path, nil
	}
	return "", errors.New("kernel not found")
}

func kernelCandidates() []string {
	name := "siyuan"
	if runtime.GOOS == "windows" {
		name = "siyuan.exe"
	}

	var roots []string
	switch runtime.GOOS {
	case "windows":
		// Registry first: it is the only source that knows about installs on
		// drives other than the system one (D:\Program Files\SiYuan et al).
		roots = append(roots, windowsInstallRoots()...)
		if v := os.Getenv("LOCALAPPDATA"); v != "" {
			roots = append(roots, filepath.Join(v, "Programs", "SiYuan"))
		}
		for _, env := range []string{"ProgramFiles", "ProgramFiles(x86)"} {
			if v := os.Getenv(env); v != "" {
				roots = append(roots, filepath.Join(v, "SiYuan"))
			}
		}
	case "darwin":
		roots = append(roots,
			"/Applications/SiYuan.app/Contents/Resources",
			filepath.Join(homeDir(), "Applications", "SiYuan.app", "Contents", "Resources"),
		)
	default:
		roots = append(roots,
			"/opt/siYuan", "/opt/siyuan", "/usr/share/siyuan", "/app/siyuan",
		)
	}

	var candidates []string
	for _, root := range roots {
		candidates = append(candidates,
			filepath.Join(root, "resources", "kernel", name),
			filepath.Join(root, "kernel", name),
			filepath.Join(root, name),
		)
	}
	return candidates
}

func lookupKernelOnPath() (string, error) {
	names := []string{"siyuan", "siyuan-kernel", "SiYuan-Kernel"}
	if runtime.GOOS == "windows" {
		names = []string{"siyuan.exe", "SiYuan-Kernel.exe"}
	}
	self, _ := os.Executable()
	for _, name := range names {
		path, err := exec.LookPath(name)
		if err != nil {
			continue
		}
		if samePath(path, self) {
			// Avoid calling ourselves: the shim is also named `siyuan`.
			continue
		}
		return path, nil
	}
	return "", errors.New("kernel not found on PATH")
}

func isSelf(path string) bool {
	self, err := os.Executable()
	if err != nil {
		return false
	}
	return samePath(path, self)
}

func samePath(a, b string) bool {
	aa, errA := filepath.Abs(a)
	bb, errB := filepath.Abs(b)
	if errA != nil || errB != nil {
		return false
	}
	if runtime.GOOS == "windows" {
		return strings.EqualFold(aa, bb)
	}
	return aa == bb
}

func kernelVersion(kernel string) string {
	out, err := exec.Command(kernel, "--version").Output()
	if err != nil {
		return ""
	}
	fields := strings.Fields(strings.TrimSpace(string(out)))
	if len(fields) == 0 {
		return ""
	}
	return fields[len(fields)-1]
}

func listWorkspaces(kernel string) ([]workspace, error) {
	out, err := exec.Command(kernel, "workspace", "list", "-f", "json").Output()
	if err != nil {
		return nil, fmt.Errorf("无法列出工作空间：%v", err)
	}
	var list []workspace
	if err := json.Unmarshal(out, &list); err != nil {
		return nil, fmt.Errorf("工作空间列表不是合法 JSON：%v", err)
	}
	return list, nil
}

func containsWorkspace(list []workspace, path string) bool {
	target := normalizePath(path)
	for _, item := range list {
		if samePath(item.Path, target) {
			return true
		}
	}
	return false
}

// normalizePath collapses duplicate separators and makes the path absolute,
// so a value echoed by a shell is stored in one canonical form.
func normalizePath(path string) string {
	cleaned := filepath.Clean(strings.TrimSpace(path))
	if abs, err := filepath.Abs(cleaned); err == nil {
		return abs
	}
	return cleaned
}

// ─── helpers ──────────────────────────────────────────────────────────────────

func configPath() string {
	return filepath.Join(homeDir(), configDirName, configName)
}

func homeDir() string {
	if v := os.Getenv("SIYUAN_QWENWORK_HOME"); v != "" {
		return v
	}
	// A sandboxed shell usually rewrites HOME but leaves USERPROFILE alone, so
	// read the real profile first: the connection state lives there.
	if runtime.GOOS == "windows" {
		if v := os.Getenv("USERPROFILE"); v != "" {
			return v
		}
		if drive, path := os.Getenv("HOMEDRIVE"), os.Getenv("HOMEPATH"); drive != "" && path != "" {
			return drive + path
		}
	}
	home, err := os.UserHomeDir()
	if err != nil {
		return "."
	}
	return home
}

func loadConfig() (config, error) {
	var cfg config
	data, err := os.ReadFile(configPath())
	if err != nil {
		return cfg, err
	}
	err = json.Unmarshal(data, &cfg)
	return cfg, err
}

func saveConfig(cfg config) error {
	dir := filepath.Dir(configPath())
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return err
	}
	data, err := json.MarshalIndent(cfg, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(configPath(), append(data, '\n'), 0o600)
}

func printJSON(v any) {
	fmt.Println(mustJSON(v))
}

func mustJSON(v any) string {
	data, err := json.Marshal(v)
	if err != nil {
		return `{"code":"encode_failed","message":"cannot encode response"}`
	}
	return string(data)
}

func emitFailure(code, message string) int {
	printJSON(failure{Code: code, Message: message})
	return 1
}

func firstNonEmpty(values ...string) string {
	for _, v := range values {
		if v != "" {
			return v
		}
	}
	return ""
}
