// Pictures of what the overlay can show, with invented jobs, light and dark: `StageOverlay --pictures <folder>`. Nothing appears on the
// screen and no Stage is needed, so the look can be checked while the Mac is in use.
import AppKit
import SwiftUI

enum Pictures {
  static func card(_ app: String, _ goal: String, _ status: String, now: String = "", answer: String = "", reason: String = "", seconds: Double = 12, window: UInt32 = 0) -> AgentCard {
    AgentCard(id: app + goal, app: app, goal: goal, status: status, now: now, answer: answer, reason: reason, seconds: seconds, windowId: window)
  }

  /** a stand-in for the window that is worked in */
  static let page: NSImage = {
    let i = NSImage(size: NSSize(width: 760, height: 480), flipped: true) { r in
      NSColor.white.setFill(); r.fill()
      colour(hex: "#e8e8ea").setFill(); NSRect(x: 0, y: 0, width: 760, height: 44).fill()
      for (y, w) in [(80.0, 420.0), (130, 640), (160, 600), (190, 630), (240, 300), (290, 610), (320, 560)] { colour(hex: "#c9ccd1").setFill(); NSRect(x: 48, y: y, width: w, height: 14).fill() }
      return true
    }
    return i
  }()

  static func take(_ folder: String) {
    let dir = URL(fileURLWithPath: folder)
    try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    let one = card("Safari", "Find the cheapest direct flight from Hong Kong to Lisbon on 14 March", "running", now: "click \"Direct flights only\"", window: 7)
    let boards: [(String, Board)] = [
      ("card-working", Board(cards: [one], thumbs: [7: page])),
      ("card-large", Board(cards: [one], thumbs: [7: page], large: true)),
      ("card-done", Board(cards: [card("Safari", one.goal, "done", answer: "Direct flights are not sold on 14 March. The cheapest with one stop is 4,310 HKD, leaving at 00:55 and landing at 13:20.", seconds: 41)])),
      ("card-failed", Board(cards: [card("Notes", "Add oat milk to the shopping list", "failed", reason: "the note \"Shopping\" is locked, and only you can unlock it")])),
      ("card-many", Board(cards: [
        card("Calculator", "Compute 128 times 37", "done", answer: "128 × 37 = 4736", seconds: 2),
        card("Safari", "Look up when the University of Hong Kong was founded", "running", now: "open en.wikipedia.org"),
        card("TextEdit", "Write a three item packing list for a weekend hike", "queued")])),
    ]
    let bubbles: [(String, Bubble)] = [
      ("bubble-listening", Bubble(state: "listening", text: "Find the cheapest direct flight to Lisbon and", level: 0.8)),
      ("bubble-quiet", Bubble(state: "listening")),
      ("bubble-thinking", Bubble(state: "thinking", text: "Find the cheapest direct flight to Lisbon")),
      ("bubble-lesson", Bubble(state: "answer", text: "Press Share, then choose Export as PDF. It keeps your page size.", step: (2, 4))),
      ("bubble-error", Bubble(state: "error", text: "I can't hear you yet. Allow Microphone for Stage Overlay in System Settings, Privacy & Security.")),
      ("dot", Bubble()),
    ]
    MainActor.assumeIsolated {
      for (name, scheme) in [("light", ColorScheme.light), ("dark", .dark)] {
        Look.forced = Look.of(scheme)
        for (what, b) in boards { save(b.padding(24).background(ground(scheme)).environment(\.colorScheme, scheme), dir, "\(what)-\(name)") }
        for (what, b) in bubbles { save(b.padding(24).background(ground(scheme)).environment(\.colorScheme, scheme), dir, "\(what)-\(name)") }
        marks(dir, "marks-\(name)")
      }
    }
  }

  private static func ground(_ s: ColorScheme) -> Color { Color(nsColor: colour(hex: s == .dark ? "#3a4048" : "#9fb0bf")) }

  @MainActor private static func save(_ v: some View, _ dir: URL, _ name: String) {
    let r = ImageRenderer(content: v)
    r.scale = 2
    guard let cg = r.cgImage else { print("no picture: \(name)"); return }
    write(NSBitmapImageRep(cgImage: cg), dir, name)
  }

  private static func marks(_ dir: URL, _ name: String) {
    let size = NSSize(width: 900, height: 520)
    let shapes: [[String: Any]] = [
      ["kind": "ring", "x": 60, "y": 60, "w": 150, "h": 40, "text": "Share"],
      ["kind": "circle", "x": 330, "y": 70, "w": 120, "h": 50, "text": "The total"],
      ["kind": "underline", "x": 60, "y": 230, "w": 300, "h": 24, "text": "This is the rule that matters"],
      ["kind": "arrow", "from": ["x": 620, "y": 400], "to": ["x": 760, "y": 200], "text": "Drop the file here"],
      ["kind": "label", "x": 90, "y": 420, "text": "Your drafts are kept here"],
    ]
    let v = DrawView(frame: NSRect(origin: .zero, size: size))
    v.items = shapes.compactMap(Shape.init).map { ($0, CACurrentMediaTime() - 60) }
    guard let rep = v.bitmapImageRepForCachingDisplay(in: v.bounds) else { return }
    v.cacheDisplay(in: v.bounds, to: rep)
    let on = NSImage(size: size, flipped: false) { r in
      page.draw(in: r)
      rep.draw(in: r, from: .zero, operation: .sourceOver, fraction: 1, respectFlipped: true, hints: nil)
      return true
    }
    if let tiff = on.tiffRepresentation, let b = NSBitmapImageRep(data: tiff) { write(b, dir, name) }
  }

  private static func write(_ rep: NSBitmapImageRep, _ dir: URL, _ name: String) {
    try? rep.representation(using: .png, properties: [:])?.write(to: dir.appendingPathComponent(name + ".png"))
  }
}
