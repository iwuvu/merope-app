// MeropeSetup: Merope.app's first-run setup window (Contents/MacOS/MeropeSetup). No Terminal: it runs
// scripts/setup_mac.sh hidden and shows its @@STEP/@@PCT/@@INFO lines as steps and a progress bar, offers the Claude
// sign-in (claude auth login with a paste field for the browser's code; Terminal as fallback), opens the Privacy panes Merope needs, then starts Merope.
// Built on the release runner: swiftc -O Setup.swift (arm64 + x86_64, lipo). The launcher passes the app's path.
import AppKit

let appPath = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : Bundle.main.bundlePath
let bundled = appPath + "/Contents/Resources/merope"
let home = NSHomeDirectory() + "/Library/Application Support/Merope"
let fm = FileManager.default
let ink = NSColor.labelColor
let soft = NSColor.secondaryLabelColor
let accent = NSColor(calibratedRed: 1.0, green: 0.79, blue: 0.36, alpha: 1)
let good = NSColor.systemGreen
let bad = NSColor.systemRed
let envPath = NSHomeDirectory() + "/.local/bin:" + home + "/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
// an update of an existing install (newer app): no questions, just the progress, then she starts
let updating = fm.fileExists(atPath: home + "/.setup-done")

func label(_ text: String, size: CGFloat = 13, weight: NSFont.Weight = .regular, color: NSColor = ink) -> NSTextField {
    let l = NSTextField(wrappingLabelWithString: text)
    l.font = NSFont.systemFont(ofSize: size, weight: weight)
    l.textColor = color
    l.isSelectable = false
    return l
}

func claudeExe() -> String? {
    for p in [NSHomeDirectory() + "/.local/bin/claude", "/opt/homebrew/bin/claude", "/usr/local/bin/claude"] {
        if fm.isExecutableFile(atPath: p) { return p }
    }
    return nil
}

func run(_ exe: String, _ args: [String]) -> String {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: exe)
    p.arguments = args
    var env = ProcessInfo.processInfo.environment
    env["PATH"] = envPath
    for k in ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE"] { env.removeValue(forKey: k) }
    p.environment = env
    let pipe = Pipe()
    p.standardOutput = pipe
    p.standardError = FileHandle.nullDevice
    p.standardInput = FileHandle.nullDevice
    do { try p.run() } catch { return "" }
    let data = pipe.fileHandleForReading.readDataToEndOfFile()
    p.waitUntilExit()
    return String(data: data, encoding: .utf8) ?? ""
}

// The version a Merope folder holds (its CHANGELOG's newest "## vX.Y.Z" heading); nil: no Merope there
func installedVersion(_ dir: String) -> String? {
    let hasCode = ((try? fm.contentsOfDirectory(atPath: dir)) ?? []).contains { $0.lowercased() == "merope" }
    guard hasCode else { return nil }
    // VERSION is the source of truth; older copies only carry it in CHANGELOG.md's newest heading
    if let v = try? String(contentsOfFile: dir + "/VERSION", encoding: .utf8)
        .trimmingCharacters(in: .whitespacesAndNewlines), !v.isEmpty {
        return v.hasPrefix("v") ? v : "v" + v
    }
    if let s = try? String(contentsOfFile: dir + "/CHANGELOG.md", encoding: .utf8) {
        for line in s.components(separatedBy: "\n") where line.hasPrefix("## v") {
            if let v = line.dropFirst(3).split(separator: " ").first { return String(v) }
        }
    }
    return "an earlier version"
}

func verNum(_ v: String) -> Int {
    guard v.hasPrefix("v") else { return 0 }
    let parts = v.dropFirst().split(separator: ".").map { Int($0.filter { $0.isNumber }) ?? 0 }
    return parts.enumerated().reduce(0) { acc, p in p.offset < 3 ? acc + p.element * [1_000_000, 1_000, 1][p.offset] : acc }
}

func runningMerope() -> Bool {
    !run("/usr/bin/pgrep", ["-f", "merope\\.(main|fx)"]).trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
}

