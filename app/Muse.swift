// SPDX-License-Identifier: Apache-2.0
// Window and private JSONL transport for the verified local runtime.
import SwiftUI
import AppKit
import IOKit.ps
import Darwin

struct Settings: Decodable {
    let server, python, initial, filename, draftName, download: String
    let bytes, draftBytes: Int64
    let draftInitial: String?

    static func read() throws -> Self {
        guard let url = Bundle.main.url(forResource: "Settings", withExtension: "json") else {
            throw CocoaError(.fileNoSuchFile)
        }
        return try JSONDecoder().decode(Self.self, from: Data(contentsOf: url))
    }
}

private func onBattery() -> Bool {
    guard let info = IOPSCopyPowerSourcesInfo()?.takeRetainedValue() else { return false }
    return IOPSGetProvidingPowerSourceType(info)?.takeUnretainedValue() as String? == "Battery Power"
}

private let cobalt = Color(red: 0.11, green: 0.31, blue: 0.87)

struct Mark: View {
    var body: some View {
        Canvas { ctx, size in
            let unit = size.width / 100
            let bounds = CGRect(x: 9*unit, y: 9*unit, width: 82*unit, height: 82*unit)
            ctx.fill(Path(roundedRect: bounds, cornerRadius: 19*unit), with: .color(cobalt))
            var line = Path()
            line.move(to: CGPoint(x: 25*unit, y: 69*unit))
            line.addLine(to: CGPoint(x: 25*unit, y: 31*unit))
            line.addLine(to: CGPoint(x: 50*unit, y: 57*unit))
            line.addLine(to: CGPoint(x: 75*unit, y: 31*unit))
            line.addLine(to: CGPoint(x: 75*unit, y: 69*unit))
            ctx.stroke(line, with: .color(.white), style: StrokeStyle(lineWidth: 8*unit, lineCap: .round, lineJoin: .round))
        }
        .accessibilityHidden(true)
    }
}

struct Turn: Identifiable {
    let id = UUID()
    let user: Bool
    var text: String
}

struct Event: Codable {
    let kind, text: String
}

