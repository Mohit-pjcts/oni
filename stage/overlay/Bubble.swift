// Oni beside the pointer: what it hears, that it is thinking, what it answers. It stands still while there is something to read, and
// comes after the pointer only when that has gone far away.
import AppKit
import SwiftUI

struct Bubble: View {
  var state = "idle" // idle | listening | thinking | answer | error
  var text = ""
  var step: (at: Int, of: Int)?
  var level: CGFloat = 0 // how loud it is, 0 to 1
  var clock: CFTimeInterval = 0
  @Environment(\.colorScheme) private var scheme
  static let DOT = CGPoint(x: 26, y: 27) // the middle of the dot, from the top left

  var body: some View {
    if state == "idle" {
      Circle().fill(Color(scheme, \.mark)).overlay(Circle().strokeBorder(Color(scheme, \.panel), lineWidth: 2)).frame(width: 16, height: 16).padding(4)
    } else {
      HStack(alignment: .top, spacing: 12) {
        sign.frame(width: 24, height: 24)
        VStack(alignment: .leading, spacing: 6) {
          if let title { Text(title).type(16, 600).foregroundStyle(Color(scheme, state == "error" ? \.alarm : \.ink2)) }
          if !text.isEmpty { Text(text).type(19, 450).foregroundStyle(Color(scheme, state == "thinking" ? \.ink2 : \.ink)).lineLimit(14) }
          if step != nil { keys.padding(.top, 4) }
        }
        .fixedSize(horizontal: false, vertical: true)
      }
      .padding(.leading, 14).padding(.trailing, 20).padding(.vertical, 15)
      .frame(maxWidth: 440, alignment: .leading)
      .background(RoundedRectangle(cornerRadius: 16).fill(Color(scheme, \.panel)))
      .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(Color(scheme, state == "error" ? \.alarm : \.rule2), lineWidth: 1))
    }
  }

  private var title: String? {
    switch state {
    case "listening": return text.isEmpty ? "Listening" : nil
    case "thinking": return "Thinking"
    case "error": return "That didn't work"
    default: return step.map { "Step \($0.at) of \($0.of)" }
    }
  }

  @ViewBuilder private var sign: some View {
    switch state {
    case "listening": // moves with the voice, so it can be seen that the microphone hears
      HStack(spacing: 3) {
        ForEach(0..<4, id: \.self) { i in
          Capsule().fill(Color(scheme, \.mark)).frame(width: 4, height: 6 + 18 * level * [0.65, 1, 0.8, 0.5][i])
        }
      }
    case "thinking":
      HStack(spacing: 4) {
        ForEach(0..<3, id: \.self) { i in
          Circle().fill(Color(scheme, \.mark)).frame(width: 6, height: 6).opacity(Look.still || Int(clock * 3) % 3 == i ? 1 : 0.35)
        }
      }
    default: Circle().fill(Color(scheme, state == "error" ? \.alarm : \.mark)).frame(width: 14, height: 14)
    }
  }

  private var keys: some View {
    HStack(spacing: 14) {
      ForEach([("⌥ →", "next"), ("⌥ ←", "back"), ("esc", "quiet")], id: \.0) { key, what in
        HStack(spacing: 6) {
          Text(key).type(15, 600).foregroundStyle(Color(scheme, \.ink)).padding(.horizontal, 7).padding(.vertical, 2)
            .background(RoundedRectangle(cornerRadius: 6).fill(Color(scheme, \.sunk)))
          Text(what).type(15).foregroundStyle(Color(scheme, \.ink2))
        }
      }
    }
  }
}

final class Buddy {
  private let window = floating(.screenSaver)
  private let host = Host(rootView: Bubble())
  private var bubble = Bubble()
  private var target: CGPoint? // it stands at the thing it explains (global top-left point)
  private var stands = CGPoint.zero // where the pointer was when the bubble came to stand here
  private var drawn: CFTimeInterval = 0, glides: CFTimeInterval = 0 // on its way until then
  var dotWhenIdle = false
  var state: String { bubble.state }

  init() {
    window.ignoresMouseEvents = true
    window.contentView = host
  }

  func set(_ state: String, _ text: String = "", step: (at: Int, of: Int)? = nil) {
    let fresh = bubble.state == "idle"
    bubble.state = state
    bubble.text = text
    bubble.step = step
    if fresh { stands = topLeft(NSEvent.mouseLocation) }
    draw()
    if state == "idle" && !dotWhenIdle { window.orderOut(nil) } else { window.orderFrontRegardless() }
  }

  func hear(_ level: CGFloat) { bubble.level = max(level, bubble.level * 0.7) }

  private func draw() {
    bubble.clock = CACurrentMediaTime()
    drawn = bubble.clock
    host.rootView = bubble
    window.hasShadow = state != "idle"
    if drawn > glides { move() }
  }

  /** beside the point, and always whole on the screen that the point is on */
  private func place(_ p: CGPoint) -> CGRect {
    let size = host.fittingSize, at = cocoa(p)
    let screen = NSScreen.screens.first { $0.frame.contains(at) } ?? NSScreen.screens[0]
    let room = screen.visibleFrame.insetBy(dx: 8, dy: 8)
    var x = at.x, y = at.y + Bubble.DOT.y - size.height
    if state == "idle" { return CGRect(x: at.x - size.width / 2, y: at.y - size.height / 2, width: size.width, height: size.height) }
    if x + size.width > room.maxX { x = at.x - size.width - 2 * OFFSET.x } // no room on the right: on the left of it
    x = min(max(x, room.minX), room.maxX - size.width)
    y = min(max(y, room.minY), room.maxY - size.height)
    return CGRect(x: x, y: y, width: size.width, height: size.height)
  }

  private func move(gliding seconds: Double = 0) {
    let p = target ?? { let m = state == "idle" ? topLeft(NSEvent.mouseLocation) : stands; return CGPoint(x: m.x + OFFSET.x, y: m.y + OFFSET.y) }()
    let to = place(p)
    if seconds > 0 && !Look.still {
      glides = CACurrentMediaTime() + seconds
      NSAnimationContext.runAnimationGroup { c in
        c.duration = seconds
        c.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
        window.animator().setFrame(to, display: true)
      }
    } else if to != window.frame {
      let resized = to.size != window.frame.size
      window.setFrame(to, display: true)
      if resized { window.invalidateShadow() }
    }
  }

  func fly(to p: CGPoint) { target = p; move(gliding: 0.55) }
  func home() { if target != nil { target = nil; stands = topLeft(NSEvent.mouseLocation); move(gliding: 0.3) } }

  /** called 60 times a second */
  func tick() {
    if state == "idle" { if dotWhenIdle { move() }; return }
    let m = topLeft(NSEvent.mouseLocation)
    if target == nil && hypot(m.x - stands.x, m.y - stands.y) > 320 { stands = m; move(gliding: 0.3) }
    if (state == "listening" || state == "thinking") && CACurrentMediaTime() - drawn > (state == "listening" ? 0.05 : 0.33) {
      draw()
      bubble.level *= 0.85
    }
  }
}
