// Merope.app's main executable (Contents/MacOS/Merope): the app's identity for macOS privacy (TCC).
//
// Why (findings/16-mac-native.md §1): the old Contents/MacOS/Merope was a bash script that ended with
// `exec .venv/bin/python -m merope.main`. After that exec the process macOS asks about was uv's Python binary in
// Application Support, so Screen Recording, Accessibility and the rest were listed and stored as "Python 3.12", and a
// grant given to "Merope" never reached her: screenshots came back as wallpaper only.
//
// Now this signed Mach-O is CFBundleExecutable, and Python only ever runs *inside* it:
//   (no arguments)            launched by Finder/Dock/`open`: sets MEROPE_HOST / MEROPE_APP and execs the bash
//                             launcher (Contents/MacOS/merope-launch: setup, single instance, crash dialog), which
//                             execs this binary again with `-m merope.main`. Same pid all along, so the app macOS
//                             launched is the one that asks.
//   (python arguments)        `Merope -m merope.main`, `Merope -m merope.fx`, `Merope -c ...`: loads the venv's
//                             libpython into this process (dlopen + Py_BytesMain), so sys.executable is this binary
//                             and every child Merope starts through sys.executable (the overlay, restarts, helpers)
//                             carries the same identity. Without a libpython it runs .venv/bin/python as a CHILD
//                             (never exec), so this process stays the "responsible" one macOS asks about.
//   --merope-probe [--sck]    prints the permission state as JSON (CGPreflightScreenCaptureAccess, then, with
//                             --sck, an SCShareableContent probe: preflight can say "no" on newer macOS while
//                             access is on), plus Microphone, Accessibility, Input Monitoring and Automation.
//   --merope-request <what>   asks the system once: screen | microphone | accessibility | input | automation.
//
// Built by the release workflow (arm64 + x86_64, macOS 12+, ScreenCaptureKit weak-linked) and signed with
// packaging/mac/Merope.entitlements. The Python side is merope/mac_identity.py and merope/mac_screen_perm.py.
import AVFoundation
import ApplicationServices
import CoreGraphics
import Darwin
import Foundation
import ScreenCaptureKit

let bundlePath = Bundle.main.bundlePath
let hostPath = Bundle.main.executablePath ?? CommandLine.arguments[0]
let appSupport = NSHomeDirectory() + "/Library/Application Support/Merope"

func say(_ s: String) { FileHandle.standardError.write(("[merope-host] " + s + "\n").data(using: .utf8)!) }

// ------------------------------------------------------------------------------------------------- exec helpers
func cStrings(_ a: [String]) -> [UnsafeMutablePointer<CChar>?] { a.map { strdup($0) } + [nil] }

func execOrDie(_ path: String, _ argv: [String]) -> Never {
    let c = cStrings(argv)
    _ = c.withUnsafeBufferPointer { execv(path, $0.baseAddress) }
    say("couldn't start \(path): \(String(cString: strerror(errno)))")
    exit(127)
}

// ------------------------------------------------------------------------------------------------- python
/// pyvenv.cfg as a dictionary ("home", "version_info", ...).
func readPyvenv(_ venv: String) -> [String: String] {
    guard let text = try? String(contentsOfFile: venv + "/pyvenv.cfg", encoding: .utf8) else { return [:] }
    var out: [String: String] = [:]
    for line in text.split(separator: "\n") {
        guard let eq = line.firstIndex(of: "=") else { continue }
        let k = line[..<eq].trimmingCharacters(in: .whitespaces)
        let v = line[line.index(after: eq)...].trimmingCharacters(in: .whitespaces)
        out[k] = v
    }
    return out
}

/// (prefix, libpython path) of the interpreter the venv was made from, or nil.
func findLibPython(_ venv: String) -> (String, String)? {
    let cfg = readPyvenv(venv)
    guard let home = cfg["home"], !home.isEmpty else { return nil }
    let prefix = (home as NSString).deletingLastPathComponent   // home is <prefix>/bin
    let lib = prefix + "/lib"
    let parts = (cfg["version_info"] ?? cfg["version"] ?? "").split(separator: ".")
    if parts.count >= 2 {
        let p = "\(lib)/libpython\(parts[0]).\(parts[1]).dylib"
        if FileManager.default.fileExists(atPath: p) { return (prefix, p) }
    }
    let names = (try? FileManager.default.contentsOfDirectory(atPath: lib)) ?? []
    if let n = names.sorted().last(where: { $0.hasPrefix("libpython3") && $0.hasSuffix(".dylib") }) {
        return (prefix, lib + "/" + n)
    }
    return nil
}

