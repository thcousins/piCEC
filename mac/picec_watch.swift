// piCEC watcher (Mac): keep the TV in step with the Mac's display.
//
// A small per-user launch agent. It waits to be told, instead of checking:
//
//   - Display sleep comes from macOS itself: NSWorkspace's "screens did sleep"
//     notification, the same one Hammerspoon's hs.caffeinate.watcher listens to
//     (https://github.com/Hammerspoon/hammerspoon, MIT licence). When the
//     display goes to sleep (idle timeout, hot corner, Mac going to sleep), it
//     tells the Pi "off".
//   - The Pi says whenever the TV goes on or to standby ("event tv on" /
//     "event tv standby"), whatever did it: piCEC, the TV's remote, or the TV's
//     own timer. So the Mac knows even when the TV was switched off by hand.
//   - While the TV is in standby, a key press or mouse move turns it back on
//     ("on"). It reads the HID idle time in-process twice a second, and only
//     while the TV is in standby. macOS's "screens did wake" isn't used for
//     this: with the TV in standby, macOS often has no screen to wake, or turns
//     the display on and straight back off.
//   - The Pi's USB serial port is found with IOKit plug-in notifications.
//   - `picec` commands from Terminal reach the Pi through it, over the local
//     socket /tmp/picec.sock: only one program can use the USB connection.
//
// Just after a wake, macOS can turn the display off again because the TV isn't
// up yet. A display sleep within wakeGrace seconds of "on" only counts if the
// display is still asleep once the grace period is over.
//
// Build:  swiftc -O -o picec-watch picec_watch.swift
// Run:    picec-watch          (normally started by launchd, see install.sh)
//         picec-watch --test   print what it sees, without switching the TV

import AppKit
import IOKit
import IOKit.serial

let wakeGrace: TimeInterval = 30     // seconds after "on" before a display sleep counts
let inputPoll: TimeInterval = 0.5    // seconds between input checks while the TV is in standby
let replyTimeout: TimeInterval = 20  // seconds to wait for the Pi to answer a command
let product = "piCEC"                // the Pi's USB device name
let socketPath = ProcessInfo.processInfo.environment["PICEC_SOCKET"] ?? "/tmp/picec.sock"
let testMode = CommandLine.arguments.contains("--test")

let stamp: DateFormatter = {
    let f = DateFormatter()
    f.locale = Locale(identifier: "en_US_POSIX")
    f.dateFormat = "yyyy-MM-dd HH:mm:ss"
    return f
}()

func say(_ message: String) {
    // stdout goes to the log file (see the launch agent plist)
    print("\(stamp.string(from: Date())) WATCH \(message)")
    fflush(stdout)
}

let hidSystem = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("IOHIDSystem"))

/// Seconds since the last key press or mouse move, or nil.
func idleSeconds() -> Double? {
    guard hidSystem != 0,
          let value = IORegistryEntryCreateCFProperty(hidSystem, "HIDIdleTime" as CFString,
                                                      kCFAllocatorDefault, 0)?.takeRetainedValue()
    else { return nil }
    if let n = value as? NSNumber { return n.doubleValue / 1e9 }
    if let d = value as? Data, d.count >= 8 {
        return Double(d.withUnsafeBytes { $0.loadUnaligned(as: UInt64.self) }) / 1e9
    }
    return nil
}

/// Every "time since the last input" counter macOS keeps, by name. Each one
/// only grows until there's input, which resets it to 0. HIDIdleTime alone
/// can miss mouse moves while the display is asleep (notably Bluetooth mice),
/// so the window server's own mouse-move counter is read as well.
func inputCounters() -> [(String, Double)] {
    var counters: [(String, Double)] = []
    if let idle = idleSeconds() { counters.append(("keyboard/mouse", idle)) }
    // Hardware events only: the session state also counts cursor moves that
    // macOS makes itself, e.g. when the TV disconnects.
    counters.append(("mouse move", CGEventSource.secondsSinceLastEventType(.hidSystemState,
                                                                          eventType: .mouseMoved)))
    return counters
}

func sendLine(_ fd: Int32, _ text: String) -> Int {
    let bytes = Array((text + "\n").utf8)
    return bytes.withUnsafeBytes { write(fd, $0.baseAddress, $0.count) } == bytes.count ? 0 : -1
}

// MARK: - The USB serial connection to the Pi

/// One command at a time, one reply line each, plus "event ..." lines the Pi
/// sends by itself. Everything runs on the main queue.
final class PiLink {
    var onEvent: (String) -> Void = { _ in }
    var onConnect: () -> Void = {}

