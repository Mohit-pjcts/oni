// Stage Overlay: the on-screen half of Stage — Onstage's voice and drawings, Backstage's agent widgets (macOS, AppKit,
// no dependencies).
//
//  * Control + Option: HOLD to talk (on-device speech recognition), TAP to type in a box at the cursor. The server
//    decides what it was: a job for the agents ("compute 128 times 37 in Calculator") or a question about the screen.
//  * While agents work, a card in the bottom-right corner (Cards.swift) says what is being done and what came of it, with
//    Stop, Close and Copy, and a live picture of the window (ScreenCaptureKit; needs Screen Recording).
//    A press or text insert flashes a ring where it happened, if that window can be seen there.
//    The moment the keys go down, the server is told to capture the screen (so this app's own windows are not in it).
//  * A bubble beside the cursor (Bubble.swift) shows listening / thinking / the answer, and flies to the thing it is explaining.
//  * All of it wears Oni's colours and type, light or dark with the Mac (Look.swift).
//  * Click-through, transparent windows over every screen draw what the server sends: rings, boxes, circles,
//    underlines, arrows and labels, which draw themselves in and fade away (a lesson step stays until "next").
//  * Answers are spoken in the language they are written in.
//  * Keys: Esc stops the voice (press it again to clear the drawings); Option + → / ← move through a lesson
//    (Control + Option alone stays the talk / type key).
//    They are global hotkeys (no permission needed), registered only while they mean something, so the rest of the
//    time Esc and the arrows belong to your apps.
//  * All of this app's windows are excluded from screen captures (sharingType = .none).
//
// It talks to the Stage server over a local WebSocket (ws://127.0.0.1:3000-3009/overlay?token=…, the token read from
// the server file Stage writes each launch). Build: scripts/build-overlay.sh
import AppKit
import AVFoundation
import Carbon.HIToolbox
import ScreenCaptureKit
import NaturalLanguage
import Speech

// MARK: - look

let OFFSET = CGPoint(x: 30, y: 10) // the bubble stands this far right of / below the pointer
/** recording mode (--record): screen recordings show the cursors, widgets and drawings (normally this app's windows
 *  are never captured). Explain mode's own screenshot still sees a clean screen: the overlay hides for that instant */
let RECORDING = CommandLine.arguments.contains("--record") || CommandLine.arguments.contains("--visible-in-captures")
let SHARING: NSWindow.SharingType = RECORDING ? .readOnly : .none

// MARK: - geometry: the server speaks GLOBAL points, origin top-left of the main display (like Cua's frames)

func primaryHeight() -> CGFloat { NSScreen.screens.first?.frame.height ?? 0 }
func cocoa(_ p: CGPoint) -> CGPoint { CGPoint(x: p.x, y: primaryHeight() - p.y) }
func topLeft(_ p: CGPoint) -> CGPoint { CGPoint(x: p.x, y: primaryHeight() - p.y) }

struct Shape {
  var kind: String
  var rect: CGRect = .zero
  var from: CGPoint = .zero
  var to: CGPoint = .zero
  var text: String = ""

  init?(_ d: [String: Any]) {
    guard let k = d["kind"] as? String else { return nil }
    kind = k
    func n(_ key: String) -> CGFloat? { (d[key] as? NSNumber).map { CGFloat(truncating: $0) } }
    func pt(_ key: String) -> CGPoint? {
      guard let o = d[key] as? [String: Any], let x = o["x"] as? NSNumber, let y = o["y"] as? NSNumber else { return nil }
      return CGPoint(x: CGFloat(truncating: x), y: CGFloat(truncating: y))
    }
    if let x = n("x"), let y = n("y") { rect = CGRect(x: x, y: y, width: n("w") ?? 0, height: n("h") ?? 0) }
    from = pt("from") ?? .zero
    to = pt("to") ?? .zero
    text = d["text"] as? String ?? ""
  }

  /** where the buddy flies to: just right of the thing */
  var anchor: CGPoint {
    switch kind {
    case "arrow": return CGPoint(x: to.x + 14, y: to.y + 10)
    case "label": return CGPoint(x: rect.minX + 14, y: rect.minY + 14)
    default: return CGPoint(x: rect.maxX + 10, y: rect.midY)
    }
  }
}

// MARK: - drawing layer (one click-through window per screen)

final class DrawView: NSView {
  var items: [(shape: Shape, born: CFTimeInterval)] = []
  var origin: CGPoint = .zero // this screen's top-left, in global top-left points
  override var isFlipped: Bool { true }

  var animating: Bool { items.contains { CACurrentMediaTime() - $0.born < 0.9 } }

  override func draw(_ dirty: NSRect) {
    NSColor.clear.setFill()
    dirty.fill(using: .copy)
    guard let ctx = NSGraphicsContext.current?.cgContext else { return }
    ctx.saveGState()
    ctx.translateBy(x: -origin.x, y: -origin.y)
    let now = CACurrentMediaTime()
    for (i, it) in items.enumerated() {
      // shapes draw themselves in one after another
      let t = max(0, now - it.born - Double(i) * 0.12)
      draw(it.shape, Look.still ? 1 : CGFloat(min(1, t / 0.45)))
    }
    ctx.restoreGState()
  }

  /** the mark's colour with an edge in the panel's, so it can be seen on any page */
  private func stroke(_ path: NSBezierPath, length: CGFloat, _ p: CGFloat, width: CGFloat = 5) {
    path.lineCapStyle = .round
    path.lineJoinStyle = .round
    if p < 1 { path.setLineDash([max(0.1, length * p), length * 2], count: 2, phase: 0) }
    for (colour, w) in [(Look.now.panel, width + 4), (Look.now.mark, width)] { colour.setStroke(); path.lineWidth = w; path.stroke() }
  }

  private func label(_ text: String, at p: CGPoint, below: Bool = false, right: Bool = false, left: Bool = false, alpha: CGFloat) {
    guard !text.isEmpty, alpha > 0 else { return }
    let attrs: [NSAttributedString.Key: Any] = [.font: Look.font(18, 600), .foregroundColor: Look.now.ink.withAlphaComponent(alpha)]
    let s = NSAttributedString(string: text, attributes: attrs)
    let size = s.boundingRect(with: CGSize(width: 320, height: 240), options: [.usesLineFragmentOrigin]).size
    // below: centred under p · right: to the right of p, vertically centred (beside a line of text) · else: above-right
    var r = right
      ? CGRect(x: p.x + 10, y: p.y - (size.height + 16) / 2, width: size.width + 28, height: size.height + 16)
      : CGRect(x: p.x - (below ? size.width / 2 + 14 : -10), y: below ? p.y + 8 : p.y - size.height - 26, width: size.width + 28, height: size.height + 16)
    if left { r.origin = CGPoint(x: p.x - r.width - 10, y: p.y - r.height / 2) }
    let screen = CGRect(origin: origin, size: bounds.size)
    r.origin.x = min(max(r.minX, screen.minX + 4), screen.maxX - r.width - 4)
    r.origin.y = min(max(r.minY, screen.minY + 4), screen.maxY - r.height - 4)
    let bubble = NSBezierPath(roundedRect: r, xRadius: 10, yRadius: 10)
    Look.now.panel.withAlphaComponent(alpha).setFill()
    bubble.fill()
    Look.now.mark.withAlphaComponent(alpha).setStroke()
    bubble.lineWidth = 2
    bubble.stroke()
    s.draw(with: r.insetBy(dx: 14, dy: 8), options: [.usesLineFragmentOrigin])
  }