@MainActor
final class Session: ObservableObject {
    enum Phase { case idle, loading, ready, writing, stopping }
    let config: Settings
    @Published var model: URL
    @Published var draft = false
    @Published var phase = Phase.idle
    @Published var messages: [Turn] = []
    @Published var status = ""
    @Published var warning = ""
    @Published var complaint = ""
    @Published var text = ""
    @Published private(set) var pending: String?
    @Published var battery = onBattery()
    @Published var fileSize: Int64?
    @Published var draftPresent = false
    @Published private var chosenDraft: URL?
    @Published var cancelling = false
    private var child: Process?
    private var input: FileHandle?
    private var generation = UUID()
    private let key = "chosenMixedPath"
    private let draftKey = "chosenDraftPath"
    var draftURL: URL {
        chosenDraft ?? model.deletingLastPathComponent().appendingPathComponent(config.draftName)
    }
    var canLoad: Bool { fileSize == config.bytes && phase == .idle && (!draft || draftPresent) }
    var active: Bool { phase == .ready || phase == .writing }
    var canSend: Bool {
        (phase == .ready || phase == .loading) && pending == nil &&
            !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    init(_ settings: Settings, preview: Bool = false) {
        config = settings
        let path = preview ? settings.initial : UserDefaults.standard.string(forKey: key) ?? settings.initial
        model = URL(fileURLWithPath: path)
        if !preview, let selected = UserDefaults.standard.string(forKey: draftKey) ?? settings.draftInitial {
            chosenDraft = URL(fileURLWithPath: selected)
        }
        if preview {
            battery = false
            fileSize = config.bytes
        } else { refresh() }
    }

    func refresh() {
        battery = onBattery()
        guard phase == .idle else { return }
        let fm = FileManager.default
        let attrs = try? fm.attributesOfItem(atPath: model.resolvingSymlinksInPath().path)
        fileSize = (attrs?[.size] as? NSNumber)?.int64Value
        draftPresent = validDraft(draftURL)
        if !draftPresent { draft = false }
    }

    private func validDraft(_ url: URL) -> Bool {
        let file = url.resolvingSymlinksInPath().path
        guard let attrs = try? FileManager.default.attributesOfItem(atPath: file) else { return false }
        return (attrs[.size] as? NSNumber)?.int64Value == config.draftBytes
            && FileManager.default.isReadableFile(atPath: file)
    }

    func chooseDraft() {
        guard phase == .idle else { return }
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        panel.message = "Select Meta’s DFlash-2 GGUF or its folder."
        panel.prompt = "Choose draft"
        guard panel.runModal() == .OK, let location = panel.url else { return }
        let url = location.hasDirectoryPath ? location.appendingPathComponent(config.draftName) : location
        guard validDraft(url) else {
            complaint = "Select the 1.88 GB Meta DFlash-2 draft for Muse Glimmer 1.5."
            return
        }
        chosenDraft = url
        UserDefaults.standard.set(url.path, forKey: draftKey)
        complaint = ""
        refresh()
        draft = draftPresent
    }

    func choose() {
        guard phase == .idle else { return }
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        panel.prompt = "Choose"
        panel.message = "Select your Mixed GGUF or the folder containing it."
        guard panel.runModal() == .OK, let location = panel.url else { return }
        model = location.hasDirectoryPath ? location.appendingPathComponent(config.filename) : location
        status = ""
        complaint = ""
        warning = ""
        refresh()
        if fileSize == config.bytes { UserDefaults.standard.set(model.path, forKey: key) }
    }

    func launch() {
        guard child == nil else { return }
        refresh()
        guard canLoad else { complaint = "Choose the Mixed GGUF or reconnect its drive."; return }
        guard let client = Bundle.main.url(forResource: "desktop", withExtension: "py") else {
            complaint = "Rebuild the app to restore the local launcher."
            return
        }
        let proc = Process(), incoming = Pipe(), outgoing = Pipe()
        let token = UUID()
        generation = token
        proc.executableURL = URL(fileURLWithPath: config.python)
        var argv = ["-IBSu", client.path, "--model", model.path, "--server", config.server]
        if draft { argv += ["--draft", draftURL.path] }
        proc.arguments = argv
        proc.standardInput = incoming
        proc.standardOutput = outgoing
        proc.standardError = FileHandle.nullDevice
        pending = nil
        phase = .loading
        status = "Checking the model…"
        complaint = ""
        warning = ""
        cancelling = false
        do {
            try proc.run()
            child = proc
            input = incoming.fileHandleForWriting
        } catch {
            phase = .idle
            complaint = "Couldn’t start Python. Reinstall Python 3.12 and rebuild the app."
            return
        }
        let file = outgoing.fileHandleForReading
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            var pending = Data()
            // An event or even one character can span several pipe reads.
            while true {
                let chunk = file.availableData
                if chunk.isEmpty { break }
                pending.append(chunk)
                while let cut = pending.firstIndex(of: 10) {
                    let row = pending[..<cut]
                    if let event = try? JSONDecoder().decode(Event.self, from: row) {
                        DispatchQueue.main.async { [weak self] in self?.receive(event, token) }
                    }
                    pending.removeSubrange(...cut)
                }
                if pending.count > 1_048_576 { break }
            }
            try? file.close()
            proc.waitUntilExit()
            let success = proc.terminationStatus == 0
            DispatchQueue.main.async { [weak self] in self?.finished(token, success) }
        }
    }

    private func receive(_ event: Event, _ id: UUID) {
        guard id == generation && phase != .stopping else { return }
        switch event.kind {
        case "status":
            if event.text.hasPrefix("Warning") { warning = event.text }
            status = event.text
        case "error": complaint = event.text
        case "ready":
            guard phase == .loading else { return }
            phase = .ready
            messages = []
            status = ""
            if let approved = pending {
                pending = nil
                text = approved
                ask()
            }
        case "delta":
            guard phase == .writing, messages.last?.user == false else { return }
            messages[messages.count-1].text += event.text
        case "incomplete", "done":
            if messages.last?.text.isEmpty == true { messages.removeLast() }
            complaint = event.kind == "incomplete" ? event.text : ""
            phase = .ready
            cancelling = false
        case "reset":
            messages.removeAll()
            complaint = ""
        default: break
        }
    }

    private func finished(_ id: UUID, _ success: Bool) {
        guard id == generation else { return }
        let requested = phase == .stopping
        if !requested && complaint.isEmpty {
            complaint = status.isEmpty ? "Session ended. Check the model drive and llama-server." : status
        }
        if requested || success { warning = "" }
        try? input?.close()
        input = nil
        child = nil
        pending = nil
        messages.removeAll()
        phase = .idle
        status = ""
        cancelling = false
        refresh()
    }