    private var fd: Int32 = -1
    private var source: DispatchSourceRead?
    private var buffer = Data()
    private var queue: [(String, (String) -> Void)] = []
    private var inFlight: ((String) -> Void)?
    private var timeout: DispatchWorkItem?
    private var notifyPort: IONotificationPortRef?
    private var plugIterator: io_iterator_t = 0

    var connected: Bool { fd >= 0 }

    /// Watch for serial ports appearing, and connect to the Pi's if it's there.
    func start() {
        notifyPort = IONotificationPortCreate(kIOMainPortDefault)
        let runLoopSource = IONotificationPortGetRunLoopSource(notifyPort).takeUnretainedValue()
        CFRunLoopAddSource(CFRunLoopGetMain(), runLoopSource, .defaultMode)
        let me = Unmanaged.passUnretained(self).toOpaque()
        _ = IOServiceAddMatchingNotification(notifyPort, kIOFirstMatchNotification,
                                         IOServiceMatching(kIOSerialBSDServiceValue),
                                         { context, iterator in
                                             Unmanaged<PiLink>.fromOpaque(context!).takeUnretainedValue()
                                                 .check(iterator)
                                         }, me, &plugIterator)
        check(plugIterator)  // ports already present; this also arms the notification
        if !connected { say("waiting for the Pi on USB") }
    }

    /// Look again for the Pi's port, e.g. after the Mac wakes from sleep.
    func rescan() {
        guard !connected else { return }
        var iterator: io_iterator_t = 0
        guard IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching(kIOSerialBSDServiceValue),
                                           &iterator) == KERN_SUCCESS else { return }
        check(iterator)
        IOObjectRelease(iterator)
    }

    private func check(_ iterator: io_iterator_t) {
        var service = IOIteratorNext(iterator)
        while service != 0 {
            // Only the Pi's port is opened (opening, say, an Arduino's port resets it).
            if !connected, belongsToPi(service),
               let path = IORegistryEntryCreateCFProperty(service, kIOCalloutDeviceKey as CFString,
                                                          kCFAllocatorDefault, 0)?.takeRetainedValue() as? String {
                open(path)
            }
            IOObjectRelease(service)
            service = IOIteratorNext(iterator)
        }
    }

    private func belongsToPi(_ service: io_object_t) -> Bool {
        let options = IOOptionBits(kIORegistryIterateRecursively | kIORegistryIterateParents)
        for key in ["USB Product Name", "kUSBProductString"] {
            if let name = IORegistryEntrySearchCFProperty(service, kIOServicePlane, key as CFString,
                                                          kCFAllocatorDefault, options) as? String,
               name == product {
                return true
            }
        }
        return false
    }

    private func open(_ path: String) {
        let fd = Darwin.open(path, O_RDWR | O_NOCTTY | O_NONBLOCK)
        guard fd >= 0 else {
            say("couldn't open \(path): \(String(cString: strerror(errno)))")
            return
        }
        var settings = termios()
        _ = tcgetattr(fd, &settings)
        cfmakeraw(&settings)
        _ = tcsetattr(fd, TCSANOW, &settings)
        _ = tcflush(fd, TCIOFLUSH)  // anything stale
        self.fd = fd
        buffer = Data()
        let source = DispatchSource.makeReadSource(fileDescriptor: fd, queue: .main)
        source.setEventHandler { [weak self] in self?.readAvailable() }
        source.setCancelHandler {
            _ = tcflush(fd, TCIOFLUSH)  // unsent data would otherwise make close() wait for ever
            _ = close(fd)
        }
        source.resume()
        self.source = source
        say("USB connected (\(path))")
        onConnect()
    }

    private func readAvailable() {
        var chunk = [UInt8](repeating: 0, count: 1024)
        let n = read(fd, &chunk, chunk.count)
        if n < 0 && (errno == EAGAIN || errno == EINTR) { return }
        if n <= 0 {
            disconnect(n == 0 ? "closed" : String(cString: strerror(errno)))
            return
        }
        buffer.append(contentsOf: chunk[0..<n])
        while let newline = buffer.firstIndex(of: 0x0A) {
            let line = String(decoding: buffer[buffer.startIndex..<newline], as: UTF8.self)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            buffer.removeSubrange(buffer.startIndex...newline)
            if line.hasPrefix("event ") {
                onEvent(String(line.dropFirst(6)))
            } else if !line.isEmpty {
                finish(line)
            }
        }
    }

    private func disconnect(_ why: String) {
        guard connected else { return }
        say("USB disconnected (\(why))")
        source?.cancel()
        source = nil
        fd = -1
        timeout?.cancel()
        timeout = nil
        let waiting = (inFlight.map { [$0] } ?? []) + queue.map { $0.1 }
        inFlight = nil
        queue = []
        waiting.forEach { $0("error USB disconnected") }
        say("waiting for the Pi on USB")
        // Plugging it back in is noticed straight away; this covers a port
        // that stayed present but failed.
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) { [weak self] in self?.rescan() }
    }

    /// Send a command; `done` gets the Pi's reply line ("ok ..." / "error ...").
    func request(_ command: String, _ done: @escaping (String) -> Void) {
        guard connected else {
            done("error piCEC USB not connected")
            return
        }
        queue.append((command, done))
        sendNext()
    }

    private func sendNext() {
        guard inFlight == nil, connected, !queue.isEmpty else { return }
        let (command, done) = queue.removeFirst()
        if sendLine(fd, command) != 0 {
            done(errno == EAGAIN ? "error the Pi isn't reading USB" : "error USB: \(String(cString: strerror(errno)))")
            sendNext()
            return
        }
        inFlight = done
        let item = DispatchWorkItem { [weak self] in self?.finish("error no answer over USB") }
        timeout = item
        DispatchQueue.main.asyncAfter(deadline: .now() + replyTimeout, execute: item)
    }

    private func finish(_ reply: String) {
        guard let done = inFlight else { return }  // a reply after its timeout: ignore it
        inFlight = nil
        timeout?.cancel()
        timeout = nil
        done(reply)
        sendNext()
    }
}