  private func draw(_ s: Shape, _ p: CGFloat) {
    let textAlpha = max(0, min(1, (p - 0.6) / 0.4))
    switch s.kind {
    case "ring", "box":
      let r = s.rect.insetBy(dx: s.kind == "ring" ? -6 : -3, dy: s.kind == "ring" ? -6 : -3)
      let path = NSBezierPath(roundedRect: r, xRadius: s.kind == "ring" ? min(12, r.height / 2) : 4, yRadius: s.kind == "ring" ? min(12, r.height / 2) : 4)
      stroke(path, length: 2 * (r.width + r.height), p)
      label(s.text, at: CGPoint(x: r.midX, y: r.maxY), below: true, alpha: textAlpha)
    case "circle":
      let r = s.rect.insetBy(dx: -max(10, s.rect.width * 0.12), dy: -max(10, s.rect.height * 0.25))
      stroke(NSBezierPath(ovalIn: r), length: .pi * (r.width + r.height) / 2, p)
      label(s.text, at: CGPoint(x: r.midX, y: r.maxY), below: true, alpha: textAlpha)
    case "underline":
      let y = s.rect.maxY + 3
      let path = NSBezierPath()
      path.move(to: CGPoint(x: s.rect.minX, y: y))
      path.curve(to: CGPoint(x: s.rect.maxX, y: y), controlPoint1: CGPoint(x: s.rect.minX + s.rect.width * 0.33, y: y + 3), controlPoint2: CGPoint(x: s.rect.minX + s.rect.width * 0.66, y: y - 2))
      stroke(path, length: s.rect.width, p)
      label(s.text, at: CGPoint(x: s.rect.maxX, y: s.rect.midY), right: true, alpha: textAlpha) // beside the line, never over the next one
    case "arrow":
      let a = s.from, b = s.to
      let mid = CGPoint(x: (a.x + b.x) / 2, y: (a.y + b.y) / 2)
      let len = hypot(b.x - a.x, b.y - a.y)
      let c = CGPoint(x: mid.x - (b.y - a.y) * 0.22, y: mid.y + (b.x - a.x) * 0.22) // a gentle curve
      let path = NSBezierPath()
      path.move(to: a)
      path.curve(to: b, controlPoint1: c, controlPoint2: c)
      stroke(path, length: len * 1.1, p)
      if p > 0.85 {
        let ang = atan2(b.y - c.y, b.x - c.x)
        let head = NSBezierPath()
        for d in [CGFloat.pi * 0.84, -CGFloat.pi * 0.84] {
          head.move(to: b)
          head.line(to: CGPoint(x: b.x + 20 * cos(ang + d), y: b.y + 20 * sin(ang + d)))
        }
        stroke(head, length: 40, 1)
      }
      // behind the tail, on the side the arrow comes from
      if abs(b.y - a.y) > abs(b.x - a.x) { label(s.text, at: CGPoint(x: a.x, y: b.y < a.y ? a.y : a.y - 58), below: true, alpha: textAlpha) }
      else if b.x < a.x { label(s.text, at: a, right: true, alpha: textAlpha) }
      else { label(s.text, at: a, left: true, alpha: textAlpha) }
    case "label":
      if p > 0 {
        for (colour, r) in [(Look.now.panel, 9.0), (Look.now.mark, 7.0)] {
          colour.setFill()
          NSBezierPath(ovalIn: CGRect(x: s.rect.minX - r, y: s.rect.minY - r, width: 2 * r, height: 2 * r)).fill()
        }
      }
      label(s.text, at: CGPoint(x: s.rect.minX, y: s.rect.minY), alpha: min(1, p * 1.5))
    default: break
    }
  }
}

final class Canvas {
  private var layers: [(window: NSWindow, view: DrawView)] = []
  private var timer: Timer?
  private var fadeAt: CFTimeInterval?

  init() {
    build()
    NotificationCenter.default.addObserver(forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main) { [weak self] _ in self?.build() }
  }

  private func build() {
    for l in layers { l.window.orderOut(nil) }
    layers = NSScreen.screens.map { screen in
      let w = NSWindow(contentRect: screen.frame, styleMask: .borderless, backing: .buffered, defer: false)
      w.isOpaque = false
      w.backgroundColor = .clear
      w.hasShadow = false
      w.ignoresMouseEvents = true
      w.level = .screenSaver
      w.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
      w.sharingType = SHARING // never in a screenshot
      let v = DrawView(frame: CGRect(origin: .zero, size: screen.frame.size))
      v.origin = CGPoint(x: screen.frame.minX, y: primaryHeight() - screen.frame.maxY)
      w.contentView = v
      w.orderFrontRegardless()
      return (w, v)
    }
  }

  func show(_ shapes: [Shape], fadeMs: Double) {
    let now = CACurrentMediaTime()
    for l in layers {
      l.window.alphaValue = 1
      l.view.items = shapes.map { ($0, now) }
      l.view.needsDisplay = true
    }
    fadeAt = fadeMs > 0 && !shapes.isEmpty ? now + fadeMs / 1000 : nil
    tick()
  }

  func clear() {
    fadeAt = nil
    for l in layers { l.view.items = []; l.view.needsDisplay = true; l.window.alphaValue = 1 }
  }

  private func tick() {
    timer?.invalidate()
    timer = Timer(timeInterval: 1.0 / 60, repeats: true) { [weak self] t in
      guard let self else { t.invalidate(); return }
      var busy = false
      for l in self.layers where l.view.animating { l.view.needsDisplay = true; busy = true }
      if let f = self.fadeAt {
        let left = f - CACurrentMediaTime()
        if left <= 0 { self.clear() } else {
          busy = true
          if left < 0.6 { for l in self.layers { l.window.alphaValue = CGFloat(left / 0.6) } }
        }
      }
      if !busy { t.invalidate() }
    }
    RunLoop.main.add(timer!, forMode: .common)
  }
}

// MARK: - where the agents act: a quick ring in the agent's colour on each press / text insert

/** one agent's cursor: glides from where it was to where the agent acts, then a ripple there */
struct AgentCursor {
  var name: String
  var colour: NSColor
  var from: CGPoint
  var to: CGPoint
  var start: CFTimeInterval
  var last: CFTimeInterval // last action (the cursor fades a few seconds after the agent stops)
  static let glide = 0.32
  func position(_ now: CFTimeInterval) -> CGPoint {
    let k = min(1, max(0, (now - start) / AgentCursor.glide))
    let e = 1 - pow(1 - k, 3) // ease-out
    // a slight arc, like a hand moving
    let mid = CGPoint(x: (from.x + to.x) / 2, y: (from.y + to.y) / 2 - min(80, hypot(to.x - from.x, to.y - from.y) * 0.15))
    let a = CGPoint(x: from.x + (mid.x - from.x) * e, y: from.y + (mid.y - from.y) * e)
    let b = CGPoint(x: mid.x + (to.x - mid.x) * e, y: mid.y + (to.y - mid.y) * e)
    return CGPoint(x: a.x + (b.x - a.x) * e, y: a.y + (b.y - a.y) * e)
  }
}

final class PulseView: NSView {
  var items: [(rect: CGRect, colour: NSColor, born: CFTimeInterval)] = []
  var cursors: [String: AgentCursor] = [:]
  var origin = CGPoint.zero // this screen's top-left in global top-left coordinates
  override var isFlipped: Bool { true }
  static let life = 0.7
  static let linger = 4.0 // seconds a cursor stays after its agent's last action