func ask(_ title: String, _ text: String, _ buttons: [String], warning: Bool = false) -> Int {
    let a = NSAlert()
    a.messageText = title
    a.informativeText = text
    a.alertStyle = warning ? .warning : .informational
    for b in buttons { a.addButton(withTitle: b) }
    return a.runModal().rawValue - NSApplication.ModalResponse.alertFirstButtonReturn.rawValue
}

// nil: Claude Code isn't installed
func claudeSignedIn() -> Bool? {
    guard let exe = claudeExe() else { return nil }
    let out = run(exe, ["auth", "status"]).replacingOccurrences(of: " ", with: "")
    return out.contains("\"loggedIn\":true")
}

final class Setup: NSObject, NSApplicationDelegate, NSWindowDelegate {
    var window: NSWindow!
    let titleL = label("Welcome to Merope", size: 22, weight: .semibold)
    let subL = label("Let's get her ready. This happens once.", color: soft)
    let body = NSStackView()
    let primary = NSButton(title: "Install", target: nil, action: nil)
    let secondary = NSButton(title: "Cancel", target: nil, action: nil)
    let detailsB = NSButton(title: "Show details", target: nil, action: nil)
    let loginBox = NSButton(checkboxWithTitle: "Start Merope when I log in", target: nil, action: nil)
    let bar = NSProgressIndicator()
    let status = label("", size: 12, color: soft)
    let logView = NSTextView()
    var logScroll: NSScrollView!
    var marks: [String: NSTextField] = [:]
    var names: [String: NSTextField] = [:]
    let steps: [(String, String)] = [("copy", "Merope's files"), ("python", "Python"), ("packages", "Merope's building blocks"),
                                     ("voice", "Her voice"), ("ears", "Speech recognition"), ("claude", "Claude Code")]
    var phase = "welcome"
    var current = ""
    var failed = false
    var warnings: [String] = []
    var proc: Process?
    var buffer = ""
    var poll: Timer?
    var notice: String?
    // Claude sign-in (pipes + paste field; Terminal fallback)
    var loginProc: Process?
    var loginIn: FileHandle?
    var loginOut = ""
    var loginURL: String?
    var loginStart = Date()
    var inTerminal = false
    var loginFailedNow = false
    let codeField = NSSecureTextField()
    let linkB = NSButton(title: "", target: nil, action: nil)
    let signInfo = label("", size: 12, color: soft)