/// Interpreter options: -E and -I would make Python ignore PYTHONHOME / PYTHONPATH, which the embedded
/// interpreter needs to find its library and the venv, so -E is dropped and -I becomes -s -P (no user site, no
/// script folder on sys.path). Everything from -m / -c / the script on is passed as it is.
/// (Mirrored by merope/mac_identity.py embedded_args, which the tests check.)
func embeddedArgs(_ a: [String]) -> [String] {
    var out: [String] = []
    var i = 0
    while i < a.count {
        let s = a[i]
        if s == "-m" || s == "-c" || s == "-" || s == "--" || !s.hasPrefix("-") || s.count < 2 {
            out.append(contentsOf: a[i...])
            return out
        }
        if s.hasPrefix("--") {
            out.append(s)
            if s == "--check-hash-based-pycs", i + 1 < a.count { out.append(a[i + 1]); i += 1 }
            i += 1
            continue
        }
        let first = s[s.index(after: s.startIndex)]
        if "cmWX".contains(first) {           // an option with its value: -c CODE, -m MOD, -X utf8, -Wdefault
            if first == "c" || first == "m" {
                out.append(contentsOf: a[i...])
                return out
            }
            out.append(s)
            if s.count == 2, i + 1 < a.count { out.append(a[i + 1]); i += 1 }
            i += 1
            continue
        }
        var flags = ""
        for ch in s.dropFirst() {
            if ch == "E" { continue }
            if ch == "I" { flags += "sP"; continue }
            flags.append(ch)
        }
        if !flags.isEmpty { out.append("-" + flags) }
        i += 1
    }
    return out
}

var childPid: pid_t = 0

func forwardSignal(_ sig: Int32) {
    if childPid > 0 { kill(childPid, sig) }
}

func runPython(_ args: [String]) -> Never {
    let env = ProcessInfo.processInfo.environment
    let venv = env["MEROPE_VENV"].flatMap { $0.isEmpty ? nil : $0 } ?? (appSupport + "/.venv")
    setenv("MEROPE_HOST", hostPath, 1)
    setenv("MEROPE_APP", bundlePath, 1)
    setenv("MEROPE_VENV", venv, 1)
    unsetenv("__PYVENV_LAUNCHER__")       // a framework Python's stub sets it; it would rename sys.executable
    unsetenv("PYTHONEXECUTABLE")
    if let (prefix, lib) = findLibPython(venv),
       let handle = dlopen(lib, RTLD_NOW | RTLD_GLOBAL),   // GLOBAL: extension modules look Python's symbols up
       let sym = dlsym(handle, "Py_BytesMain") {
        setenv("MEROPE_HOST_MODE", "embedded", 1)
        setenv("PYTHONHOME", prefix, 1)
        // sitecustomize.py there adds the venv's site-packages and then removes PYTHONHOME / PYTHONPATH again,
        // so other Pythons Merope starts (uv, a user's script) never inherit them
        setenv("PYTHONPATH", bundlePath + "/Contents/Resources/host", 1)
        typealias PyMain = @convention(c) (Int32, UnsafeMutablePointer<UnsafeMutablePointer<CChar>?>?) -> Int32
        let pyMain = unsafeBitCast(sym, to: PyMain.self)
        var c = cStrings([hostPath] + embeddedArgs(args))
        let rc = c.withUnsafeMutableBufferPointer { pyMain(Int32($0.count - 1), $0.baseAddress) }
        exit(rc)
    }
    // no libpython: the venv's Python as our child. We stay alive and stay the process macOS asks about.
    say("no libpython next to \(venv); running its python as a child")
    setenv("MEROPE_HOST_MODE", "child", 1)
    let p = Process()
    p.executableURL = URL(fileURLWithPath: venv + "/bin/python")
    p.arguments = args
    for sig in [SIGTERM, SIGINT, SIGHUP, SIGQUIT] { signal(sig) { forwardSignal($0) } }
    do {
        try p.run()
    } catch {
        say("couldn't start \(venv)/bin/python: \(error)")
        exit(127)
    }
    childPid = p.processIdentifier
    p.waitUntilExit()
    exit(p.terminationReason == .uncaughtSignal ? 128 + p.terminationStatus : p.terminationStatus)
}