  override func draw(_ dirty: NSRect) {
    NSColor.clear.setFill()
    dirty.fill(using: .copy)
    let now = CACurrentMediaTime()
    for p in items where now >= p.born {
      let k = min(1, (now - p.born) / PulseView.life) // 0 → 1
      let grow = CGFloat(2 + 10 * k)
      let r = p.rect.offsetBy(dx: -origin.x, dy: -origin.y).insetBy(dx: -grow, dy: -grow)
      let path = NSBezierPath(roundedRect: r, xRadius: min(12, r.height / 2), yRadius: min(12, r.height / 2))
      for (colour, w) in [(Look.now.panel, 7.0), (p.colour, 4.0)] { colour.withAlphaComponent(1 - k).setStroke(); path.lineWidth = w; path.stroke() }
    }
    for c in cursors.values {
      let idle = now - c.last
      let alpha = idle < PulseView.linger ? 1 : max(0, 1 - (idle - PulseView.linger) / 0.6)
      guard alpha > 0 else { continue }
      let p = c.position(now)
      drawCursor(at: CGPoint(x: p.x - origin.x, y: p.y - origin.y), c.colour, c.name, CGFloat(alpha))
    }
  }

  /** an arrow pointer in the agent's colour, white outline, with its name in a pill */
  private func drawCursor(at p: CGPoint, _ colour: NSColor, _ name: String, _ alpha: CGFloat) {
    let arrow = NSBezierPath()
    let pts: [(CGFloat, CGFloat)] = [(0, 0), (0, 22), (6, 16.5), (10.5, 26), (14.5, 24.2), (10.2, 15), (17.5, 15)]
    arrow.move(to: CGPoint(x: p.x + pts[0].0, y: p.y + pts[0].1))
    for q in pts.dropFirst() { arrow.line(to: CGPoint(x: p.x + q.0, y: p.y + q.1)) }
    arrow.close()
    NSGraphicsContext.saveGraphicsState()
    let sh = NSShadow(); sh.shadowColor = NSColor.black.withAlphaComponent(0.45 * alpha); sh.shadowBlurRadius = 6; sh.shadowOffset = NSSize(width: 0, height: -2); sh.set()
    colour.withAlphaComponent(alpha).setFill(); arrow.fill()
    NSGraphicsContext.restoreGraphicsState()
    NSColor.white.withAlphaComponent(alpha).setStroke(); arrow.lineWidth = 1.6; arrow.stroke()
    let text = NSAttributedString(string: name, attributes: [.font: Look.font(15, 600), .foregroundColor: NSColor.white.withAlphaComponent(alpha)])
    let size = text.size()
    let pill = CGRect(x: p.x + 16, y: p.y + 22, width: size.width + 14, height: size.height + 6)
    let path = NSBezierPath(roundedRect: pill, xRadius: pill.height / 2, yRadius: pill.height / 2)
    colour.withAlphaComponent(0.92 * alpha).setFill(); path.fill()
    text.draw(at: CGPoint(x: pill.minX + 7, y: pill.minY + 3))
  }
}

final class Pulses {
  private var layers: [(window: NSWindow, view: PulseView)] = []
  private var timer: Timer?
  private var cursors: [String: AgentCursor] = [:]

  init() {
    build()
    NotificationCenter.default.addObserver(forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main) { [weak self] _ in self?.build() }
  }

  private func build() {
    for l in layers { l.window.orderOut(nil) }
    layers = NSScreen.screens.map { screen in
      let w = NSWindow(contentRect: screen.frame, styleMask: .borderless, backing: .buffered, defer: false)
      w.isOpaque = false
      w.backgroundColor = .clear
      w.hasShadow = false
      w.ignoresMouseEvents = true
      w.level = .floating
      w.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
      w.sharingType = SHARING // never in a screenshot (the agents' reads and explain mode never see it)
      let v = PulseView(frame: CGRect(origin: .zero, size: screen.frame.size))
      v.origin = CGPoint(x: screen.frame.minX, y: primaryHeight() - screen.frame.maxY)
      w.contentView = v
      w.orderFrontRegardless()
      return (w, v)
    }
  }

  /** the cursor layer's windows (one per screen): the previews composite them over each agent's window */
  var windowIDs: [UInt32] { layers.map { UInt32($0.window.windowNumber) } }

  /** is this window the one you see at this point? Work in a window that is covered, or on another desktop, leaves no mark on yours */
  static func seen(_ id: UInt32, at p: CGPoint) -> Bool {
    let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? [] // front to back
    let top = list.first { w in
      guard w[kCGWindowLayer as String] as? Int == 0, w[kCGWindowAlpha as String] as? Double ?? 1 > 0.05, let b = w[kCGWindowBounds as String] else { return false }
      return CGRect(dictionaryRepresentation: b as! CFDictionary)?.contains(p) ?? false
    }
    return (top?[kCGWindowNumber as String] as? NSNumber)?.uint32Value == id
  }

  /** an agent acted at `rect`: its cursor glides there, and a ring ripples when it arrives */
  func flash(_ rect: CGRect, _ colour: NSColor, agent: String = "", window: UInt32 = 0) {
    guard window == 0 || Pulses.seen(window, at: CGPoint(x: rect.midX, y: rect.midY)) else { return }
    let now = CACurrentMediaTime()
    let target = CGPoint(x: rect.midX, y: rect.midY)
    var arrive = now
    if !agent.isEmpty {
      let from: CGPoint
      if let c = cursors[agent] { from = c.position(now) } else { from = CGPoint(x: target.x - 120, y: target.y + 90) } // enters from the lower left
      cursors[agent] = AgentCursor(name: agent, colour: colour, from: from, to: target, start: now, last: now)
      arrive = now + AgentCursor.glide
    }
    for l in layers { l.view.items.append((rect, colour, arrive)); l.view.cursors = cursors; l.window.orderFrontRegardless() }
    guard timer == nil else { return }
    let t = Timer(timeInterval: 1.0 / 60, repeats: true) { [weak self] t in
      guard let self else { t.invalidate(); return }
      let now = CACurrentMediaTime()
      self.cursors = self.cursors.filter { now - $0.value.last < PulseView.linger + 0.7 }
      for l in self.layers {
        l.view.items.removeAll { now - $0.born > PulseView.life }
        l.view.cursors = self.cursors
        l.view.needsDisplay = true
      }
      if self.cursors.isEmpty && self.layers.allSatisfy({ $0.view.items.isEmpty }) { t.invalidate(); self.timer = nil }
    }
    RunLoop.main.add(t, forMode: .common)
    timer = t
  }
}

// MARK: - voice in (the sound goes to Stage, which has it written out by ElevenLabs; the Mac's own recognition runs beside it), voice out