    private func transmit(_ kind: String, _ value: String = "") {
        guard let pipe = input else { return }
        do {
            var data = try JSONEncoder().encode(Event(kind: kind, text: value))
            data.append(10)
            try pipe.write(contentsOf: data)
        } catch {
            shutdown()
            complaint = "The local connection closed. Load the model again."
        }
    }

    func ask() {
        let value = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard canSend else { return }
        guard value.unicodeScalars.count <= 65_536 else { complaint = "Please shorten the message."; return }
        if phase == .loading {
            // Keep the approved text in the window until this specific server is ready.
            pending = value
            complaint = ""
            return
        }
        phase = .writing
        complaint = ""
        text = ""
        messages.append(Turn(user: true, text: value))
        messages.append(Turn(user: false, text: ""))
        transmit("ask", value)
    }

    func editQueued() {
        if phase == .loading { pending = nil }
    }

    func reset() {
        guard phase == .ready else { return }
        messages.removeAll()
        complaint = ""
        transmit("reset")
    }

    func cancel() {
        guard phase == .writing && !cancelling else { return }
        cancelling = true
        transmit("cancel")
    }

    func shutdown() {
        guard child != nil else { return }
        pending = nil
        phase = .stopping
        messages.removeAll()
        warning = ""
        complaint = ""
        text = ""
        status = "Unloading…"
        try? input?.close()
        input = nil
    }
}

