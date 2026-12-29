// The look of everything Stage puts on the screen: Oni's own colours, type and sizes (dashboard/src/styles/tokens.css), light or
// dark with the Mac. Magenta is Oni at work; an agent's own colour appears only where several work at once.
import AppKit
import SwiftUI

func colour(hex: String) -> NSColor {
  var v: UInt64 = 0
  Scanner(string: hex.trimmingCharacters(in: CharacterSet(charactersIn: "#"))).scanHexInt64(&v)
  return NSColor(srgbRed: CGFloat((v >> 16) & 255) / 255, green: CGFloat((v >> 8) & 255) / 255, blue: CGFloat(v & 255) / 255, alpha: 1)
}

struct Look {
  let panel, sunk, ink, ink2, rule, rule2, mark, onMark, alarm, moss: NSColor

  static let light = Look(panel: colour(hex: "#fffaf1"), sunk: colour(hex: "#ece6da"), ink: colour(hex: "#24231f"), ink2: colour(hex: "#514c44"),
                          rule: colour(hex: "#dcd5c7"), rule2: colour(hex: "#81786b"), mark: colour(hex: "#970054"), onMark: .white,
                          alarm: colour(hex: "#a2261e"), moss: colour(hex: "#2a6a4b"))
  static let dark = Look(panel: colour(hex: "#1b1c1e"), sunk: colour(hex: "#2e3033"), ink: colour(hex: "#f3f2ed"), ink2: colour(hex: "#bfc1c4"),
                         rule: colour(hex: "#35383b"), rule2: colour(hex: "#85888d"), mark: colour(hex: "#ff80bc"), onMark: colour(hex: "#141516"),
                         alarm: colour(hex: "#ff978b"), moss: colour(hex: "#8fd0ae"))

  static func of(_ scheme: ColorScheme) -> Look { scheme == .dark ? dark : light }
  static var forced: Look? // the pictures of both (Pictures.swift)
  static var now: Look { forced ?? (NSApp.effectiveAppearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? dark : light) }
  static var still: Bool { NSWorkspace.shared.accessibilityDisplayShouldReduceMotion }

  /** Commissioner, one file with every weight; the Mac's own type when the file is not in the app */
  private static let face: CTFontDescriptor? = Bundle.main.url(forResource: "commissioner", withExtension: "woff2")
    .flatMap { (CTFontManagerCreateFontDescriptorsFromURL($0 as CFURL) as? [CTFontDescriptor])?.first }
  static func font(_ size: CGFloat, _ weight: CGFloat = 400) -> NSFont {
    guard let face else { return .systemFont(ofSize: size, weight: weight >= 600 ? .semibold : .regular) }
    let varied = CTFontDescriptorCreateCopyWithAttributes(face, [kCTFontVariationAttribute: [0x7767_6874: weight]] as CFDictionary) // 'wght'
    return CTFontCreateWithFontDescriptor(varied, size, nil) as NSFont
  }
}

extension Color { init(_ look: ColorScheme, _ part: KeyPath<Look, NSColor>) { self.init(nsColor: Look.of(look)[keyPath: part]) } }

extension View {
  func type(_ size: CGFloat, _ weight: CGFloat = 400) -> some View { font(Font(Look.font(size, weight) as CTFont)) }
}

/** 44 high, a visible edge, and it answers to the pointer and to the press */
struct PlainButton: ButtonStyle {
  @Environment(\.colorScheme) private var scheme
  @State private var over = false
  func makeBody(configuration c: Configuration) -> some View {
    c.label.type(17, 600)
      .foregroundStyle(Color(scheme, \.ink))
      .padding(.horizontal, 20).frame(height: 44)
      .background(Capsule().fill(Color(scheme, over || c.isPressed ? \.sunk : \.panel)))
      .overlay(Capsule().strokeBorder(Color(scheme, \.rule2), lineWidth: 1.5))
      .opacity(c.isPressed ? 0.7 : 1)
      .contentShape(Capsule())
      .onHover { over = $0 }
  }
}

/** a SwiftUI view in a window that never takes the front: the first click already counts */
final class Host<V: View>: NSHostingView<V> {
  override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

/** a see-through panel over every desktop that is never the front window and never in a screenshot */
func floating(_ level: NSWindow.Level) -> NSPanel {
  let w = NSPanel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
  w.isOpaque = false
  w.backgroundColor = .clear
  w.hidesOnDeactivate = false
  w.isReleasedWhenClosed = false
  w.level = level
  w.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
  w.sharingType = SHARING
  return w
}