final class Listener {
  private let engine = AVAudioEngine()
  private var request: SFSpeechAudioBufferRecognitionRequest?
  private var task: SFSpeechRecognitionTask?
  private let recognizer = SFSpeechRecognizer(locale: Locale.current) ?? SFSpeechRecognizer(locale: Locale(identifier: "en-US"))
  private(set) var text = ""
  private var finished: ((String) -> Void)?
  private var session = 0 // each hold is one session: a late result from the last hold must not act on this one
  /** the sound of the hold, 16 kHz 16 bit mono, a tenth of a second at a time */
  var sound: ((Data) -> Void)?
  var level: ((CGFloat) -> Void)? // how loud it is, 0 to 1
  /** every piece of sound, whoever it is for: hands-free listens to it */
  var always: ((AVAudioPCMBuffer) -> Void)?
  private var kept: [AVAudioPCMBuffer] = [] // heard before it was clear that the keys are held, not tapped
  private(set) var running = false // the microphone is open
  private var hearing = false // for a hold
  private let convert = Converter()
  private var piece = Data()
  static let FORMAT = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true)!

  /** hands-free keeps the microphone open between holds */
  var keepOpen = false { didSet { if keepOpen != oldValue { if keepOpen { _ = run() } else if !hearing { halt() } } } }

  private func run() -> Bool {
    if running { return true }
    guard ready else { return false }
    if let room { running = true; pour(room); return true }
    let input = engine.inputNode
    if var id = keepOpen ? microphoneToKeepOpen() : nil, let unit = input.audioUnit {
      AudioUnitSetProperty(unit, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0, &id, UInt32(MemoryLayout<AudioDeviceID>.size))
    }
    let format = input.outputFormat(forBus: 0)
    guard format.channelCount > 0, format.sampleRate > 0 else { return false }
    input.removeTap(onBus: 0)
    input.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buf, _ in
      DispatchQueue.main.async { self?.took(buf) }
    }
    engine.prepare()
    do { try engine.start(); running = true } catch { input.removeTap(onBus: 0) }
    return running
  }
  private func halt() {
    guard running else { return }
    running = false
    engine.stop()
    engine.inputNode.removeTap(onBus: 0)
  }
  /** another microphone was plugged in or taken away: the engine has stopped by itself */
  func deviceChanged() {
    guard running, room == nil else { return }
    halt()
    if keepOpen || hearing { _ = run() }
  }

  /** testing (--room file): what is heard in the room, instead of the microphone */
  var room: AVAudioFile?
  private func pour(_ file: AVAudioFile) {
    let frames = AVAudioFrameCount(file.processingFormat.sampleRate / 50)
    Timer.scheduledTimer(withTimeInterval: 0.02, repeats: true) { [weak self] t in
      guard let self, let buf = AVAudioPCMBuffer(pcmFormat: file.processingFormat, frameCapacity: frames) else { t.invalidate(); return }
      if (try? file.read(into: buf, frameCount: frames)) == nil || buf.frameLength == 0 { // the room falls silent
        buf.frameLength = frames
        for c in 0..<Int(buf.format.channelCount) { buf.floatChannelData?[c].update(repeating: 0, count: Int(frames)) }
      }
      self.took(buf)
    }
  }

  /** a hold begins: listen from now on, so the first word is whole (starting later cut it: "Open GitHub" became "Hub").
   *  `with`: sound from before, when it was the voice itself that began the hold */
  func open(with before: [AVAudioPCMBuffer] = []) {
    guard recording == nil, !hearing, run() else { return }
    hearing = true
    kept = before
    piece = Data()
    for b in before { pass(b) }
  }

  private func took(_ raw: AVAudioPCMBuffer) {
    guard let buf = convert(raw, to: Self.FORMAT) else { return }
    if hearing {
      if let request { request.append(buf) } else { kept.append(buf) }
      pass(buf)
    }
    always?(buf)
  }

  private func pass(_ raw: AVAudioPCMBuffer) {
    guard let sound, let out = convert(raw, to: Self.FORMAT), let p = out.int16ChannelData else { return }
    let samples = UnsafeBufferPointer(start: p[0], count: Int(out.frameLength))
    piece.append(samples)
    if let level, !samples.isEmpty {
      let power = samples.reduce(0.0) { $0 + Double($1) * Double($1) } / Double(samples.count)
      let loud = CGFloat(min(1, max(0, (10 * log10(max(power, 1) / (32768 * 32768)) + 55) / 40))) // -55 dB is a quiet room, -15 a loud voice
      DispatchQueue.main.async { level(loud) }
    }
    if piece.count >= 3200 { sound(piece); piece = Data() }
  }

  private func quiet() {
    guard hearing else { return }
    hearing = false
    if !keepOpen { halt() }
    if !piece.isEmpty { sound?(piece); piece = Data() }
  }

  /** a tap, or the words are known already: nothing more is wanted from this hold */
  func cancel() {
    quiet()
    session += 1
    finished = nil
    kept = []
    task?.cancel()
    task = nil
    request = nil
  }

  static func askPermission() {
    SFSpeechRecognizer.requestAuthorization { _ in }
    AVCaptureDevice.requestAccess(for: .audio) { _ in }
  }

  var ready: Bool {
    SFSpeechRecognizer.authorizationStatus() == .authorized && AVCaptureDevice.authorizationStatus(for: .audio) == .authorized && (recognizer?.isAvailable ?? false)
  }

  func start(partial: @escaping (String) -> Void) -> Bool {
    guard ready, let recognizer else { return false }
    if finished != nil { finish() } // the last hold's words were still on their way: it gets what was heard so far
    task?.cancel()
    task = nil
    session += 1
    let id = session
    text = ""
    before = ""
    latest = ""
    let req = SFSpeechAudioBufferRecognitionRequest()
    req.shouldReportPartialResults = true
    if recognizer.supportsOnDeviceRecognition { req.requiresOnDeviceRecognition = true } // nothing leaves the Mac
    request = req
    if let recording { play(recording, into: req, session: id) } else {
      open()
      guard hearing else { request = nil; return false }
      for buf in kept { req.append(buf) }
      kept = []
    }
    task = recognizer.recognitionTask(with: req) { [weak self] result, error in
      DispatchQueue.main.async {
        guard let self, self.session == id else { return }
        if let r = result {
          self.text = self.joined(r.bestTranscription.formattedString)
          partial(self.text)
        }
        if error != nil || (result?.isFinal ?? false) { self.finish() }
      }
    }
    return true
  }

  /** testing (--hear file): a recorded voice instead of the microphone, at the speed it was spoken */
  var recording: AVAudioFile?
  var recordingEnded: (() -> Void)?
  private func play(_ file: AVAudioFile, into req: SFSpeechAudioBufferRecognitionRequest, session id: Int) {
    let frames = AVAudioFrameCount(file.processingFormat.sampleRate / 20)
    Timer.scheduledTimer(withTimeInterval: 0.05, repeats: true) { [weak self] t in
      guard let self, self.session == id else { t.invalidate(); return }
      guard let buf = AVAudioPCMBuffer(pcmFormat: file.processingFormat, frameCapacity: frames),
            (try? file.read(into: buf, frameCount: frames)) != nil, buf.frameLength > 0 else { t.invalidate(); self.recordingEnded?(); return }
      req.append(buf)
      self.pass(buf)
    }
  }

  private var before = "" // what was said before the recogniser started over
  private var latest = ""

  /** on-device recognition starts its text again from nothing after a pause: what came before the pause is kept in front of it */
  private func joined(_ now: String) -> String {
    let a = latest.lowercased().split(separator: " "), b = now.lowercased().split(separator: " ")
    let same = zip(a, b).prefix { $0 == $1 }.count
    if a.count >= 3, b.count <= a.count / 2, same == 0 { before = before.isEmpty ? latest : before + " " + latest }
    latest = now
    return before.isEmpty ? now : before + " " + now
  }

  /** stop listening; `done` gets the final text (or what was heard so far, after at most 1.2 s) */
  func stop(_ done: @escaping (String) -> Void) {
    finished = done
    let id = session
    quiet()
    request?.endAudio()
    DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) { [weak self] in
      guard let self, self.session == id else { return }
      self.finish()
    }
  }

  private func finish() {
    guard let f = finished else { return }
    finished = nil
    task?.cancel()
    task = nil
    request = nil
    f(text)
  }
}