struct Conversation: View {
    @ObservedObject var session: Session
    @FocusState private var focused: Bool
    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Mark().frame(width: 31, height: 31)
                Text("Muse 30B").font(.headline)
                Text("Mixed").foregroundStyle(.secondary)
                Spacer()
                if session.active {
                    Button("New chat", systemImage: "square.and.pencil") { session.reset() }
                        .keyboardShortcut("n").disabled(session.phase != .ready)
                    Button("Unload") { session.shutdown() }
                } else {
                    Text("ModelLab").foregroundStyle(.secondary).fontWeight(.medium)
                }
            }.padding(.horizontal, 20).padding(.vertical, 14)
            Divider()
            if session.battery { notice("On battery. Plug in within 10 minutes to keep a running session open.", "battery.50percent") }
            if !session.warning.isEmpty { notice(session.warning, "memorychip") }
            if !session.complaint.isEmpty { notice(session.complaint, "exclamationmark.triangle") }
            if session.active || session.phase == .loading { conversation } else { start }
        }
        .frame(minWidth: 610, minHeight: 510)
        .background(Color(nsColor: .windowBackgroundColor))
        .tint(cobalt)
        .onReceive(Timer.publish(every: 6, on: .main, in: .common).autoconnect()) { _ in session.refresh() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.willTerminateNotification)) { _ in session.shutdown() }
        .onChange(of: session.phase) { _, phase in
            if phase == .ready || phase == .loading { focused = true }
        }
    }

    func notice(_ message: String, _ icon: String) -> some View {
        HStack(alignment: .firstTextBaseline) {
            Image(systemName: icon).foregroundStyle(.orange)
            Text(message).font(.callout).fixedSize(horizontal: false, vertical: true)
            Spacer()
        }.padding(.horizontal, 20).padding(.vertical, 9).background(.orange.opacity(0.08))
    }

    var start: some View {
        VStack(spacing: 0) {
            Spacer()
            VStack(spacing: 12) {
                Mark().frame(width: 74, height: 74)
                Text("Muse Glimmer 1.5").font(.system(size: 29, weight: .semibold))
                Text("30B Mixed   ·   10.74 GB   ·   Local chat").foregroundStyle(.secondary)
            }
            VStack(alignment: .leading, spacing: 13) {
                HStack(spacing: 12) {
                    Image(systemName: session.fileSize == session.config.bytes ? "externaldrive" : "folder")
                        .font(.title2).foregroundStyle(.secondary).frame(width: 28)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(session.fileSize != nil ? session.model.lastPathComponent : "Choose the Mixed GGUF")
                            .lineLimit(1).truncationMode(.middle).fontWeight(.medium).help(session.model.path)
                        Text(fileHint).lineLimit(2).foregroundStyle(.secondary).font(.callout)
                    }.frame(maxWidth: .infinity, alignment: .leading)
                    Button("Choose…") { session.choose() }.disabled(session.phase != .idle)
                }
                Divider()
                HStack {
                    Toggle("Use DFlash-2", isOn: $session.draft)
                        .disabled(!session.draftPresent || session.phase != .idle)
                    Spacer()
                    Button("Choose draft…") { session.chooseDraft() }.disabled(session.phase != .idle)
                }
                Text(session.draftPresent ? "1.88 GB · " + session.draftURL.lastPathComponent :
                    "Optional. Choose Meta’s 1.88 GB draft to enable it.")
                    .font(.callout).foregroundStyle(.secondary).lineLimit(1)
                    .truncationMode(.middle).help(session.draftURL.path)
            }
            .padding(19).background(.background, in: RoundedRectangle(cornerRadius: 14))
            .overlay(RoundedRectangle(cornerRadius: 14).stroke(.quaternary))
            .frame(maxWidth: 465).padding(.vertical, 24)
            if session.phase == .idle {
                HStack(spacing: 20) {
                    if let url = URL(string: session.config.download) {
                        Button("Get the model ↗") { NSWorkspace.shared.open(url) }
                            .buttonStyle(.plain).foregroundStyle(cobalt)
                            .help("Open the Hugging Face model card")
                    }
                    Button("Load model") { session.launch() }.buttonStyle(.borderedProminent)
                        .controlSize(.large).disabled(!session.canLoad).keyboardShortcut(.defaultAction)
                }
            } else {
                HStack(spacing: 14) {
                    ProgressView().controlSize(.small)
                    Text(session.status).lineLimit(2)
                }.frame(maxWidth: 500)
            }
            Spacer()
            Text("Chat stays on this Mac. Unloading clears the conversation.")
                .foregroundStyle(.secondary).font(.callout).padding(.bottom, 20)
        }.padding(.horizontal, 24).frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var fileHint: String {
        if session.fileSize == nil { return "Select a file or folder, or reconnect its drive." }
        if session.fileSize != session.config.bytes { return "Unexpected size. Choose the 10.74 GB Mixed file." }
        return "The launcher verifies the checksum before loading."
    }

    var conversation: some View {
        VStack(spacing: 0) {
            ScrollViewReader { scrolling in
                ScrollView {
                    VStack(alignment: .leading, spacing: 22) {
                        if session.phase == .loading {
                            HStack {
                                ProgressView().controlSize(.small)
                                Text(session.status).lineLimit(2)
                                Spacer()
                                Button("Cancel load") { session.shutdown() }
                            }
                            Text(session.pending == nil ? "Start writing while Muse loads." : "Your message is queued.")
                                .font(.title2).fontWeight(.medium)
                            Text(session.pending == nil
                                 ? "Choose Send when ready to submit after verification. Otherwise your draft stays here."
                                 : "Choose Edit before loading finishes to cancel the send and keep writing.")
                                .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                        } else if session.messages.isEmpty {
                            Text("What would you like to work on?").font(.title2).fontWeight(.medium)
                            Text("This chat uses a 16,384-token window. Start a new chat if you reach the limit.")
                                .foregroundStyle(.secondary)
                        }
                        ForEach(session.messages) { line in
                            VStack(alignment: .leading, spacing: 6) {
                                HStack {
                                    Text(line.user ? "You" : "Muse").fontWeight(.semibold)
                                    if !line.user && !line.text.isEmpty {
                                        Button {
                                            NSPasteboard.general.clearContents()
                                            NSPasteboard.general.setString(line.text, forType: .string)
                                        } label: { Image(systemName: "doc.on.doc") }
                                            .buttonStyle(.plain).foregroundStyle(.secondary).help("Copy reply")
                                    }
                                }
                                if line.text.isEmpty {
                                    HStack {
                                        ProgressView().controlSize(.small)
                                        Text(session.cancelling ? "Stopping…" : "Thinking…").foregroundStyle(.secondary)
                                    }
                                } else {
                                    Text(verbatim: line.text).font(.system(size: 15)).lineSpacing(4).textSelection(.enabled)
                                }
                            }
                        }
                        Color.clear.frame(height: 2).id("end")
                    }
                    .frame(maxWidth: 720, alignment: .leading).padding(26)
                    .frame(maxWidth: .infinity, alignment: .center)
                }
                .onChange(of: session.messages.last?.text) { _, _ in scrolling.scrollTo("end", anchor: .bottom) }
            }
            .background(.background)
            Divider()
            HStack(alignment: .bottom, spacing: 14) {
                TextField("Message Muse", text: $session.text, axis: .vertical)
                    .textFieldStyle(.plain).font(.system(size: 15)).lineLimit(1...6)
                    .disabled(session.pending != nil)
                    .focused($focused).onSubmit { session.ask() }.padding(.vertical, 6)
                if session.phase == .writing {
                    Button("Stop") { session.cancel() }.keyboardShortcut(.cancelAction).disabled(session.cancelling)
                } else if session.pending != nil {
                    Button("Edit") { session.editQueued(); focused = true }.keyboardShortcut(.cancelAction)
                } else {
                    Button(session.phase == .loading ? "Send when ready" : "Send") { session.ask() }
                        .keyboardShortcut(.defaultAction)
                        .buttonStyle(.borderedProminent).disabled(!session.canSend)
                }
            }.padding(16).frame(maxWidth: 778)
        }
    }
}

