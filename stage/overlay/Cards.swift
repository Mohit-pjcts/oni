// Backstage's card, bottom right (or in the corner it was dragged to): for each app what was asked, what is being done, the answer, and a
// picture of the window while it is worked in. Its buttons can be pressed; it never takes the front.
import AppKit
import ScreenCaptureKit
import SwiftUI

struct AgentCard: Identifiable {
  var id = "", app = "", goal = "", status = "queued", now = "", answer = "", reason = ""
  var seconds = 0.0
  var windowId: UInt32 = 0
  var startedAt: CFTimeInterval? // when this overlay first saw it running (the clock ticks between server updates)
  var over: Bool { status == "done" || status == "failed" }
}

struct Board: View {
  static let WIDTH: CGFloat = 420
  var cards: [AgentCard]
  var thumbs: [UInt32: NSImage] = [:]
  var pictures = true, picturesAllowed = true, large = false
  var clock: CFTimeInterval = CACurrentMediaTime()
  var stopping = false
  var press: (String) -> Void = { _ in }
  var drag: (Bool) -> Void = { _ in } // true when it is let go
  @Environment(\.colorScheme) private var scheme

  private var running: Bool { cards.contains { !$0.over } }
  private var many: Bool { cards.count > 1 }
  /** a picture for each only while there is room for them */
  private var room: Bool { pictures && cards.filter { !$0.over }.count <= 2 }

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      VStack(alignment: .leading, spacing: 0) {
        ForEach(Array(cards.enumerated()), id: \.element.id) { i, c in
          if i > 0 { Rectangle().fill(Color(scheme, \.rule)).frame(height: 1) }
          row(c).padding(.horizontal, 20).padding(.vertical, cards.count > 4 ? 10 : 16)
        }
      }
      .contentShape(Rectangle())
      .gesture(DragGesture(minimumDistance: 4, coordinateSpace: .global).onChanged { _ in drag(false) }.onEnded { _ in drag(true) })
      HStack(spacing: 10) {
        if running {
          Button(stopping ? "Stopping" : many ? "Stop all" : "Stop") { press("stop") }.disabled(stopping)
          if cards.contains(where: { !$0.over && $0.windowId != 0 }) && cards.filter({ !$0.over }).count <= 2 {
            Button(pictures ? "Hide window" : "Show window") { press("pictures") }
          }
        } else {
          Button("Close") { press("close") }
          if cards.contains(where: { $0.answer.count > 1 && $0.answer != "done" }) { Button(many ? "Copy answers" : "Copy answer") { press("copy") } }
        }
      }
      .buttonStyle(PlainButton())
      .padding(.horizontal, 20).padding(.bottom, 18).padding(.top, 2)
    }
    .frame(width: Board.WIDTH, alignment: .leading)
    .background(RoundedRectangle(cornerRadius: 16).fill(Color(scheme, \.panel)))
    .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(Color(scheme, \.rule2), lineWidth: 1))
  }

  @ViewBuilder private func row(_ c: AgentCard) -> some View {
    VStack(alignment: .leading, spacing: 6) {
      HStack(alignment: .firstTextBaseline, spacing: 9) {
        Text(c.app).type(20, 650).foregroundStyle(Color(scheme, \.ink)).lineLimit(1)
        Spacer(minLength: 8)
        Text(state(c)).type(16, 600).monospacedDigit().foregroundStyle(tone(c)).lineLimit(1).fixedSize()
      }
      Text(c.goal).type(16).foregroundStyle(Color(scheme, \.ink2)).lineLimit(cards.count > 4 ? 1 : 2)
      if let said = said(c) {
        Text(said).type(c.over ? 18 : 17, c.status == "done" ? 500 : 400).foregroundStyle(Color(scheme, \.ink))
          .lineLimit(c.over ? (cards.count > 4 ? 2 : 6) : 1).truncationMode(c.over ? .tail : .middle)
          .padding(.top, 4)
      }
      if room && !c.over && c.windowId != 0 { picture(c).padding(.top, 6) }
    }
    .fixedSize(horizontal: false, vertical: true)
    .accessibilityElement(children: .combine)
  }

  private func state(_ c: AgentCard) -> String {
    switch c.status {
    case "running": return String(format: "%.0f s", max(0, c.startedAt.map { clock - $0 } ?? c.seconds))
    case "done": return String(format: "Done in %.0f s", max(1, c.seconds))
    case "failed": return c.reason == "stopped" || c.reason.hasPrefix("stopped by") ? "Stopped" : "Not finished"
    default: return "Waiting"
    }
  }
  private func tone(_ c: AgentCard) -> Color {
    Color(scheme, c.status == "running" ? \.mark : c.status == "done" ? \.moss : c.status == "failed" ? \.alarm : \.ink2)
  }
  private func said(_ c: AgentCard) -> String? {
    let text = c.status == "done" ? (c.answer == "done" ? "" : c.answer) : c.status == "failed" ? (state(c) == "Stopped" ? "" : c.reason) : c.status == "running" ? (c.now.isEmpty ? "Looking at the window" : c.now) : ""
    return text.isEmpty ? nil : text.prefix(1).uppercased() + text.dropFirst()
  }

  @ViewBuilder private func picture(_ c: AgentCard) -> some View {
    let shape = RoundedRectangle(cornerRadius: 10), size = thumbs[c.windowId]?.size
    let whole = size.map { min(420, (Board.WIDTH - 40) * $0.height / max(1, $0.width)) } ?? 165, tall = large ? whole : min(165, whole)
    ZStack(alignment: .top) {
      shape.fill(Color(scheme, \.sunk))
      if let img = thumbs[c.windowId] { Image(nsImage: img).resizable().interpolation(.high).aspectRatio(contentMode: large ? .fit : .fill) }
      else if !picturesAllowed {
        Text("To see the window here, allow Screen Recording for Stage Overlay in System Settings").type(15).multilineTextAlignment(.center)
          .foregroundStyle(Color(scheme, \.ink2)).padding(16)
      }
    }
    .frame(width: Board.WIDTH - 40, height: tall, alignment: .top).clipShape(shape).contentShape(shape)
    .onTapGesture { press("large") }
    .overlay(shape.strokeBorder(Color(scheme, \.rule), lineWidth: 1))
    .accessibilityHidden(true)
  }
}