final class Voice: NSObject, AVSpeechSynthesizerDelegate, AVAudioPlayerDelegate {
  private let synth = AVSpeechSynthesizer()
  private var player: AVAudioPlayer?
  private enum Part { case mp3(Data), text(String) }
  private var queue: [Part] = []
  private var busy = false
  var talking: Bool { busy }
  var done: (() -> Void)?
  override init() { super.init(); synth.delegate = self }

  /** the Mac's own voice, picked for the language of the text (replaces whatever is playing) */
  func speak(_ text: String) {
    stop()
    enqueue(.text(text))
  }

  /** the next part of an answer, played after the parts before it: an MP3 the server fetched, or text */
  func add(mp3: Data) { enqueue(.mp3(mp3)) }
  func add(text: String) { enqueue(.text(text)) }

  private func enqueue(_ p: Part) {
    queue.append(p)
    if !busy { next() }
  }

  private func next() {
    guard !queue.isEmpty else { busy = false; done?(); return }
    busy = true
    switch queue.removeFirst() {
    case .mp3(let data):
      if let p = try? AVAudioPlayer(data: data) {
        p.delegate = self
        player = p
        if p.play() { return }
      }
      player = nil
      next()
    case .text(let text):
      let u = AVSpeechUtterance(string: text)
      let lang = NLLanguageRecognizer.dominantLanguage(for: text)?.rawValue ?? "en"
      let code = ["zh-Hans": "zh-CN", "zh-Hant": "zh-HK", "en": Locale.current.identifier.hasPrefix("en") ? Locale.current.identifier.replacingOccurrences(of: "_", with: "-") : "en-US"][lang] ?? lang
      u.voice = AVSpeechSynthesisVoice(language: code) ?? AVSpeechSynthesisVoice(language: "en-US")
      synth.speak(u)
    }
  }

  func stop() {
    queue.removeAll()
    busy = false
    if synth.isSpeaking { synth.stopSpeaking(at: .immediate) }
    player?.stop()
    player = nil
  }
  func speechSynthesizer(_ s: AVSpeechSynthesizer, didFinish u: AVSpeechUtterance) { if busy { next() } }
  func audioPlayerDidFinishPlaying(_ p: AVAudioPlayer, successfully ok: Bool) { if p === player { player = nil; next() } }
}

// MARK: - typing box (tap the hotkey)

final class KeyPanel: NSPanel {
  override var canBecomeKey: Bool { true }
}

final class TypeBox: NSObject, NSTextFieldDelegate {
  private let panel = KeyPanel(contentRect: CGRect(x: 0, y: 0, width: 600, height: 96), styleMask: [.borderless], backing: .buffered, defer: false)
  private let field = NSTextField()
  private let bg = NSView()
  private let hint = NSTextField(labelWithString: "Return to send, Esc to close. Hold ⌃⌥ to say it instead.")
  var submit: ((String) -> Void)?
  var closed: (() -> Void)?
  var isOpen: Bool { panel.isVisible }

  override init() {
    super.init()
    panel.isOpaque = false
    panel.backgroundColor = .clear
    panel.level = .screenSaver
    panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
    panel.sharingType = SHARING
    bg.frame = panel.contentLayoutRect
    bg.wantsLayer = true
    bg.layer?.cornerRadius = 16
    bg.layer?.borderWidth = 2
    field.frame = CGRect(x: 20, y: 46, width: 560, height: 32)
    field.isBordered = false
    field.drawsBackground = false
    field.focusRingType = .none
    field.setAccessibilityLabel("Ask Oni")
    hint.frame = CGRect(x: 20, y: 14, width: 560, height: 24)
    bg.addSubview(hint)
    field.delegate = self
    bg.addSubview(field)
    panel.contentView = bg
  }

  func open(near p: CGPoint) {
    let look = Look.now
    bg.layer?.backgroundColor = look.panel.cgColor
    bg.layer?.borderColor = look.mark.cgColor
    field.textColor = look.ink
    field.font = Look.font(21, 450)
    field.placeholderAttributedString = NSAttributedString(string: "Ask about your screen, or give Oni a job", attributes: [.foregroundColor: look.ink2, .font: Look.font(21)])
    hint.font = Look.font(15)
    hint.textColor = look.ink2
    let c = cocoa(CGPoint(x: p.x + 20, y: p.y + 24))
    let screen = NSScreen.screens.first { $0.frame.contains(c) } ?? NSScreen.main
    var o = CGPoint(x: c.x, y: c.y - 96)
    if let f = screen?.visibleFrame { o.x = min(max(o.x, f.minX + 8), f.maxX - 608); o.y = min(max(o.y, f.minY + 8), f.maxY - 104) }
    panel.setFrameOrigin(o)
    field.stringValue = ""
    NSApp.activate(ignoringOtherApps: true)
    panel.makeKeyAndOrderFront(nil)
    panel.makeFirstResponder(field)
  }

  func close() {
    guard panel.isVisible else { return }
    panel.orderOut(nil)
    closed?()
  }

  func control(_ c: NSControl, textView: NSTextView, doCommandBy sel: Selector) -> Bool {
    if sel == #selector(NSResponder.insertNewline(_:)) {
      let t = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
      close()
      if !t.isEmpty { submit?(t) }
      return true
    }
    if sel == #selector(NSResponder.cancelOperation(_:)) { close(); return true }
    return false
  }
}

// MARK: - keys (global hotkeys via Carbon: no Accessibility or Input Monitoring permission needed)

final class HotKeys {
  static var shared: HotKeys?
  private var refs: [UInt32: EventHotKeyRef] = [:]
  private var actions: [UInt32: () -> Void] = [:]

  init() {
    HotKeys.shared = self
    var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
    InstallEventHandler(GetApplicationEventTarget(), { _, event, _ in
      var id = EventHotKeyID()
      GetEventParameter(event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID), nil, MemoryLayout<EventHotKeyID>.size, nil, &id)
      DispatchQueue.main.async { HotKeys.shared?.actions[id.id]?() }
      return noErr
    }, 1, &spec, nil, nil)
  }

  /** register (on) or release (off) one key; only while it's on does the key stop reaching other apps */
  func set(_ id: UInt32, key: Int, mods: Int = 0, on: Bool, action: @escaping () -> Void) {
    if on, refs[id] == nil {
      var ref: EventHotKeyRef?
      let hk = EventHotKeyID(signature: OSType(0x4253_544B), id: id) // 'BSTK'
      if RegisterEventHotKey(UInt32(key), UInt32(mods), hk, GetApplicationEventTarget(), 0, &ref) == noErr, let ref {
        refs[id] = ref
        actions[id] = action
      }
    } else if !on, let ref = refs[id] {
      UnregisterEventHotKey(ref)
      refs[id] = nil
    }
  }
}

// MARK: - link to the Stage server

final class Link: NSObject {
  private var socket: URLSessionWebSocketTask?
  private var ports: [Int]
  private var portIndex = 0
  private(set) var connectedPort: Int?
  var onMessage: (([String: Any]) -> Void)?
  var onStatus: ((String) -> Void)?

  init(ports: [Int]) { self.ports = ports }

  /// this launch's token, from the server file Stage writes each time it starts (STAGE_SERVER_FILE, or
  /// ~/Library/Application Support/Stage/server.json): read on every connect, so a restarted Stage is found again
  static func token() -> String {
    let path = ProcessInfo.processInfo.environment["STAGE_SERVER_FILE"]
      ?? (NSHomeDirectory() as NSString).appendingPathComponent("Library/Application Support/Stage/server.json")
    guard let data = FileManager.default.contents(atPath: path),
          let j = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
          let t = j["token"] as? String else { return "" }
    return t.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? ""
  }