@MainActor
private func draw<V: View>(_ view: V, _ path: URL, scale: CGFloat = 1) throws {
    let renderer = ImageRenderer(content: view)
    renderer.scale = scale
    guard let image = renderer.cgImage, let png = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:]) else {
        throw CocoaError(.fileWriteUnknown)
    }
    try png.write(to: path, options: .withoutOverwriting)
}

final class Delegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

struct MuseApp: App {
    @NSApplicationDelegateAdaptor(Delegate.self) var delegate
    @StateObject private var session: Session
    init() {
        do {
            let settings = try Settings.read()
            _session = StateObject(wrappedValue: Session(settings))
        } catch {
            let alert = NSAlert()
            alert.messageText = "Muse settings are missing"
            alert.informativeText = "Build a fresh copy using ./muse-mac app from the release folder."
            alert.runModal()
            exit(1)
        }
    }
    var body: some Scene {
        Window("Muse 30B", id: "muse") { Conversation(session: session) }
            .defaultSize(width: 780, height: 660)
            .windowResizability(.contentMinSize)
    }
}

#if !MUSE_TESTS
@main
#endif
enum Main {
    @MainActor static func main() throws {
        signal(SIGPIPE, SIG_IGN)
        let args = CommandLine.arguments
        if args.count == 3 && args[1] == "--icons" {
            let directory = URL(fileURLWithPath: args[2])
            for side in [16, 32, 128, 256, 512] {
                for scale in [1, 2] {
                    let suffix = scale == 2 ? "@2x" : ""
                    let url = directory.appendingPathComponent("icon_\(side)x\(side)\(suffix).png")
                    try draw(Mark().frame(width: CGFloat(side), height: CGFloat(side)), url, scale: CGFloat(scale))
                }
            }
            return
        }
        if args.count == 3 && ["--render", "--render-loading"].contains(args[1]) {
            let settings = try Settings.read()
            let session = Session(settings, preview: true)
            if args[1] == "--render-loading" {
                session.phase = .loading
                session.status = "Checking the model…"
            }
            let scene = Conversation(session: session).frame(width: 738, height: 584)
            let path = URL(fileURLWithPath: args[2])
            // A text field and scroll view use native AppKit controls. Render the
            // hosted view off screen so those controls appear in snapshots too.
            _ = NSApplication.shared
            let host = NSHostingView(rootView: scene.environment(\.colorScheme, .light))
            let bounds = NSRect(x: 0, y: 0, width: 738, height: 584)
            let window = NSWindow(contentRect: bounds, styleMask: .borderless,
                                  backing: .buffered, defer: false)
            window.contentView = host
            host.frame = bounds
            host.layoutSubtreeIfNeeded()
            guard let bitmap = host.bitmapImageRepForCachingDisplay(in: bounds) else {
                throw CocoaError(.fileWriteUnknown)
            }
            host.cacheDisplay(in: bounds, to: bitmap)
            guard let png = bitmap.representation(using: .png, properties: [:]) else {
                throw CocoaError(.fileWriteUnknown)
            }
            try png.write(to: path, options: .withoutOverwriting)
            return
        }
        MuseApp.main()
    }
}