    func applicationDidFinishLaunching(_ n: Notification) {
        NSApp.setActivationPolicy(.regular)
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 600, height: 520), styleMask: [.titled, .closable, .miniaturizable],
                          backing: .buffered, defer: false)
        window.title = "Set up Merope"
        window.delegate = self
        window.isReleasedWhenClosed = false
        let root = NSView(frame: window.contentView!.bounds)
        window.contentView = root

        let icon = NSImageView(image: NSApp.applicationIconImage)
        icon.frame = NSRect(x: 28, y: 430, width: 64, height: 64)
        root.addSubview(icon)
        titleL.frame = NSRect(x: 106, y: 462, width: 460, height: 30)
        subL.frame = NSRect(x: 106, y: 438, width: 460, height: 20)
        root.addSubview(titleL)
        root.addSubview(subL)

        body.orientation = .vertical
        body.alignment = .leading
        body.spacing = 10
        body.frame = NSRect(x: 28, y: 80, width: 544, height: 330)
        root.addSubview(body)

        logScroll = NSScrollView(frame: NSRect(x: 28, y: 80, width: 544, height: 330))
        logScroll.hasVerticalScroller = true
        logScroll.borderType = .bezelBorder
        logView.isEditable = false
        logView.font = NSFont.monospacedSystemFont(ofSize: 10, weight: .regular)
        logView.autoresizingMask = [.width]
        logView.frame = NSRect(x: 0, y: 0, width: 530, height: 330)
        logScroll.documentView = logView
        logScroll.isHidden = true
        root.addSubview(logScroll)

        primary.frame = NSRect(x: 432, y: 22, width: 140, height: 34)
        primary.bezelStyle = .rounded
        primary.keyEquivalent = "\r"
        primary.target = self
        primary.action = #selector(onPrimary)
        secondary.frame = NSRect(x: 302, y: 22, width: 128, height: 34)
        secondary.bezelStyle = .rounded
        secondary.target = self
        secondary.action = #selector(onSecondary)
        detailsB.frame = NSRect(x: 22, y: 22, width: 130, height: 34)
        detailsB.bezelStyle = .rounded
        detailsB.target = self
        detailsB.action = #selector(toggleDetails)
        detailsB.isHidden = true
        root.addSubview(primary)
        root.addSubview(secondary)
        root.addSubview(detailsB)

        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        // two copies fight over the push-to-talk key, the microphone and the overlay
        if runningMerope() {
            if ask("Merope is running right now", "Close her so setup can go ahead? She starts again when it's done.",
                   ["Close her", "Cancel"]) != 0 { NSApp.terminate(nil); return }
            _ = run("/usr/bin/pkill", ["-f", "merope\\.(main|fx)"])
            Thread.sleep(forTimeInterval: 1.5)
        }
        let new = installedVersion(bundled) ?? "this version"
        if let old = installedVersion(home), fm.isExecutableFile(atPath: home + "/.venv/bin/python") {
            if verNum(old) > verNum(new) {
                if ask("A newer Merope is already installed", "You have Merope \(old); this app holds \(new). Installing "
                       + "it would go back to an older version.", ["Cancel", "Install the older version"],
                       warning: true) != 1 { NSApp.terminate(nil); return }
            }   // same version: install this app's code over it without asking (a newer build of the same version)
            notice = "Updating Merope \(old) → \(new). Your settings, memory and chats are kept."
            if verNum(old) >= verNum(new) { notice = "Installing Merope \(new) over the old copy. Your settings, memory and chats are kept." }
            startInstall()
            return
        }
        if updating { startInstall() } else { showWelcome() }
    }

    func clearBody() {
        for v in body.arrangedSubviews { body.removeArrangedSubview(v); v.removeFromSuperview() }
    }

    func add(_ v: NSView, width: CGFloat = 544) {
        body.addArrangedSubview(v)
        v.translatesAutoresizingMaskIntoConstraints = false
        v.widthAnchor.constraint(equalToConstant: width).isActive = true
    }

    // ------------------------------------------------------------------------------------------ welcome
    func showWelcome() {
        phase = "welcome"
        clearBody()
        add(label("Merope installs her own Python, her voice and speech recognition into your Library folder. "
                  + "It takes about 10-20 minutes and 3 GB, needs no password, and never opens Terminal. "
                  + "You can keep using your Mac meanwhile."))
        if appPath != "/Applications/Merope.app" && fm.fileExists(atPath: "/Applications/Merope.app") {
            add(label("There's also a Merope.app in Applications. Both open the same Merope (her settings live in your "
                      + "Library), so you can delete the extra one.", size: 12, color: soft))
        }
        loginBox.state = .on
        add(loginBox)
        primary.title = "Install"
        secondary.title = "Cancel"
    }

    func saveChoices() {
        try? fm.createDirectory(atPath: home + "/data", withIntermediateDirectories: true)
        // launch at login: a LaunchAgent that opens the app (extras.py writes the same one from Settings)
        let agent = NSHomeDirectory() + "/Library/LaunchAgents/com.merope.app.plist"
        if loginBox.state == .on {
            try? fm.createDirectory(atPath: NSHomeDirectory() + "/Library/LaunchAgents", withIntermediateDirectories: true)
            let plist: [String: Any] = ["Label": "com.merope.app", "ProgramArguments": ["/usr/bin/open", "-g", "-a", appPath],
                                        "RunAtLoad": true, "LimitLoadToSessionType": "Aqua"]
            if let data = try? PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0) {
                fm.createFile(atPath: agent, contents: data)
            }
        } else {
            try? fm.removeItem(atPath: agent)
        }
    }

    // ------------------------------------------------------------------------------------------ install
    func startInstall() {
        phase = "install"
        failed = false
        warnings = []
        titleL.stringValue = updating ? "Updating Merope" : "Setting up Merope"
        subL.stringValue = notice ?? (updating ? "A newer Merope came with this app. One moment."
                                              : "About 10-20 minutes. She starts by herself at the end.")
        clearBody()
        for (id, name) in steps {
            let row = NSStackView()
            row.orientation = .horizontal
            row.spacing = 8
            let m = label("○", size: 15, color: soft)
            let n = label(name, color: soft)
            m.translatesAutoresizingMaskIntoConstraints = false
            m.widthAnchor.constraint(equalToConstant: 22).isActive = true
            row.addArrangedSubview(m)
            row.addArrangedSubview(n)
            marks[id] = m
            names[id] = n
            add(row)
        }
        bar.style = .bar
        bar.isIndeterminate = true
        bar.minValue = 0
        bar.maxValue = 100
        bar.startAnimation(nil)
        add(bar)
        status.stringValue = ""
        status.textColor = soft
        add(status)
        primary.title = "Please wait"
        primary.isEnabled = false
        secondary.title = "Cancel"
        detailsB.isHidden = false

        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/bash")
        p.arguments = [bundled + "/scripts/setup_mac.sh"]
        var env = ProcessInfo.processInfo.environment
        env["MEROPE_BUNDLE"] = bundled
        env["MEROPE_HOME"] = home
        env["PATH"] = envPath
        p.environment = env
        p.currentDirectoryURL = URL(fileURLWithPath: NSHomeDirectory())
        let out = Pipe()
        p.standardOutput = out
        p.standardError = out
        p.standardInput = FileHandle.nullDevice
        out.fileHandleForReading.readabilityHandler = { [weak self] h in
            let d = h.availableData
            guard !d.isEmpty, let s = String(data: d, encoding: .utf8) else { return }
            DispatchQueue.main.async { self?.feed(s) }
        }
        p.terminationHandler = { [weak self] pr in
            DispatchQueue.main.async {
                out.fileHandleForReading.readabilityHandler = nil
                self?.finished(code: pr.terminationStatus)
            }
        }
        do { try p.run(); proc = p } catch {
            failed = true
            status.stringValue = "Couldn't start the setup: \(error.localizedDescription)"
            finished(code: 1)
        }
    }

    func feed(_ s: String) {
        buffer += s
        while let r = buffer.range(of: "\n") {
            let line = String(buffer[buffer.startIndex..<r.lowerBound])
            buffer.removeSubrange(buffer.startIndex..<r.upperBound)
            onLine(line)
        }
    }

    func appendLog(_ s: String) {
        logView.textStorage?.append(NSAttributedString(string: s + "\n", attributes: [.font: logView.font!, .foregroundColor: NSColor.textColor]))
        logView.scrollToEndOfDocument(nil)
    }

    func mark(_ id: String, _ glyph: String, _ c: NSColor) {
        marks[id]?.stringValue = glyph
        marks[id]?.textColor = c
        names[id]?.textColor = c == soft ? soft : ink
    }

    func onLine(_ line: String) {
        guard line.hasPrefix("@@") else { appendLog(line); return }
        let parts = line.split(separator: " ", maxSplits: 1, omittingEmptySubsequences: false)
        let tag = String(parts[0])
        let rest = parts.count > 1 ? String(parts[1]) : ""
        switch tag {
        case "@@STEP":
            current = rest
            mark(rest, "●", accent)
            bar.isIndeterminate = true
            bar.startAnimation(nil)
            status.stringValue = ""
        case "@@DONE":
            mark(rest, "✓", good)
        case "@@PCT":
            if let v = Double(rest) {
                bar.isIndeterminate = false
                bar.doubleValue = max(0, min(100, v))
            }
        case "@@INFO":
            appendLog(rest)
            let t = rest.trimmingCharacters(in: .whitespaces)
            if !t.isEmpty { status.stringValue = t }
        case "@@WARN":
            appendLog("! " + rest)
            warnings.append(rest)
        case "@@FAIL":
            failed = true
            appendLog("FAILED: " + rest)
            if !current.isEmpty { mark(current, "✕", bad) }
            status.textColor = bad
            status.stringValue = rest
        default:
            break
        }
    }

    func finished(code: Int32) {
        proc = nil
        bar.stopAnimation(nil)
        if failed || code != 0 {
            failed = true
            titleL.stringValue = "Setup stopped"
            subL.stringValue = "Check the internet connection, then try again. Pieces already done are kept."
            if status.stringValue.isEmpty { status.textColor = bad; status.stringValue = "The setup stopped (code \(code))." }
            primary.title = "Try again"
            primary.isEnabled = true
            secondary.title = "Close"
            return
        }
        bar.isIndeterminate = false
        bar.doubleValue = 100
        fm.createFile(atPath: home + "/.setup-done", contents: Data())
        // which Merope.app this install came from: a newly downloaded app (another BUILD) installs over it again
        try? fm.removeItem(atPath: home + "/.bundle-build")
        try? fm.copyItem(atPath: bundled + "/BUILD", toPath: home + "/.bundle-build")
        if updating || notice != nil { startMerope(); return }
        if claudeSignedIn() == false { showSignIn() } else { showPermissions() }
    }

    // ------------------------------------------------------------------------------------------ Claude sign-in
    // `claude auth login` runs with pipes: it opens the browser, prints the authorize link and waits at "Paste code
    // here if prompted >". The code typed in this window goes to its stdin (never logged or kept). Fallback: the
    // same command in a visible Terminal ("Use Terminal instead", or by itself when no link shows up), and this
    // window moves on once `claude auth status` says loggedIn. "Sign in later" skips it; Merope still starts.
    func showSignIn() {
        phase = "signin"
        detailsB.isHidden = true
        logScroll.isHidden = true
        body.isHidden = false
        titleL.stringValue = "Sign in to Claude"
        subL.stringValue = "Almost done."
        clearBody()
        add(label("Merope answers with your Claude plan. Your browser opens claude.ai: approve Merope there, then "
                  + "copy the code it shows and paste it here."))
        signInfo.stringValue = "Starting Claude Code..."
        signInfo.textColor = soft
        add(signInfo)
        linkB.title = "Open the sign-in page"
        linkB.target = self
        linkB.action = #selector(openLoginURL)
        linkB.isBordered = false
        linkB.contentTintColor = .linkColor
        linkB.isHidden = true
        add(linkB)
        codeField.placeholderString = "Paste the code from your browser"
        codeField.target = self
        codeField.action = #selector(sendCode)
        codeField.isEnabled = false
        add(codeField)
        let term = NSButton(title: "Use Terminal instead", target: self, action: #selector(useTerminal))
        term.isBordered = false
        term.contentTintColor = .linkColor
        term.font = NSFont.systemFont(ofSize: 11)
        add(term)
        primary.title = "Sign in"
        primary.isEnabled = false
        secondary.title = "Sign in later"
        startLogin()
    }

    func loginEnv() -> [String: String] {
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = envPath
        for k in ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE"] { env.removeValue(forKey: k) }
        return env
    }

    func startLogin() {
        poll?.invalidate()
        if let p = loginProc, p.isRunning { p.terminate() }
        loginProc = nil
        inTerminal = false
        loginFailedNow = false
        loginOut = ""
        loginURL = nil
        loginStart = Date()
        guard let exe = claudeExe() else { useTerminalNow("Claude Code isn't installed yet"); return }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: exe)
        p.arguments = ["auth", "login"]
        p.environment = loginEnv()
        let inPipe = Pipe()
        let outPipe = Pipe()
        p.standardInput = inPipe
        p.standardOutput = outPipe
        p.standardError = outPipe
        outPipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let d = h.availableData
            if d.isEmpty { h.readabilityHandler = nil; return }
            let text = String(data: d, encoding: .utf8) ?? ""
            DispatchQueue.main.async { self?.loginOutput(text) }
        }
        p.terminationHandler = { [weak self] _ in DispatchQueue.main.async { self?.loginExited() } }
        do { try p.run() } catch { useTerminalNow("Claude Code couldn't start"); return }
        loginProc = p
        loginIn = inPipe.fileHandleForWriting
        poll = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in self?.loginTick() }
    }

    func loginOutput(_ text: String) {
        loginOut += text
        guard loginURL == nil, !inTerminal else { return }
        let pattern = "https://[^\\s\"'<>]*(oauth|authorize)[^\\s\"'<>]*"
        if let r = loginOut.range(of: pattern, options: [.regularExpression, .caseInsensitive]) {
            let url = String(loginOut[r])
            loginURL = url
            linkB.isHidden = false
            codeField.isEnabled = true
            primary.isEnabled = true
            signInfo.stringValue = "Approve Merope in your browser, copy the code it shows, paste it here and click Sign in. "
                + "If the browser didn't open, use the link below."
            if !loginOut.lowercased().contains("opening browser"), let u = URL(string: url) { NSWorkspace.shared.open(u) }
            window.makeFirstResponder(codeField)
        }
    }

    @objc func openLoginURL() {
        if let s = loginURL, let u = URL(string: s) { NSWorkspace.shared.open(u) }
    }

    @objc func sendCode() {
        let code = codeField.stringValue.components(separatedBy: .whitespacesAndNewlines).joined()
        guard !code.isEmpty, let h = loginIn, let p = loginProc, p.isRunning else { return }
        codeField.stringValue = ""
        do { try h.write(contentsOf: Data((code + "\n").utf8)) } catch {
            loginFailed("Couldn't hand the code to Claude Code. Try again, or use Terminal.")
            return
        }
        primary.isEnabled = false
        codeField.isEnabled = false
        signInfo.stringValue = "Checking the code..."
        signInfo.textColor = soft
    }

    func loginTick() {
        let elapsed = Date().timeIntervalSince(loginStart)
        if elapsed > 600 {
            if let p = loginProc, p.isRunning { p.terminate() }
            loginFailed("The sign-in took longer than 10 minutes and was stopped. Try again when you're ready.")
            return
        }
        if inTerminal {
            DispatchQueue.global().async {
                let ok = claudeSignedIn() == true
                DispatchQueue.main.async { if ok && self.phase == "signin" { self.poll?.invalidate(); self.showPermissions() } }
            }
            return
        }
        if loginURL == nil && elapsed > 25 { useTerminalNow("Claude Code didn't show a sign-in link") }
    }

    func loginExited() {
        if inTerminal || phase != "signin" || loginFailedNow { return }
        DispatchQueue.global().async {
            let ok = claudeSignedIn() == true
            DispatchQueue.main.async {
                guard self.phase == "signin", !self.inTerminal else { return }
                if ok { self.poll?.invalidate(); self.showPermissions(); return }
                if self.loginURL == nil { self.useTerminalNow("Claude Code stopped before showing a sign-in link"); return }
                self.loginFailed(self.cliError())
            }
        }
    }

    func cliError() -> String {
        var lines: [String] = []
        let cut = loginOut.replacingOccurrences(of: "Paste code here if prompted >", with: "\n")
        for raw in cut.components(separatedBy: .newlines) {
            let ln = raw.trimmingCharacters(in: .whitespaces)
            let low = ln.lowercased()
            if ln.isEmpty || low.contains("https://") || low.hasPrefix("opening browser") || low.hasPrefix("if the browser") { continue }
            lines.append(ln)
        }
        let msg = lines.suffix(3).joined(separator: " ")
        return msg.isEmpty ? "The sign-in didn't finish." : msg
    }

    func loginFailed(_ msg: String) {
        poll?.invalidate()
        loginFailedNow = true
        signInfo.stringValue = msg
        signInfo.textColor = bad
        codeField.isEnabled = false
        primary.title = "Try again"
        primary.isEnabled = true
    }

    @objc func useTerminal() { useTerminalNow("") }

    func useTerminalNow(_ why: String) {
        poll?.invalidate()
        if let p = loginProc, p.isRunning { p.terminate() }
        loginProc = nil
        inTerminal = true
        let exe = claudeExe() ?? (NSHomeDirectory() + "/.local/bin/claude")
        let script = "tell application \"Terminal\" to do script \"'\(exe)' auth login\"\ntell application \"Terminal\" to activate"
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        p.arguments = ["-e", script]
        try? p.run()
        signInfo.stringValue = (why.isEmpty ? "" : why + ". ") + "A Terminal window opened: approve in your browser, "
            + "paste the code into the Terminal and press Return. This window moves on by itself."
        signInfo.textColor = soft
        codeField.isEnabled = false
        linkB.isHidden = true
        primary.isEnabled = false
        loginStart = Date()
        poll = Timer.scheduledTimer(withTimeInterval: 2.5, repeats: true) { [weak self] _ in self?.loginTick() }
    }

    // ------------------------------------------------------------------------------------------ permissions
    func showPermissions() {
        poll?.invalidate()
        phase = "done"
        detailsB.isHidden = true
        logScroll.isHidden = true
        body.isHidden = false
        titleL.stringValue = "Merope is ready"
        subL.stringValue = "Hold Right Option and talk to her."
        clearBody()
        add(label("When she starts, macOS asks for a few permissions. Allow them for Merope, then quit and reopen her "
                  + "once (macOS applies them to a fresh start). The buttons open each list:"))
        for (name, why, pane) in [("Microphone", "to hear you", "Privacy_Microphone"),
                                  ("Accessibility", "to point, click and type for you", "Privacy_Accessibility"),
                                  ("Screen Recording", "to see what you see", "Privacy_ScreenCapture"),
                                  ("Input Monitoring", "for the push-to-talk key", "Privacy_ListenEvent")] {
            let row = NSStackView()
            row.orientation = .horizontal
            row.spacing = 10
            let b = NSButton(title: "Open", target: self, action: #selector(openPane(_:)))
            b.bezelStyle = .rounded
            b.identifier = NSUserInterfaceItemIdentifier(pane)
            row.addArrangedSubview(b)
            row.addArrangedSubview(label("\(name): \(why)"))
            add(row)
        }
        add(label("When you start her, she says hi and walks you through 3 quick things: your sound, your voice, and how "
                  + "she shows you things on screen. She keeps herself up to date.", color: soft))
        if !warnings.isEmpty { add(label(warnings.joined(separator: "\n"), size: 12, color: .systemOrange)) }
        primary.title = "Start Merope"
        primary.isEnabled = true
        secondary.title = "Close"
    }

    @objc func openPane(_ sender: NSButton) {
        let pane = sender.identifier?.rawValue ?? "Privacy"
        NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)")!)
    }

    func startMerope() {
        // reopen the app once this window is gone: the launcher then starts Merope herself
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/sh")
        p.arguments = ["-c", "sleep 1; /usr/bin/open \"$1\"", "sh", appPath]
        try? p.run()
        NSApp.terminate(nil)
    }

    // ------------------------------------------------------------------------------------------ buttons
    @objc func onPrimary() {
        switch phase {
        case "welcome": saveChoices(); startInstall()
        case "install": if failed { startInstall() }
        case "signin": if loginFailedNow { primary.title = "Sign in"; startLogin() } else { sendCode() }
        case "done": startMerope()
        default: break
        }
    }

    @objc func onSecondary() {
        if phase == "signin" {
            poll?.invalidate()
            if let p = loginProc, p.isRunning { p.terminate() }
            loginProc = nil
            phase = "skipped"
            showPermissions()
            return
        }
        window.performClose(nil)
    }

    @objc func toggleDetails() {
        logScroll.isHidden.toggle()
        body.isHidden = !logScroll.isHidden
        detailsB.title = logScroll.isHidden ? "Show details" : "Hide details"
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if let p = proc, p.isRunning {
            let a = NSAlert()
            a.messageText = "Stop the setup?"
            a.informativeText = "You can start it again by opening Merope."
            a.addButton(withTitle: "Stop")
            a.addButton(withTitle: "Keep going")
            if a.runModal() != .alertFirstButtonReturn { return false }
            p.terminate()
        }
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }
}

signal(SIGPIPE, SIG_IGN)   // writing a code to a login process that just exited must not kill the setup
let app = NSApplication.shared
let delegate = Setup()
app.delegate = delegate
app.run()