  func connect() {
    let port = ports[portIndex % ports.count]
    let task = URLSession.shared.webSocketTask(with: URL(string: "ws://127.0.0.1:\(port)/overlay?token=\(Link.token())")!)
    task.maximumMessageSize = 8 << 20 // spoken answers arrive as MP3 (about 20 KB a second)
    socket = task
    task.resume()
    // read from the start: the server may send something the moment we connect (the agents' widgets), and an unread
    // message holds back the ping's reply, which would leave us waiting forever
    receive(task, port: port)
    task.sendPing { [weak self] err in
      DispatchQueue.main.async {
        guard let self, self.socket === task else { return }
        if err != nil { self.retry(); return }
        self.connected(port)
      }
    }
  }

  private func connected(_ port: Int) {
    guard connectedPort != port else { return }
    connectedPort = port
    onStatus?("Ready")
  }

  private func retry() {
    socket?.cancel()
    socket = nil
    connectedPort = nil
    portIndex += 1
    onStatus?("Not connected: Stage starts with Oni")
    DispatchQueue.main.asyncAfter(deadline: .now() + (portIndex % ports.count == 0 ? 2 : 0.2)) { [weak self] in self?.connect() }
  }

  private func receive(_ task: URLSessionWebSocketTask, port: Int) {
    task.receive { [weak self] result in
      DispatchQueue.main.async {
        guard let self, self.socket === task else { return }
        switch result {
        case .failure: self.retry()
        case .success(let msg):
          self.connected(port)
          if case .string(let s) = msg, let d = try? JSONSerialization.jsonObject(with: Data(s.utf8)) as? [String: Any] { self.onMessage?(d) }
          self.receive(task, port: port)
        }
      }
    }
  }

  func send(_ d: [String: Any]) {
    guard let socket, connectedPort != nil, let data = try? JSONSerialization.data(withJSONObject: d), let s = String(data: data, encoding: .utf8) else { return }
    socket.send(.string(s)) { _ in }
  }

  func send(sound: Data) {
    guard let socket, connectedPort != nil else { return }
    socket.send(.data(sound)) { _ in }
  }
}

// MARK: - the app

final class App: NSObject, NSApplicationDelegate, NSMenuItemValidation {
  let canvas = Canvas()
  let dock = Dock()
  let pulses = Pulses()
  let buddy = Buddy()
  let listener = Listener()
  let voice = Voice()
  let box = TypeBox()
  var link: Link!
  var status: NSStatusItem!
  var statusLine = NSMenuItem(title: "Starting", action: nil, keyEquivalent: "")

  var keysDown = false
  var downAt: CFTimeInterval = 0
  var listening = false
  var previousApp: NSRunningApplication?
  var idleAfter: CFTimeInterval?
  var answerSeq = 0 // the answer on screen now; its audio arrives separately
  var answerSay = ""
  var audioSeq = -1 // the answer whose audio parts are playing (not set when the Mac voice took over)
  let keys = HotKeys()
  let hands = HandsFree()
  private var holdKind: HandsFree.Kind? // the hold that is going on was begun by the voice, not by the keys
  private var unsure = false // ...and whether Oni was called is not known yet: nothing is shown
  private var locked = false
  private var lostAt: CFTimeInterval? // when Stage went away
  var lessonOn = false // a lesson step is on screen: Option + arrows move through it
  var escAgainUntil: CFTimeInterval = 0 // just after Esc silenced the voice: Esc again clears the drawings