// MARK: - The on/off decisions

final class Watcher {
    let pi: PiLink
    private(set) var tv = "unknown"  // "on" / "standby" / "unknown", as the Pi reports it
    private var displayAwake = CGDisplayIsAsleep(CGMainDisplayID()) == 0
    private var wokeAt = Date.distantPast
    private var recheck: DispatchWorkItem?
    private var inputTimer: DispatchSourceTimer?
    private var lastCounters: [String: Double] = [:]
    private var turningOn = false

    init(pi: PiLink) { self.pi = pi }

    func tvIs(_ state: String) {
        guard state != tv else { return }
        tv = state
        say("TV is \(state)")
        if state == "standby" { watchInput() } else { stopWatchingInput() }
    }

    func displaySlept() {
        displayAwake = false
        let left = wokeAt.addingTimeInterval(wakeGrace).timeIntervalSinceNow
        if left > 0 {
            if recheck == nil {
                let item = DispatchWorkItem { [weak self] in self?.graceOver() }
                recheck = item
                DispatchQueue.main.asyncAfter(deadline: .now() + left, execute: item)
            }
            return
        }
        guard tv != "standby" else { return }
        say("display asleep - turning TV off")
        command("off")
    }

    func displayWoke() {
        displayAwake = true
    }

    func macWillSleep() {
        guard tv != "standby" else { return }
        say("Mac going to sleep - turning TV off")
        command("off")
    }

    private func graceOver() {
        recheck = nil
        if !displayAwake { displaySlept() }
    }

    // While the TV is in standby, turn it on at the first key press or mouse
    // move. Idle time only grows until there's input, which resets it.
    private func watchInput() {
        guard inputTimer == nil else { return }
        lastCounters = Dictionary(uniqueKeysWithValues: inputCounters())  // input before now doesn't count
        let timer = DispatchSource.makeTimerSource(queue: .main)
        timer.schedule(deadline: .now() + inputPoll, repeating: inputPoll, leeway: .milliseconds(100))
        timer.setEventHandler { [weak self] in self?.checkInput() }
        timer.resume()
        inputTimer = timer
    }

    private func stopWatchingInput() {
        inputTimer?.cancel()
        inputTimer = nil
    }

    private func checkInput() {
        let now = inputCounters()
        defer { lastCounters = Dictionary(uniqueKeysWithValues: now) }
        guard let (name, before) = now.compactMap({ name, value in
            lastCounters[name].flatMap { value < $0 ? (name, $0) : nil }
        }).first, !turningOn, pi.connected || testMode else { return }
        say("input (\(name)) after \(Int(before))s idle - turning TV on")
        turningOn = true
        command("on") { [weak self] _ in self?.turningOn = false }
    }