/** live pictures of the agents' windows (ScreenCaptureKit: works for covered windows; needs Screen Recording) */
final class Previews {
  private var content: SCShareableContent?
  private var contentAt: CFTimeInterval = 0
  private var busy = Set<UInt32>()
  private var asked = false
  var allowed: Bool { CGPreflightScreenCaptureAccess() }

  /** macOS asks once: System Settings › Privacy & Security › Screen Recording › Stage Overlay */
  func askOnce() {
    guard !asked, !allowed else { return }
    asked = true
    CGRequestScreenCaptureAccess()
  }

  /** the windows composited over each agent's window in its preview (the cursor layer, in recording mode) */
  var overlayIDs: () -> [UInt32] = { [] }

  func capture(_ id: UInt32, width: CGFloat, done: @escaping (NSImage?) -> Void) {
    guard id != 0, allowed, !busy.contains(id) else { return }
    guard #available(macOS 14.0, *) else { return }
    busy.insert(id)
    let cached = CACurrentMediaTime() - contentAt < 3 ? content : nil
    let extras = RECORDING ? Set(overlayIDs()) : [] // our windows can only be captured in recording mode
    Task.detached {
      var list = cached
      if list == nil { list = try? await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false) }
      var image: NSImage?
      if let w = list?.windows.first(where: { $0.windowID == id }), w.frame.width > 0 {
        let cfg = SCStreamConfiguration()
        let scale: CGFloat = 2
        cfg.width = Int(width * scale)
        cfg.height = Int(width * scale * w.frame.height / w.frame.width)
        cfg.showsCursor = false
        // the agent's window with the agents' cursors on top (other apps' windows left out, so a covered window
        // still shows), cropped to the window; without the cursor layer, just the window
        var filter = SCContentFilter(desktopIndependentWindow: w)
        let layer = (list?.windows ?? []).filter { extras.contains($0.windowID) }
        if !layer.isEmpty, let d = list?.displays.first(where: { $0.frame.intersects(w.frame) }) {
          filter = SCContentFilter(display: d, including: [w] + layer)
          cfg.sourceRect = CGRect(x: w.frame.minX - d.frame.minX, y: w.frame.minY - d.frame.minY, width: w.frame.width, height: w.frame.height)
        }
        if let cg = try? await SCScreenshotManager.captureImage(contentFilter: filter, configuration: cfg) {
          image = NSImage(cgImage: cg, size: NSSize(width: CGFloat(cg.width) / scale, height: CGFloat(cg.height) / scale))
        }
      }
      DispatchQueue.main.async {
        if cached == nil, let list { self.content = list; self.contentAt = CACurrentMediaTime() }
        self.busy.remove(id)
        done(image)
      }
    }
  }
}