  func applicationDidFinishLaunching(_ n: Notification) {
    var ports = Array(3000...3009)
    if let i = CommandLine.arguments.firstIndex(of: "--port"), i + 1 < CommandLine.arguments.count, let p = Int(CommandLine.arguments[i + 1]) {
      ports.removeAll { $0 == p }
      ports.insert(p, at: 0)
    }
    link = Link(ports: ports)
    link.onStatus = { [weak self] s in self?.statusLine.title = s }
    link.onMessage = { [weak self] m in self?.handle(m) }
    link.connect()
    listener.level = { [weak self] l in self?.buddy.hear(l) }
    dock.stop = { [weak self] in self?.link.send(["type": "stop"]) }
    listener.sound = { [weak self] d in self?.link.send(sound: d) }
    if let i = CommandLine.arguments.firstIndex(of: "--room"), i + 1 < CommandLine.arguments.count {
      listener.room = try? AVAudioFile(forReading: URL(fileURLWithPath: CommandLine.arguments[i + 1]))
    }
    listener.always = { [weak self] b in guard let self, !self.keysDown, !self.box.isOpen else { return }; self.hands.hear(b) }
    hands.speaking = { [weak self] in self?.voice.talking ?? false }
    hands.start = { [weak self] kind, before in self?.beginByVoice(kind, before) }
    hands.stop = { [weak self] in guard let self, self.holdKind != nil else { return }; self.stopListening() }
    hands.changed = { [weak self] awake in
      guard let self else { return }
      self.status.button?.image = NSImage(systemSymbolName: awake ? "ear.fill" : "scribble.variable", accessibilityDescription: awake ? "Stage is listening" : "Stage")
      NSSound(named: awake ? "Tink" : "Pop")?.play()
      if awake { self.hands.lastUse = CACurrentMediaTime(); self.silence() }
      else if !self.voice.talking { self.buddy.home(); self.buddy.set("idle") }
    }
    if #available(macOS 26, *) { Task { await NameSpotter.prepare() } }
    NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: nil, queue: .main) { [weak self] _ in self?.listener.deviceChanged() }
    for (name, isLocked) in [("com.apple.screenIsLocked", true), ("com.apple.screenIsUnlocked", false)] {
      DistributedNotificationCenter.default().addObserver(forName: .init(name), object: nil, queue: .main) { [weak self] _ in self?.locked = isLocked }
    }
    if let i = CommandLine.arguments.firstIndex(of: "--hear"), i + 1 < CommandLine.arguments.count {
      listener.recording = try? AVAudioFile(forReading: URL(fileURLWithPath: CommandLine.arguments[i + 1]))
      listener.recordingEnded = { [weak self] in self?.stopListening() }
      DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in self?.begin(); self?.startListening() }
    }

    box.submit = { [weak self] t in self?.ask(t) }
    box.closed = { [weak self] in self?.previousApp?.activate(); if self?.buddy.state == "idle" { self?.buddy.set("idle") } }
    voice.done = { [weak self] in
      guard let self else { return }
      self.buddy.home()
      self.idleAfter = CACurrentMediaTime() + 6 // keep the answer readable a little longer
    }

    status = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    status.button?.image = NSImage(systemSymbolName: "scribble.variable", accessibilityDescription: "Stage")
    let menu = NSMenu()
    menu.addItem(statusLine)
    menu.addItem(.separator())
    func item(_ title: String, _ action: Selector?, on: Bool? = nil) -> NSMenuItem {
      let i = NSMenuItem(title: title, action: action, keyEquivalent: "")
      i.target = action == #selector(NSApplication.terminate(_:)) ? nil : self
      if let on { i.state = on ? .on : .off }
      menu.addItem(i)
      return i
    }
    let saved = UserDefaults.standard
    wakeWanted = saved.object(forKey: "wake") as? Bool ?? true
    dock.showPreviews = saved.object(forKey: "previews") as? Bool ?? true
    buddy.dotWhenIdle = saved.bool(forKey: "dot")
    _ = item("Ask or give a job (tap ⌃⌥)", #selector(menuAsk))
    stopItem = item("Stop the work", #selector(menuStop))
    _ = item("Clear the drawings", #selector(menuClear))
    menu.addItem(.separator())
    _ = item("Listen for “Oni” (until you say “sleep”)", #selector(menuWake(_:)), on: wakeWanted)
    previewsItem = item("Show the window that is worked in", #selector(menuPreviews(_:)), on: dock.showPreviews)
    _ = item("Show a dot beside the pointer", #selector(menuDot(_:)), on: buddy.dotWhenIdle)
    dock.picturesChanged = { [weak self] on in self?.keepPreviews(on) }
    menu.addItem(.separator())
    _ = item("Hold ⌃⌥ to talk, tap ⌃⌥ to type", nil)
    _ = item("In a lesson: ⌥→ next, ⌥← back, Esc to quiet it", nil)
    menu.addItem(.separator())
    _ = item("Quit Stage Overlay", #selector(NSApplication.terminate(_:)))
    menu.autoenablesItems = true
    status.menu = menu

    Listener.askPermission()
    // Screen Recording (the agents' window previews) is asked for HERE, at launch: asked during a run, macOS opened
    // System Settings on top of the demo
    if dock.showPreviews { dock.askForPreviews() }
    dock.composite { [weak self] in self?.pulses.windowIDs ?? [] }
    buddy.set("idle")

    let t = Timer(timeInterval: 1.0 / 60, repeats: true) { [weak self] _ in self?.tick() }
    RunLoop.main.add(t, forMode: .common)
  }

  private var wakeWanted = false
  private var stopItem: NSMenuItem?, previewsItem: NSMenuItem?
  @objc func menuWake(_ i: NSMenuItem) {
    wakeWanted.toggle()
    i.state = wakeWanted ? .on : .off
    UserDefaults.standard.set(wakeWanted, forKey: "wake")
  }
  /** a few times a second: is hands-free to listen now, and has it been left alone for long enough to go to sleep? */
  private func watchHands(_ now: CFTimeInterval) {
    // Stage has ended without a word: this ends too (it is started again with the next Stage)
    if link.connectedPort != nil { lostAt = nil } else if lostAt == nil { lostAt = now }
    if CommandLine.arguments.contains("--port"), let t = lostAt, now - t > 12 { NSApp.terminate(nil) }
    let want = wakeWanted && !locked && link.connectedPort != nil && listener.ready && listener.recording == nil
    if hands.on != want {
      if !want && holdKind != nil { dropHold() }
      hands.on = want
    }
    if listener.keepOpen != want || (want && !listener.running) { listener.keepOpen = false; listener.keepOpen = want }
    if hands.awake && holdKind == nil && !voice.talking && now - hands.lastUse > HandsFree.IDLE_SECONDS { hands.awake = false }
  }
  private var ticks = 0

  /** the voice begins a hold, as the keys do */
  func beginByVoice(_ kind: HandsFree.Kind, _ before: [AVAudioPCMBuffer]) {
    guard !listening, !keysDown else { hands.ignore(); return }
    holdKind = kind
    unsure = kind == .call
    begin(with: before)
    startListening()
    if !listening { holdKind = nil; hands.ignore() }
  }
  /** a hold begun by the voice comes to nothing */
  private func dropHold() {
    listening = false
    holdKind = nil
    unsure = false
    listener.cancel()
    link.send(["type": "tap"])
  }

  @objc func menuAsk() { begin(); openBox() }
  @objc func menuStop() { link.send(["type": "stop"]) }
  @objc func menuPreviews(_ item: NSMenuItem) { dock.showPreviews.toggle(); keepPreviews(dock.showPreviews) }
  private func keepPreviews(_ on: Bool) {
    previewsItem?.state = on ? .on : .off
    UserDefaults.standard.set(on, forKey: "previews")
    if on { dock.askForPreviews() }
  }
  @objc func menuDot(_ i: NSMenuItem) {
    buddy.dotWhenIdle.toggle()
    i.state = buddy.dotWhenIdle ? .on : .off
    UserDefaults.standard.set(buddy.dotWhenIdle, forKey: "dot")
    if buddy.state == "idle" { buddy.set("idle") }
  }
  func validateMenuItem(_ i: NSMenuItem) -> Bool { i !== stopItem || dock.working }
  @objc func menuClear() { link.send(["type": "dismiss"]); lessonOn = false; silence(); canvas.clear(); buddy.home(); buddy.set("idle") }

  // the hotkey: read the modifier keys 60 times a second (needs no permission)
  func tick() {
    buddy.tick()
    // keys that only exist while they mean something
    let now = CACurrentMediaTime()
    ticks += 1
    if ticks % 15 == 0 { watchHands(now) }
    keys.set(1, key: kVK_Escape, on: voice.talking || now < escAgainUntil) { [weak self] in self?.escape() }
    keys.set(2, key: kVK_RightArrow, mods: optionKey, on: lessonOn) { [weak self] in self?.lessonKey("next") }
    keys.set(3, key: kVK_LeftArrow, mods: optionKey, on: lessonOn) { [weak self] in self?.lessonKey("back") }
    if let t = idleAfter, CACurrentMediaTime() > t { idleAfter = nil; buddy.set("idle") }
    let mods = NSEvent.modifierFlags.intersection([.control, .option, .command, .shift])
    let down = mods == [.control, .option]
    if down && !keysDown {
      if holdKind != nil { dropHold(); hands.reset() } // the keys take over
      keysDown = true
      downAt = CACurrentMediaTime()
      begin()
    } else if down && keysDown && !listening && CACurrentMediaTime() - downAt > 0.35 {
      startListening()
    } else if !down && keysDown {
      keysDown = false
      let wasListening = listening
      if listening { stopListening() } else { listener.cancel(); link.send(["type": "tap"]) }
      // a tap: released quickly, with no other modifier added (the two keys rarely come up in the same instant)
      if !wasListening && CACurrentMediaTime() - downAt <= 0.35 && mods.isSubset(of: [.control, .option]) { box.isOpen ? box.close() : openBox() }
    }
  }

  /** a new question starts: stop talking, wipe the old drawings, and have the server capture the screen NOW */
  func begin(with before: [AVAudioPCMBuffer] = []) {
    // nothing is cleared yet: that happens when the question is actually asked (holding the keys and letting go
    // without a word leaves the lesson on screen)
    previousApp = NSWorkspace.shared.frontmostApplication
    if previousApp?.bundleIdentifier == Bundle.main.bundleIdentifier { previousApp = nil }
    heard = ""
    if !unsure { silence() } // the mic shouldn't hear the old answer
    let message = ["type": "begin", "hands": holdKind?.rawValue ?? ""]
    guard RECORDING else { link.send(message); listener.open(with: before); return }
    // recording mode: our windows are visible to captures, so step aside while the server takes its screenshot
    hideForCapture()
    DispatchQueue.main.asyncAfter(deadline: .now() + 0.08) { [weak self] in self?.link.send(message); self?.listener.open(with: before) }
  }

  private var hiddenAlphas: [(NSWindow, CGFloat)] = []
  func hideForCapture() {
    guard hiddenAlphas.isEmpty else { return }
    hiddenAlphas = NSApp.windows.filter { $0.isVisible }.map { ($0, $0.alphaValue) }
    for (w, _) in hiddenAlphas { w.alphaValue = 0 }
    DispatchQueue.main.asyncAfter(deadline: .now() + 2.5) { [weak self] in self?.showAfterCapture() } // never stay hidden
  }
  func showAfterCapture() {
    for (w, a) in hiddenAlphas { w.alphaValue = a }
    hiddenAlphas = []
  }

  func startListening() {
    listening = true
    if !unsure { buddy.home(); idleAfter = nil }
    if listener.start(partial: { [weak self] t in
      guard let self else { return }
      if self.heard.isEmpty && !self.unsure { self.buddy.set("listening", t) }
      if !t.isEmpty { self.link.send(["type": "partial", "text": t]) } // only used when Stage has no better words
    }) {
      if !unsure { buddy.set("listening") }
    } else {
      listening = false
      buddy.set("error", "I can't hear you yet. Allow Microphone and Speech Recognition for Stage Overlay in System Settings, Privacy & Security. You can tap ⌃⌥ to type instead.")
      idleAfter = CACurrentMediaTime() + 6
      keysDown = false
    }
  }

  func stopListening() {
    listening = false
    holdKind = nil
    if !unsure { buddy.set("thinking", heard) }
    if !heard.isEmpty { // Stage has the words, and finishes them by itself
      listener.cancel()
      ask(heard, spoken: true)
      return
    }
    listener.stop { [weak self] text in
      guard let self else { return }
      self.ask(text, spoken: true) // (also with no words: Stage may still get them, or says that there were none)
    }
  }

  /** stop talking now, and drop any audio still on its way for this answer */
  func silence() {
    answerSay = ""
    audioSeq = -1
    voice.stop()
  }

  /** Esc: first press silences the voice (drawings stay); a second press within 2 s clears them too */
  func escape() {
    if voice.talking {
      link.send(["type": "key", "what": "esc: stopped talking"])
      silence()
      escAgainUntil = CACurrentMediaTime() + 2
      buddy.home()
      idleAfter = CACurrentMediaTime() + 4
    } else {
      escAgainUntil = 0
      link.send(["type": "key", "what": "esc again: cleared"])
      link.send(["type": "dismiss"])
    }
  }

  /** Option + → / ←: the next or previous lesson step, without saying anything */
  func lessonKey(_ go: String) {
    link.send(["type": "key", "what": "⌥\(go == "next" ? "→" : "←"): \(go)"])
    link.send(["type": "step", "go": go])
  }

  func openBox() {
    silence()
    buddy.home()
    idleAfter = nil
    buddy.set("idle")
    box.open(near: topLeft(NSEvent.mouseLocation))
  }

  private var heard = "" // this hold's words so far, from Stage
  func ask(_ text: String, spoken: Bool = false) {
    guard link.connectedPort != nil else {
      buddy.set("error", "Stage isn't running. It starts with Oni.")
      idleAfter = CACurrentMediaTime() + 5
      return
    }
    if !text.isEmpty && !unsure { canvas.clear() } // a new question: the old drawings go
    if !unsure { buddy.set("thinking", text) }
    let m = topLeft(NSEvent.mouseLocation)
    link.send(["type": "ask", "text": text, "spoken": spoken, "cursor": ["x": m.x, "y": m.y]])
  }

  func handle(_ m: [String: Any]) {
    switch m["type"] as? String {
    case "captured":
      showAfterCapture()
    case "words":
      let t = m["text"] as? String ?? ""
      if t.isEmpty { heard = "" } // the line broke: this Mac's own words again
      else if listening || keysDown {
        heard = t
        if m["unsure"] as? Bool != true { if unsure { unsure = false; silence(); buddy.home(); idleAfter = nil }; buddy.set("listening", t) }
      }
    case "unheard":
      if hands.awake { buddy.home(); buddy.set("answer", "Still listening. Say “sleep” when you're done."); idleAfter = CACurrentMediaTime() + 4 } else { buddy.set("idle") }
    case "awake":
      unsure = false
      hands.awake = true
      hands.lastUse = CACurrentMediaTime()
    case "sleep":
      unsure = false
      hands.awake = false
    case "notcalled": // it only sounded like the name
      if holdKind != nil { dropHold(); hands.ignore() }
      unsure = false
    case "quit": // Stage ends, and this with it
      NSApp.terminate(nil)
    case "status":
      buddy.set("thinking", (m["text"] as? String ?? "thinking").replacingOccurrences(of: "…", with: ""))
    case "answer":
      let say = m["say"] as? String ?? ""
      let shapes = (m["shapes"] as? [[String: Any]] ?? []).compactMap(Shape.init)
      var step: (at: Int, of: Int)?
      lessonOn = false
      if let st = m["step"] as? [String: Any], let i = st["index"] as? Int, let n = st["total"] as? Int {
        step = (i + 1, n)
        lessonOn = true
      }
      buddy.set("answer", say, step: step)
      canvas.show(shapes, fadeMs: (m["fadeMs"] as? NSNumber)?.doubleValue ?? 9000)
      if let first = shapes.first { buddy.fly(to: first.anchor) }
      answerSeq = (m["seq"] as? NSNumber)?.intValue ?? answerSeq + 1
      answerSay = say
      voice.stop()
      if m["audio"] as? String == "follows" {
        // the server is fetching a natural voice; if it doesn't arrive in time, the Mac voice says it
        let seq = answerSeq
        DispatchQueue.main.asyncAfter(deadline: .now() + 6) { [weak self] in
          guard let self, self.answerSeq == seq, !self.answerSay.isEmpty else { return }
          self.answerSay = ""
          self.voice.speak(say)
        }
      } else {
        answerSay = ""
        voice.speak(say)
      }
    case "audio", "speak":
      // the parts of the spoken answer, in order; the first one cancels the Mac-voice fallback
      guard (m["seq"] as? NSNumber)?.intValue == answerSeq else { return }
      let seq = answerSeq
      if (m["part"] as? NSNumber)?.intValue == 0 {
        if answerSay.isEmpty { return } // too late: the Mac voice is already saying it
        answerSay = ""
        audioSeq = seq
      } else if audioSeq != seq { return }
      if let b64 = m["mp3"] as? String, let data = Data(base64Encoded: b64) { voice.add(mp3: data) }
      else if let t = m["say"] as? String { voice.add(text: t) }
    case "agents":
      hands.lastUse = CACurrentMediaTime() // work is going on: the next order may take a while to come
      dock.update(m)
    case "tap":
      let n = { (k: String) -> CGFloat in CGFloat((m[k] as? NSNumber)?.doubleValue ?? 0) }
      pulses.flash(CGRect(x: n("x"), y: n("y"), width: n("w"), height: n("h")), colour(hex: m["colour"] as? String ?? "#2bb39a"), agent: m["agent"] as? String ?? "", window: (m["windowId"] as? NSNumber)?.uint32Value ?? 0)
    case "clear":
      lessonOn = false; silence(); canvas.clear(); buddy.home(); buddy.set("idle")
    case "error":
      buddy.home()
      buddy.set("error", m["text"] as? String ?? "something went wrong")
      idleAfter = CACurrentMediaTime() + 6
    default: break
    }
  }
}

@main enum Main {
  static let delegate = App()
  static func main() {
    let app = NSApplication.shared
    if let i = CommandLine.arguments.firstIndex(of: "--pictures"), i + 1 < CommandLine.arguments.count { return Pictures.take(CommandLine.arguments[i + 1]) }
    app.delegate = delegate
    app.setActivationPolicy(.accessory)
    app.run()
  }
}