    /// Send on/off (or anything else) to the Pi; `done` gets its reply line.
    func command(_ name: String, _ done: ((String) -> Void)? = nil) {
        let isSwitch = name == "on" || name == "off"
        if name == "on" { wokeAt = Date() }
        let handle: (String) -> Void = { [weak self] reply in
            if isSwitch {
                let ok = reply.hasPrefix("ok")
                say("piCEC \(name): \(ok ? "ok (USB)" : reply)")
                if ok { self?.tvIs(name == "on" ? "on" : "standby") }
            }
            done?(reply)
        }
        if testMode && isSwitch {
            handle("ok (test: not sent)")
        } else {
            pi.request(name, handle)
        }
    }
}

// MARK: - Commands from the `picec` command line, over a local socket

final class CommandSocket {
    private let handler: (String, @escaping (String) -> Void) -> Void
    private var source: DispatchSourceRead?

    init(handler: @escaping (String, @escaping (String) -> Void) -> Void) {
        self.handler = handler
    }

    func start() {
        _ = unlink(socketPath)
        let listener = socket(AF_UNIX, SOCK_STREAM, 0)
        var address = sockaddr_un()
        address.sun_family = sa_family_t(AF_UNIX)
        withUnsafeMutableBytes(of: &address.sun_path) { path in
            socketPath.utf8CString.withUnsafeBytes { name in
                path.copyBytes(from: name.prefix(path.count - 1))
            }
        }
        let bound = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(listener, $0, socklen_t(MemoryLayout<sockaddr_un>.size))
            }
        }
        guard listener >= 0, bound == 0, listen(listener, 8) == 0 else {
            say("couldn't open \(socketPath): \(String(cString: strerror(errno))) - picec commands will use the network")
            return
        }
        _ = chmod(socketPath, 0o666)  // so `picec` works for any user
        _ = fcntl(listener, F_SETFL, O_NONBLOCK)
        let source = DispatchSource.makeReadSource(fileDescriptor: listener, queue: .main)
        source.setEventHandler { [weak self] in
            let client = accept(listener, nil, nil)
            if client >= 0 { self?.serve(client) }
        }
        source.resume()
        self.source = source
    }

    private func serve(_ client: Int32) {
        _ = fcntl(client, F_SETFL, fcntl(client, F_GETFL) & ~O_NONBLOCK)  // accept() copies O_NONBLOCK
        var limit = timeval(tv_sec: 5, tv_usec: 0)
        _ = setsockopt(client, SOL_SOCKET, SO_RCVTIMEO, &limit, socklen_t(MemoryLayout<timeval>.size))
        _ = setsockopt(client, SOL_SOCKET, SO_SNDTIMEO, &limit, socklen_t(MemoryLayout<timeval>.size))
        DispatchQueue.global().async {
            var line = [UInt8]()
            var byte: UInt8 = 0
            while line.count < 64, read(client, &byte, 1) == 1, byte != 0x0A { line.append(byte) }
            let name = String(decoding: line, as: UTF8.self)
                .trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            DispatchQueue.main.async {
                guard !name.isEmpty else {
                    close(client)
                    return
                }
                self.handler(name) { reply in
                    _ = sendLine(client, reply)
                    close(client)
                }
            }
        }
    }
}

// MARK: - Start

_ = signal(SIGPIPE, SIG_IGN)  // a client or the Pi going away mustn't stop the watcher

let pi = PiLink()
let watcher = Watcher(pi: pi)

pi.onEvent = { event in
    if event.hasPrefix("tv ") { watcher.tvIs(String(event.dropFirst(3))) }
}
pi.onConnect = {
    pi.request("tvstate") { reply in
        if reply.hasPrefix("ok tv: ") {
            watcher.tvIs(String(reply.dropFirst(7)))
        } else {
            say("couldn't ask the Pi about the TV (\(reply)) - update the Pi")
        }
    }
}

let workspace = NSWorkspace.shared.notificationCenter
workspace.addObserver(forName: NSWorkspace.screensDidSleepNotification, object: nil, queue: .main) { _ in
    watcher.displaySlept()
}
workspace.addObserver(forName: NSWorkspace.screensDidWakeNotification, object: nil, queue: .main) { _ in
    watcher.displayWoke()
}
workspace.addObserver(forName: NSWorkspace.willSleepNotification, object: nil, queue: .main) { _ in
    watcher.macWillSleep()
}
workspace.addObserver(forName: NSWorkspace.didWakeNotification, object: nil, queue: .main) { _ in
    pi.rescan()
}

let commands = CommandSocket { name, done in watcher.command(name, done) }

say("started" + (testMode ? " (test mode: the TV won't be switched)" : ""))
pi.start()
commands.start()

// A background app: no Dock icon, no menu bar, just the notifications.
let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
app.run()
