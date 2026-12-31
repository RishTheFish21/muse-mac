// SPDX-License-Identifier: Apache-2.0
// Compiled in the same file as Session by check_app.sh for private API access.
extension Session {
    @MainActor static func checkQueue() throws {
        let config = Settings(server: "", python: "", initial: "/example.gguf",
                              filename: "Mixed.gguf", draftName: "draft.gguf", download: "",
                              bytes: 5, draftBytes: 2, draftInitial: nil)
        let s = Session(config, preview: true)
        let pair = Pipe()
        s.input = pair.fileHandleForWriting
        let ready = Event(kind: "ready", text: "")
        s.phase = .loading
        s.text = "unsubmitted"
        s.receive(ready, s.generation)
        precondition(s.phase == .ready && s.text == "unsubmitted" && s.messages.isEmpty)
        s.phase = .loading
        s.ask()
        precondition(s.pending == "unsubmitted" && !s.canSend && s.messages.isEmpty)
        s.editQueued()
        s.receive(ready, s.generation)
        precondition(s.pending == nil && s.messages.isEmpty && s.text == "unsubmitted")
        s.phase = .loading
        s.text = "approved?"
        s.ask()
        s.receive(ready, UUID())
        precondition(s.messages.isEmpty && s.phase == .loading)
        s.receive(ready, s.generation)
        s.receive(ready, s.generation)
        precondition(s.phase == .writing && s.messages.count == 2 && s.pending == nil)
        try s.input!.close()
        let items = (try pair.fileHandleForReading.readToEnd() ?? Data()).split(separator: 10)
        precondition(items.count == 1)
        let event = try JSONDecoder().decode(Event.self, from: Data(items[0]))
        precondition(event.kind == "ask" && event.text == "approved?")
        s.phase = .loading
        s.text = "discard after failure"
        s.ask()
        s.finished(s.generation, false)
        precondition(s.pending == nil && s.messages.isEmpty && s.phase == .idle)
        s.phase = .loading
        s.text = "cancelled"
        s.ask()
        s.child = Process()
        s.shutdown()
        s.receive(ready, s.generation)
        precondition(s.phase == .stopping && s.pending == nil && s.messages.isEmpty)
        print("Native queue, consent, session boundaries and cancellation passed.")
    }
}

@main
enum QueueCheck {
    @MainActor static func main() throws {
        try Session.checkQueue()
    }
}