final class Dock {
  private let window = floating(.statusBar)
  private let host = Host(rootView: Board(cards: []))
  private let previews = Previews()
  private var board = Board(cards: [])
  private var runId = ""
  private var closed = "" // the run whose card was closed by hand: it stays away
  private var timer: Timer?
  private var leaveAt: CFTimeInterval?
  private var shotAt: [UInt32: CFTimeInterval] = [:]
  private var held: CGPoint? // where in the card the pointer took hold of it
  var stop: () -> Void = {}
  var picturesChanged: (Bool) -> Void = { _ in }
  func askForPreviews() { previews.askOnce() }
  func composite(_ ids: @escaping () -> [UInt32]) { previews.overlayIDs = ids }
  var working: Bool { board.cards.contains { !$0.over } }
  var showPreviews: Bool {
    get { board.pictures }
    set { board.pictures = newValue; if window.isVisible { draw() } }
  }

  init() {
    window.hasShadow = true
    window.contentView = host
    board.press = { [weak self] what in self?.press(what) }
    board.drag = { [weak self] done in self?.drag(done) }
  }

  private func press(_ what: String) {
    switch what {
    case "stop": board.stopping = true; draw(); stop()
    case "large": board.large.toggle(); draw()
    case "pictures": showPreviews.toggle(); picturesChanged(showPreviews)
    case "copy":
      let some = board.cards.filter { $0.status == "done" && !$0.answer.isEmpty && $0.answer != "done" }
      NSPasteboard.general.clearContents()
      NSPasteboard.general.setString(some.count == 1 ? some[0].answer : some.map { "\($0.app): \($0.answer)" }.joined(separator: "\n"), forType: .string)
      closed = runId; hide()
    default: closed = runId; hide()
    }
  }

  /** the server's view of the latest run: {runId, running, tasks: [...]} */
  func update(_ m: [String: Any]) {
    let id = m["runId"] as? String ?? ""
    let running = m["running"] as? Bool ?? false
    let tasks = m["tasks"] as? [[String: Any]] ?? []
    if id != runId {
      runId = id
      board.cards = []; board.thumbs = [:]; board.stopping = false; board.large = false
      shotAt = [:]
      if !running { hide(); return } // a run that was already over when we connected isn't shown again
    }
    if id == closed { return }
    let old = Dictionary(uniqueKeysWithValues: board.cards.map { ($0.id, $0) })
    board.cards = tasks.map { d in
      var c = AgentCard()
      c.id = d["id"] as? String ?? ""
      c.app = (d["app"] as? String ?? "").replacingOccurrences(of: " Browser", with: "")
      c.goal = d["goal"] as? String ?? ""
      c.status = d["status"] as? String ?? "queued"
      c.now = d["now"] as? String ?? ""
      c.answer = (d["answer"] as? String ?? "").replacingOccurrences(of: "\n", with: " ")
      c.reason = d["reason"] as? String ?? ""
      c.seconds = (d["seconds"] as? NSNumber)?.doubleValue ?? 0
      c.windowId = (d["windowId"] as? NSNumber)?.uint32Value ?? 0
      c.startedAt = old[c.id]?.startedAt ?? (c.status == "running" ? CACurrentMediaTime() - c.seconds : nil)
      return c
    }
    if board.cards.isEmpty { hide(); return }
    // an answer leaves by itself; what went wrong gives more time to read it. The pointer on the card keeps it
    leaveAt = running ? nil : CACurrentMediaTime() + (board.cards.contains { $0.status == "failed" } ? 60 : 20)
    draw()
    window.alphaValue = 1
    window.orderFrontRegardless()
    start()
  }