// ------------------------------------------------------------------------------------------------- permissions
final class Box<T> { var v: T; init(_ v: T) { self.v = v } }

/// SCShareableContent answers only when Screen Recording is really on (Poinky ScreenCapture.swift: "more reliable
/// than CGPreflightScreenCaptureAccess, which can report 'no' on newer macOS even when access is switched on").
func shareableContentOK(timeout: Double = 4) -> Bool? {
    guard #available(macOS 12.3, *) else { return nil }
    let done = DispatchSemaphore(value: 0)
    let ok = Box<Bool?>(nil)
    SCShareableContent.getExcludingDesktopWindows(false, onScreenWindowsOnly: true) { content, error in
        ok.v = (error == nil && content != nil)
        done.signal()
    }
    return done.wait(timeout: .now() + timeout) == .timedOut ? nil : ok.v
}

func micState() -> String {
    switch AVCaptureDevice.authorizationStatus(for: .audio) {
    case .authorized: return "granted"
    case .denied: return "denied"
    case .restricted: return "restricted"
    default: return "ask"
    }
}

/// Apple Events to System Events (the route for AppleScript / JXA). "unknown" when System Events isn't running.
func automationState(ask: Bool) -> String {
    let target = NSAppleEventDescriptor(bundleIdentifier: "com.apple.systemevents")
    guard let desc = target.aeDesc else { return "unknown" }
    let st = AEDeterminePermissionToAutomateTarget(desc, typeWildCard, typeWildCard, ask)
    switch Int(st) {
    case Int(noErr): return "granted"
    case errAEEventNotPermitted: return "denied"
    case errAEEventWouldRequireUserConsent: return "ask"
    default: return "unknown"     // procNotFound (-600): System Events isn't running
    }
}

func probe(sck: Bool) -> [String: Any] {
    let pre = CGPreflightScreenCaptureAccess()
    var out: [String: Any] = [
        "bundle": Bundle.main.bundleIdentifier ?? "",
        "host": hostPath,
        "app": bundlePath,
        "screen_preflight": pre,
        "microphone": micState(),
        "accessibility": AXIsProcessTrusted(),
        "input": CGPreflightListenEventAccess(),
        "automation": automationState(ask: false),
    ]
    if sck && !pre {
        out["screen_shareable"] = shareableContentOK().map { $0 as Any } ?? NSNull()
    } else {
        out["screen_shareable"] = pre ? true : NSNull()
    }
    return out
}

func printJSON(_ d: [String: Any]) {
    if let data = try? JSONSerialization.data(withJSONObject: d, options: [.sortedKeys]),
       let s = String(data: data, encoding: .utf8) {
        print(s)
    }
}

func request(_ what: String) {
    switch what {
    case "screen":
        _ = CGRequestScreenCaptureAccess()
    case "input":
        _ = CGRequestListenEventAccess()
    case "accessibility":
        let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
        _ = AXIsProcessTrustedWithOptions([key: true] as CFDictionary)
    case "microphone":
        let done = DispatchSemaphore(value: 0)
        AVCaptureDevice.requestAccess(for: .audio) { _ in done.signal() }
        _ = done.wait(timeout: .now() + 120)
    case "automation":
        if automationState(ask: false) == "unknown" {   // System Events must be running to be asked about
            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/usr/bin/open")
            p.arguments = ["-g", "-b", "com.apple.systemevents"]
            try? p.run()
            p.waitUntilExit()
            Thread.sleep(forTimeInterval: 1.0)
        }
        _ = automationState(ask: true)
    default:
        say("unknown request \(what)")
    }
}

// ------------------------------------------------------------------------------------------------- main
let args = Array(CommandLine.arguments.dropFirst()).filter { !$0.hasPrefix("-psn_") }

if args.first == "--merope-probe" {
    printJSON(probe(sck: args.contains("--sck")))
    exit(0)
}
if args.first == "--merope-request" {
    request(args.count > 1 ? args[1] : "")
    printJSON(probe(sck: false))
    exit(0)
}
if args.isEmpty && ProcessInfo.processInfo.environment["MEROPE_HOST_MODE"] == nil {
    // opened as an app: the launcher decides (setup, already running, start), then execs us with -m merope.main
    setenv("MEROPE_HOST", hostPath, 1)
    setenv("MEROPE_APP", bundlePath, 1)
    execOrDie("/bin/bash", ["/bin/bash", bundlePath + "/Contents/MacOS/merope-launch"])
}
runPython(args)