  private func draw() {
    board.clock = CACurrentMediaTime()
    host.rootView = board
    if held == nil { place() }
  }

  // ---- where it stands: a corner of a screen, bottom right until it is dragged to another ----
  private struct Corner { var screen: NSScreen, right: Bool, bottom: Bool }
  private var corner: Corner {
    let d = UserDefaults.standard
    let screen = NSScreen.screens.first { $0.localizedName == d.string(forKey: "cardScreen") } ?? NSScreen.screens[0]
    return Corner(screen: screen, right: d.object(forKey: "cardRight") as? Bool ?? true, bottom: d.object(forKey: "cardBottom") as? Bool ?? true)
  }
  private func place(animated: Bool = false) {
    let size = host.fittingSize, c = corner, room = c.screen.visibleFrame.insetBy(dx: 16, dy: 16)
    let at = CGRect(x: c.right ? room.maxX - size.width : room.minX, y: c.bottom ? room.minY : room.maxY - size.height, width: size.width, height: size.height)
    if at == window.frame { return }
    let resized = at.size != window.frame.size
    window.setFrame(at, display: true, animate: animated && !Look.still)
    if resized { window.invalidateShadow() }
  }
  private func drag(_ done: Bool) {
    let mouse = NSEvent.mouseLocation, f = window.frame
    if held == nil { held = CGPoint(x: mouse.x - f.minX, y: mouse.y - f.minY) }
    if let h = held { window.setFrameOrigin(CGPoint(x: mouse.x - h.x, y: mouse.y - h.y)) }
    guard done else { return }
    held = nil
    guard let s = NSScreen.screens.first(where: { $0.frame.contains(mouse) }) else { place(animated: true); return }
    let d = UserDefaults.standard
    d.set(s.localizedName, forKey: "cardScreen")
    d.set(window.frame.midX > s.frame.midX, forKey: "cardRight")
    d.set(window.frame.midY < s.frame.midY, forKey: "cardBottom")
    place(animated: true)
  }

  private func hide() {
    timer?.invalidate(); timer = nil
    leaveAt = nil
    board.cards = []; board.thumbs = [:]
    window.orderOut(nil)
  }

  /** a fresh picture of each window that is worked in, about once a second */
  private func refreshPictures() {
    let now = CACurrentMediaTime(), working = board.cards.filter { !$0.over && $0.windowId != 0 }
    guard board.pictures, working.count <= 2 else { return }
    board.picturesAllowed = previews.allowed
    for c in working where now - (shotAt[c.windowId] ?? 0) >= (RECORDING ? 0.35 : 1.0) {
      shotAt[c.windowId] = now
      let id = c.windowId
      previews.capture(id, width: Board.WIDTH - 40) { [weak self] img in
        guard let self, let img, self.board.cards.contains(where: { $0.windowId == id }) else { return }
        self.board.thumbs[id] = img
        self.draw()
      }
    }
  }

  private func start() {
    guard timer == nil else { return }
    var second = 0
    let t = Timer(timeInterval: 0.1, repeats: true) { [weak self] _ in
      guard let self else { return }
      if let h = self.leaveAt {
        if self.held != nil || self.window.frame.contains(NSEvent.mouseLocation) { self.leaveAt = max(h, CACurrentMediaTime() + 5); self.window.alphaValue = 1; return }
        let left = h - CACurrentMediaTime()
        if left <= 0 { self.hide(); return }
        if left < 1 { self.window.alphaValue = left } // fades over the last second
        return
      }
      self.refreshPictures()
      let s = Int(CACurrentMediaTime())
      if s != second { second = s; self.draw() } // the seconds
    }
    RunLoop.main.add(t, forMode: .common)
    timer = t
  }
}
