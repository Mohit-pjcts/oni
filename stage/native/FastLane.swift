// Stage fast lane (used by the Backstage agents): clicks and text inserts straight through the macOS accessibility API.
//
// Why: Cua Driver runs every action through one input lane in its daemon (measured: ~0.6 s per click, and two apps
// at the same time take as long as one after the other). The same AXPress sent directly takes 2-4 ms, and two apps
// can be worked at the same time. It also reads browser windows: Cua asks for every detail of every element on its own,
// and for the whole menu bar (2-3 s for a page in Safari, and a long page is cut off); here all details of an element
// come in one call (0.2 s). Cua stays in charge of everything else (other apps' windows, keys, pixel clicks,
// launching, the foreground fallback), and of these whenever the fast lane can't do them.
//
// Protocol: one JSON request per line on stdin, one JSON reply per line on stdout (requests run concurrently).
//   {"id":1,"op":"press","pid":123,"x":10,"y":20,"w":40,"h":30,"role":"AXButton","label":"7",
//    "windowId":4567,"winTitle":"Calculator","wx":0,"wy":0,"ww":300,"wh":400,"deadline":1759500000123}
//   {"id":2,"op":"type", ...same..., "text":"hello"}
//   {"id":3,"op":"read","pid":123,"windowId":4567,"budget":2500}
//   -> {"id":3,"ok":true,"snap":9,"truncated":false,"elements":[{"r":role,"t":title,"n":description,"v":value,"h":prompt,
//      "f":[x,y,w,h],"a":actions,"p":parent,"d":depth}, ...]}: what Cua would list, in its order. They are kept for a
//      while, so that "snap" + "ref" (the position in the list) in a later press, focus or confirm mean exactly that
//      element. "x":true marks one that is only there to be read (switched off, or it can do nothing).
//   {"id":4,"op":"focus"|"confirm"|"keys"|"key"|"choose"|"set","pid":123,"windowId":4567,"snap":9,"ref":31,"role":..,"label":..}
//   -> {"id":1,"ok":true,"ms":3.1,"how":"hit-test"}  or  {"id":1,"ok":false,"error":"..."}
//      or {"id":1,"ok":false,"uncertain":true,"error":"..."}: the action MAY have happened (never redo it blindly)
// On start it prints {"ready":true,"trusted":true|false}. Not trusted = no Accessibility permission: use Cua.
//
// Safety:
// * an element is only acted on if it is in the agent's window (CGWindowID, else that window's frame AND title), and
//   its role, frame (within 3 points) and label (exact, normalized title / description / placeholder) match what the
//   agent saw. Empty and class-name-like labels ("ICMNoteListCell") are refused: Cua acts by element token instead.
// * deadline (epoch ms): checked right before acting; a request that is too late is skipped, never done late (the
//   caller has stopped waiting for it by then).
// * text is only inserted into native fields (never inside a web page, where the page wouldn't notice the change),
//   at the END of the text with nothing selected (never over a selection), and only reported as done if the field's
//   value really changed.
import AppKit
import ApplicationServices

/// private but long-stable (used by many window managers): the CGWindowID of an AXWindow element
@_silgen_name("_AXUIElementGetWindow")
func _AXUIElementGetWindow(_ element: AXUIElement, _ id: UnsafeMutablePointer<CGWindowID>) -> AXError
@_silgen_name("_AXUIElementCreateWithRemoteToken")
func _AXUIElementCreateWithRemoteToken(_ data: CFData) -> Unmanaged<AXUIElement>?
@_silgen_name("_AXUIElementRemoteTokenCreate")
func _AXUIElementRemoteTokenCreate(_ element: AXUIElement) -> Unmanaged<CFData>?

let out = FileHandle.standardOutput
let writeLock = NSLock()
func reply(_ d: [String: Any]) {
  guard let data = try? JSONSerialization.data(withJSONObject: d) else { return }
  writeLock.lock()
  out.write(data)
  out.write("\n".data(using: .utf8)!)
  writeLock.unlock()
}

func attr(_ e: AXUIElement, _ a: String) -> AnyObject? {
  var v: AnyObject?
  return AXUIElementCopyAttributeValue(e, a as CFString, &v) == .success ? v : nil
}
func frame(_ e: AXUIElement) -> CGRect? {
  guard let p = attr(e, kAXPositionAttribute), let s = attr(e, kAXSizeAttribute) else { return nil }
  var pt = CGPoint.zero, sz = CGSize.zero
  guard AXValueGetValue(p as! AXValue, .cgPoint, &pt), AXValueGetValue(s as! AXValue, .cgSize, &sz) else { return nil }
  return CGRect(origin: pt, size: sz)
}
func near(_ a: CGRect, _ b: CGRect, _ tol: CGFloat = 3) -> Bool {
  abs(a.minX - b.minX) <= tol && abs(a.minY - b.minY) <= tol && abs(a.width - b.width) <= tol && abs(a.height - b.height) <= tol
}
let bidi = "[\\u200e\\u200f\\u202a-\\u202e\\u2066-\\u2069]"
func norm(_ s: String) -> String {
  s.replacingOccurrences(of: bidi, with: "", options: .regularExpression).lowercased()
    .replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression).trimmingCharacters(in: .whitespaces)
}
/// labels that can't tell elements apart: empty, or internal names shared by many elements (every Notes row is "ICMNoteListCell")
func unusableLabel(_ s: String) -> Bool {
  let t = s.trimmingCharacters(in: .whitespacesAndNewlines)
  if t.isEmpty { return true }
  if t.range(of: "^_NS:\\d+$", options: .regularExpression) != nil || t.hasPrefix("_SC_") { return true }
  return t.range(of: "^[A-Z]{2,}[A-Za-z]+(Cell|View|Row|Item)[A-Za-z]*$", options: .regularExpression) != nil
}
func nowMs() -> Double { Date().timeIntervalSince1970 * 1000 }

struct Target {
  let pid: pid_t, rect: CGRect, role: String, label: String
  /// the agent's window: its CGWindowID (0 = unknown) and, as the fallback check, its frame and title
  let windowId: CGWindowID, winFrame: CGRect?, winTitle: String?
  var center: CGPoint { CGPoint(x: rect.midX, y: rect.midY) }

  /// role, frame and an EXACT normalized label (title, description or placeholder; never value or identifier)
  func matches(_ e: AXUIElement) -> Bool {
    guard attr(e, kAXRoleAttribute) as? String == role, let f = frame(e), near(f, rect) else { return false }
    let want = norm(label)
    if want.isEmpty { return false }
    for a in [kAXTitleAttribute, kAXDescriptionAttribute, "AXPlaceholderValue"] {
      if let v = attr(e, a) as? String, norm(v) == want { return true }
    }
    return false
  }

  /// is this AXWindow the agent's window?
  func isTargetWindow(_ w: AXUIElement) -> Bool {
    var id: CGWindowID = 0
    if windowId != 0, _AXUIElementGetWindow(w, &id) == .success, id != 0 { return id == windowId }
    // no window id from accessibility: the window's frame AND title must both match what the agent read
    guard let wf = winFrame, let wt = winTitle, let f = frame(w), near(f, wf) else { return false }
    return norm(attr(w, kAXTitleAttribute) as? String ?? "") == norm(wt)
  }

  /// the element belongs to the agent's window (not to another window of the same app with the same layout)
  func inTargetWindow(_ e: AXUIElement) -> Bool {
    if let w = attr(e, kAXWindowAttribute) { return isTargetWindow(w as! AXUIElement) }
    // a page that another process draws into the window (System Settings) does not name its window: go up to it
    var up: AXUIElement = e
    for _ in 0..<60 {
      guard let parent = attr(up, kAXParentAttribute) else { return false }
      up = parent as! AXUIElement
      if attr(up, kAXRoleAttribute) as? String == kAXWindowRole { return isTargetWindow(up) }
    }
    return false
  }
}

/// Windows found on another Space, by CGWindowID. An app lists only the windows of the Space in view.
var foundElsewhere: [CGWindowID: AXUIElement] = [:]
/// guards foundElsewhere and snapshots: requests run at the same time
let storeLock = NSLock()
func stored<T>(_ body: () -> T) -> T { storeLock.lock(); defer { storeLock.unlock() }; return body() }

/// element `n` of an app, whether or not the app lists it anywhere
func element(_ pid: pid_t, _ n: UInt64) -> AXUIElement? {
  var token = Data(count: 20) // pid, 0, "coco", element number
  token.replaceSubrange(0..<4, with: withUnsafeBytes(of: pid) { Data($0) })
  token.replaceSubrange(8..<12, with: withUnsafeBytes(of: Int32(0x636f_636f)) { Data($0) })
  token.replaceSubrange(12..<20, with: withUnsafeBytes(of: n) { Data($0) })
  guard let e = _AXUIElementCreateWithRemoteToken(token as CFData)?.takeRetainedValue() else { return nil }
  AXUIElementSetMessagingTimeout(e, 0.2)
  return e
}
func number(_ e: AXUIElement) -> UInt64 {
  guard let d = _AXUIElementRemoteTokenCreate(e)?.takeRetainedValue() as Data?, d.count >= 20 else { return 0 }
  return d.subdata(in: 12..<20).withUnsafeBytes { $0.loadUnaligned(as: UInt64.self) }
}

/// The highest element number seen in each app: new windows come after it. Kept in a file for the next start of this helper, which
/// would otherwise begin at the main window, in a browser that has been open for days half a million numbers too early.
var highest: [pid_t: UInt64] = [:]
let highestFile = URL(fileURLWithPath: CommandLine.arguments[0] + ".last")
func started(_ pid: pid_t) -> Int { Int(NSRunningApplication(processIdentifier: pid)?.launchDate?.timeIntervalSince1970 ?? 0) }
func known(_ pid: pid_t) -> UInt64 {
  if let n = stored({ highest[pid] }) { return n }
  let kept = (try? JSONSerialization.jsonObject(with: Data(contentsOf: highestFile))) as? [String: NSNumber]
  let n = kept?["\(pid)-\(started(pid))"]?.uint64Value ?? 0
  stored { highest[pid] = max(n, highest[pid] ?? 0) }
  return n
}
func seen(_ pid: pid_t, _ n: UInt64) {
  guard n > known(pid) else { return }
  stored { highest[pid] = n }
  if let d = try? JSONSerialization.data(withJSONObject: ["\(pid)-\(started(pid))": NSNumber(value: n)]) { try? d.write(to: highestFile) }
}

/** The agent's window when it is on another Space (or behind a full-screen app). macOS leaves it out of the app's window list
 * and out of hit-testing, but answers for the element itself, so it is found by trying element numbers (about 65 in a
 * millisecond). An app counts its elements up as it makes them: its first windows are among the first ones, a window made just now
 * is close to the last (live: number 581,141 in a browser that had been open for days). */
func elsewhere(_ t: Target) -> AXUIElement? {
  guard t.windowId != 0 else { return nil } // only an exact id proves it is that window
  if let w = stored({ foundElsewhere[t.windowId] }), t.isTargetWindow(w) { return w }
  stored { foundElsewhere[t.windowId] = nil }
  func isIt(_ n: UInt64) -> AXUIElement? {
    guard let e = element(t.pid, n), attr(e, kAXRoleAttribute) as? String == kAXWindowRole, t.isTargetWindow(e) else { return nil }
    stored { foundElsewhere[t.windowId] = e }
    seen(t.pid, n)
    return e
  }
  let from = CFAbsoluteTimeGetCurrent()
  let hint = known(t.pid)
  // on from the last number known until nothing answers any more, looking at each on the way; then back from there
  if hint > 0 {
    var n = hint, last = hint, silent = 0
    while silent < 20_000, CFAbsoluteTimeGetCurrent() - from < 0.8 {
      n += 1
      guard let e = element(t.pid, n), let role = attr(e, kAXRoleAttribute) as? String else { silent += 1; continue }
      last = n; silent = 0
      if role == kAXWindowRole, let w = isIt(n) { return w }
    }
    seen(t.pid, last)
    n = hint
    while n > 0, CFAbsoluteTimeGetCurrent() - from < 1.4 { if let w = isIt(n) { return w }; n -= 1 }
  }
  let first = CFAbsoluteTimeGetCurrent()
  for n in UInt64(0)..<2000 where CFAbsoluteTimeGetCurrent() - first < 0.25 { if let w = isIt(n) { return w } }
  survey(t.pid, from: known(t.pid), for: t.windowId)
  return nil
}

/// All windows of an app up to the one that is wanted, once and beside the requests: nothing is known of where its numbers have got to.
/// The caller reads again soon. A long silence says nothing: in a browser open for three days 291,455 numbers in a row were dead (live)
var surveying: Set<pid_t> = []
func survey(_ pid: pid_t, from: UInt64, for wanted: CGWindowID = 0) {
  guard stored({ surveying.insert(pid).inserted }) else { return }
  DispatchQueue.global(qos: .userInitiated).async {
    let start = CFAbsoluteTimeGetCurrent()
    var n = from, there = false, silent = 0
    while !there, silent < (wanted == 0 ? 500_000 : .max), CFAbsoluteTimeGetCurrent() - start < 30 {
      n += 1
      guard let e = element(pid, n), let role = attr(e, kAXRoleAttribute) as? String else { silent += 1; continue }
      silent = 0
      var id: CGWindowID = 0
      if role == kAXWindowRole, _AXUIElementGetWindow(e, &id) == .success { stored { foundElsewhere[id] = e }; seen(pid, n); there = id == wanted }
    }
    _ = stored { surveying.remove(pid) }
  }
}

/** macOS tells of every window as an app makes it, also on another Space, and hands over the window itself: nothing to search for.
 * Trying numbers is left for windows that were there before this helper was. */
var watched: [pid_t: AXObserver] = [:]
func watch(_ pid: pid_t) {
  guard stored({ watched[pid] == nil }) else { return }
  var o: AXObserver?
  guard AXObserverCreate(pid, { _, w, _, _ in
    var id: CGWindowID = 0, pid: pid_t = 0
    AXUIElementSetMessagingTimeout(w, 0.2)
    guard _AXUIElementGetWindow(w, &id) == .success, id != 0 else { return }
    stored { foundElsewhere[id] = w }
    if AXUIElementGetPid(w, &pid) == .success { seen(pid, number(w)) }
  }, &o) == .success, let o else { return }
  let app = AXUIElementCreateApplication(pid)
  AXUIElementSetMessagingTimeout(app, 0.5)
  // an app that is only just starting refuses: it is asked again when it is first read
  guard AXObserverAddNotification(o, app, kAXWindowCreatedNotification as CFString, nil) == .success else { return }
  guard stored({ if watched[pid] != nil { return false }; watched[pid] = o; return true }) else { return }
  CFRunLoopAddSource(CFRunLoopGetMain(), AXObserverGetRunLoopSource(o), .defaultMode)
}

/// the agent's window
func window(_ t: Target, _ app: AXUIElement) -> AXUIElement? {
  ((attr(app, kAXWindowsAttribute) as? [AXUIElement]) ?? []).first(where: { t.isTargetWindow($0) }) ?? elsewhere(t)
}

// ---- reading a window ---------------------------------------------------------------------------------------------

/// What was read last, so that a later action can name an element instead of describing it.
var snapshots: [(id: Int, elements: [AXUIElement])] = []
var lastSnapshot = 0
let keepSnapshots = 12

/// the details of an element, all in one call
let details = [kAXRoleAttribute, kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute, kAXPositionAttribute, kAXSizeAttribute,
               kAXChildrenAttribute, kAXPlaceholderValueAttribute, kAXEnabledAttribute] as CFArray
/// boxes that only hold other elements. Cua leaves them out, and gives their children to the element above
let boxes: Set<String> = ["AXGroup", "AXSplitGroup", "AXScrollArea", "AXUnknown"]

let fields: Set<String> = ["AXTextField", "AXTextArea", "AXComboBox", "AXSearchField", "AXIncrementor"]

/// a value as text; nil for one that is missing (an AXValue holding an error), empty, or no text
func words(_ x: AnyObject) -> String? {
  if CFGetTypeID(x) == AXValueGetTypeID() { return nil }
  guard let s = (x as? String) ?? (x as? NSNumber)?.stringValue ?? (x as? NSAttributedString)?.string else { return nil }
  let t = s.trimmingCharacters(in: .whitespacesAndNewlines) // (this counts a no-break space too)
  return t.isEmpty ? nil : t
}

/// what an element is called: the same words, in the same order of preference, as in Cua's list
func called(_ a: [AnyObject]) -> String? { words(a[1]) ?? words(a[2]) ?? words(a[3]) }

func readDetails(_ e: AXUIElement) -> [AnyObject]? {
  var v: CFArray?
  guard AXUIElementCopyMultipleAttributeValues(e, details, AXCopyMultipleAttributeOptions(), &v) == .success,
        let a = v as? [AnyObject], a.count == CFArrayGetCount(details) else { return nil }
  return a
}

/// everything in a window but mere boxes, parents before their children
func read(_ win: AXUIElement, budget: Double) -> (rows: [[String: Any]], elements: [AXUIElement], truncated: Bool) {
  var rows: [[String: Any]] = [], elements: [AXUIElement] = [], truncated = false
  let end = CFAbsoluteTimeGetCurrent() + budget / 1000
  func walk(_ e: AXUIElement, _ parent: Int, _ depth: Int, _ level: Int) {
    if level > 120 || CFAbsoluteTimeGetCurrent() > end { truncated = true; return }
    guard let a = readDetails(e) else { return }
    let role = words(a[0]) ?? ""
    var me = parent, below = depth
    let off = (a[8] as? NSNumber).map { CFGetTypeID($0) == CFBooleanGetTypeID() && !$0.boolValue } ?? false
    if !boxes.contains(role) {
      var names: CFArray?
      AXUIElementCopyActionNames(e, &names)
      let actions = (names as? [String]) ?? []
      let usable = !off && !actions.isEmpty || role == kAXWindowRole
      let texts = [("t", words(a[1])), ("n", words(a[2])), ("v", words(a[3])), ("h", words(a[7]))].filter { $0.1 != nil }
      if usable || !texts.isEmpty {
        var row: [String: Any] = ["r": role, "d": depth, "a": actions]
        if parent >= 0 { row["p"] = parent }
        if !usable { row["x"] = true }
        for (key, text) in texts { row[key] = text }
        var pt = CGPoint.zero, sz = CGSize.zero
        if CFGetTypeID(a[4]) == AXValueGetTypeID(), CFGetTypeID(a[5]) == AXValueGetTypeID(),
           AXValueGetValue(a[4] as! AXValue, .cgPoint, &pt), AXValueGetValue(a[5] as! AXValue, .cgSize, &sz), sz.width > 0, sz.height > 0 {
          row["f"] = [pt.x, pt.y, sz.width, sz.height].map { ($0 as CGFloat).rounded() }
        }
        if usable { me = rows.count }
        below = depth + 1
        rows.append(row); elements.append(e)
      }
    }
    for c in (a[6] as? [AXUIElement]) ?? [] { walk(c, me, below, level + 1) }
  }
  walk(win, -1, 0, 0)
  return (rows, elements, truncated)
}

/// The element a request names by "snap" and "ref", if it is still what was read: the same role and name, in the same
/// window. Where it is does not matter, since the action goes to the element and not to a place on the screen. (A field
/// with no name of its own is called by its text, which changes as it is filled in.)
func held(_ r: [String: Any], _ t: Target) -> AXUIElement? {
  guard let snap = (r["snap"] as? NSNumber)?.intValue, let ref = (r["ref"] as? NSNumber)?.intValue,
        let all = stored({ snapshots.first(where: { $0.id == snap })?.elements }), all.indices.contains(ref) else { return nil }
  let e = all[ref]
  AXUIElementSetMessagingTimeout(e, 0.5)
  guard let a = readDetails(e), words(a[0]) == t.role, t.inTargetWindow(e),
        norm(called(a) ?? "") == norm(t.label) || (fields.contains(t.role) && words(a[1]) == nil && words(a[2]) == nil) else { return nil }
  return e
}

// ---- keys, to a page in a browser ----------------------------------------------------------------------------------

func isSafari(_ pid: pid_t) -> Bool { NSRunningApplication(processIdentifier: pid)?.bundleIdentifier?.hasPrefix("com.apple.Safari") ?? false }

/// Safari's pages take keys sent to it wherever its window is. The other browsers put a window that can't be seen to
/// sleep: keys wait there, and arrive whenever it is next shown. So those only while they are the app in front.
func keysArrive(_ t: Target) -> Bool {
  let app = AXUIElementCreateApplication(t.pid)
  var id: CGWindowID = 0
  guard let w = attr(app, kAXFocusedWindowAttribute), _AXUIElementGetWindow(w as! AXUIElement, &id) == .success, id == t.windowId else { return false }
  return isSafari(t.pid) || (attr(app, kAXFrontmostAttribute) as? Bool ?? false)
}

/// The element gets the keyboard focus, by a press: setting the focus of an element in a page brings Safari to the front.
func takeFocus(_ e: AXUIElement, _ t: Target) -> Bool {
  let has = { () -> Bool in attr(e, kAXFocusedAttribute) as? Bool ?? false }
  var id: CGWindowID = 0
  guard let w = attr(AXUIElementCreateApplication(t.pid), kAXFocusedWindowAttribute), _AXUIElementGetWindow(w as! AXUIElement, &id) == .success, id == t.windowId else { return false }
  if has() { return true }
  guard fields.contains(t.role) else { return false } // (pressing anything else would do more than focus it)
  AXUIElementPerformAction(e, kAXPressAction as CFString)
  for _ in 0..<25 { if has() { return true }; usleep(10_000) }
  return false
}

let keySource = CGEventSource(stateID: .privateState)
/// one key down and up, to an app and not to whatever is in front: a key by its code, or a character whatever the keyboard
func strike(_ code: CGKeyCode, _ character: String?, _ pid: pid_t) {
  for down in [true, false] {
    guard let k = CGEvent(keyboardEventSource: keySource, virtualKey: code, keyDown: down) else { return }
    k.flags = []
    if let c = character { let u = Array(c.utf16); k.keyboardSetUnicodeString(stringLength: u.count, unicodeString: u) }
    k.postToPid(pid)
  }
}

/// the entry with this name in a drop-down
func option(_ e: AXUIElement, _ want: String, _ level: Int = 0) -> AXUIElement? {
  for c in (attr(e, kAXChildrenAttribute) as? [AXUIElement]) ?? [] {
    if let a = readDetails(c), words(a[0]) == kAXMenuItemRole, norm(called(a) ?? "") == want { return c }
    if level < 4, let found = option(c, want, level + 1) { return found }
  }
  return nil
}

/** the element the agent meant, in the agent's window: hit-test at its centre and walk up, else a pruned search of that window */
func locate(_ t: Target) -> (AXUIElement, String)? {
  let app = AXUIElementCreateApplication(t.pid)
  AXUIElementSetMessagingTimeout(app, 1.0)
  var hit: AXUIElement?
  if AXUIElementCopyElementAtPosition(app, Float(t.center.x), Float(t.center.y), &hit) == .success, var e = hit {
    for _ in 0..<8 {
      // the hit-test finds whatever is on top at that point: a same-looking element in another window of the same app
      // (the user's own maximised Safari window in front of the agent's) is rejected here
      if t.matches(e) { if t.inTargetWindow(e) { return (e, "hit-test") }; break }
      guard let p = attr(e, kAXParentAttribute) else { break }
      e = p as! AXUIElement
    }
  }
  // covered by another window, the hit-test landed on a sibling, or the element is taller than what is visible (a
  // long document's text area): search the agent's window only, descending only into elements that overlap the target
  guard let win = window(t, app) else { return nil }
  let start = CFAbsoluteTimeGetCurrent()
  var budget = 5000
  func search(_ e: AXUIElement, _ depth: Int) -> AXUIElement? {
    budget -= 1
    if budget <= 0 || depth > 40 || CFAbsoluteTimeGetCurrent() - start > 0.3 { return nil }
    if t.matches(e) { return e }
    if let f = frame(e), f.width > 0, !f.insetBy(dx: -2, dy: -2).intersects(t.rect) { return nil }
    for c in (attr(e, kAXChildrenAttribute) as? [AXUIElement]) ?? [] { if let found = search(c, depth + 1) { return found } }
    return nil
  }
  if let found = search(win, 0), t.inTargetWindow(found) { return (found, "search") }
  return nil
}

func insideWebPage(_ e: AXUIElement) -> Bool {
  var cur: AXUIElement? = e
  for _ in 0..<40 {
    guard let c = cur else { return false }
    if attr(c, kAXRoleAttribute) as? String == "AXWebArea" { return true }
    cur = attr(c, kAXParentAttribute).map { $0 as! AXUIElement }
  }
  return false
}

func selectedRange(_ e: AXUIElement) -> CFRange? {
  guard let v = attr(e, kAXSelectedTextRangeAttribute) else { return nil }
  var r = CFRange(location: 0, length: 0)
  return AXValueGetValue(v as! AXValue, .cfRange, &r) ? r : nil
}

func handle(_ r: [String: Any]) {
  let id = r["id"] ?? 0
  let t0 = CFAbsoluteTimeGetCurrent()
  func done(_ ok: Bool, _ extra: [String: Any] = [:]) {
    var d: [String: Any] = ["id": id, "ok": ok, "ms": ((CFAbsoluteTimeGetCurrent() - t0) * 10000).rounded() / 10]
    for (k, v) in extra { d[k] = v }
    reply(d)
  }
  let op = r["op"] as? String ?? ""
  if op == "ping" { return done(true, ["trusted": AXIsProcessTrusted()]) }
  let num = { (k: String) -> Double in (r[k] as? NSNumber)?.doubleValue ?? 0 }
  // never act after the deadline: the caller has stopped waiting by then (no deadline = act now)
  let deadline = (r["deadline"] as? NSNumber)?.doubleValue ?? Double.infinity
  let late = { nowMs() > deadline }
  if late() { return done(false, ["error": "deadline passed before start: skipped"]) }
  if op == "read" {
    // a Chromium browser describes its pages only once an accessibility client has asked for them
    if r["wake"] as? Bool == true {
      let app = AXUIElementCreateApplication(pid_t(num("pid")))
      for k in ["AXManualAccessibility", "AXEnhancedUserInterface"] { AXUIElementSetAttributeValue(app, k as CFString, kCFBooleanTrue) }
    }
    guard let pid = (r["pid"] as? NSNumber)?.int32Value, let id = (r["windowId"] as? NSNumber)?.uint32Value, id != 0 else { return done(false, ["error": "bad request"]) }
    let app = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(app, 1.0)
    watch(pid)
    let t = Target(pid: pid, rect: .zero, role: "", label: "", windowId: id, winFrame: nil, winTitle: nil)
    guard let win = window(t, app) else { return done(false, ["error": "window not found"]) }
    let got = read(win, budget: num("budget") > 0 ? num("budget") : 2500)
    let snap: Int = stored {
      lastSnapshot += 1
      snapshots.append((lastSnapshot, got.elements))
      if snapshots.count > keepSnapshots { snapshots.removeFirst() }
      return lastSnapshot
    }
    return done(true, ["snap": snap, "elements": got.rows, "truncated": got.truncated])
  }
  guard let pid = (r["pid"] as? NSNumber)?.int32Value, let role = r["role"] as? String else { return done(false, ["error": "bad request"]) }
  let label = r["label"] as? String ?? ""
  let windowId = (r["windowId"] as? NSNumber)?.uint32Value ?? 0
  let winFrame: CGRect? = num("ww") > 0 && num("wh") > 0 ? CGRect(x: num("wx"), y: num("wy"), width: num("ww"), height: num("wh")) : nil
  let winTitle = r["winTitle"] as? String
  if windowId == 0 && (winFrame == nil || winTitle == nil) { return done(false, ["error": "no window to check the element against"]) }
  let t = Target(pid: pid, rect: CGRect(x: num("x"), y: num("y"), width: num("w"), height: num("h")), role: role, label: label,
                 windowId: windowId, winFrame: winFrame, winTitle: winTitle)
  let same = held(r, t)
  if same == nil {
    if op != "press" && op != "type" { return done(false, ["error": "the element is no longer what was read"]) }
    if unusableLabel(label) { return done(false, ["error": "no usable label to verify the element by"]) }
    guard t.rect.width > 0, t.rect.height > 0 else { return done(false, ["error": "no frame"]) }
  }
  guard let (e, how) = same.map({ ($0, "held") }) ?? locate(t) else { return done(false, ["error": "element not found in the agent's window where the agent saw it"]) }
  AXUIElementSetMessagingTimeout(e, 0.5) // bounds how long the action itself can block

  switch op {
  case "focus":
    // keys sent afterwards go to whatever has the app's focus: only "done" when that is this very element
    if late() { return done(false, ["error": "deadline passed: skipped"]) }
    return takeFocus(e, t) ? done(true, ["how": how]) : done(false, ["error": "the field did not take the focus"])
  case "keys":
    // a field in a web page takes text as key presses, nothing else is sure to reach the page's own code
    let text = r["text"] as? String ?? ""
    if attr(e, kAXSubroleAttribute) as? String == "AXSecureTextField" { return done(false, ["error": "a password field"]) }
    guard keysArrive(t) else { return done(false, ["error": "the browser is behind another app and takes no keys there"]) }
    guard takeFocus(e, t) else { return done(false, ["error": "the field did not take the focus"]) }
    var before = attr(e, kAXValueAttribute) as? String
    if late() { return done(false, ["error": "deadline passed: skipped"]) }
    // the caller says that what the field holds may go: to the end, and back over it
    if r["replace"] as? Bool == true, let old = before, !old.isEmpty, old.count <= 300 {
      strike(119, nil, t.pid)
      for _ in old { strike(51, nil, t.pid); usleep(1500) }
      for _ in 0..<40 { before = attr(e, kAXValueAttribute) as? String; if (before ?? "").isEmpty { break }; usleep(10_000) }
    }
    for c in text { strike(0, String(c), t.pid); usleep(2000) }
    guard let was = before else { return done(true, ["how": how]) } // nothing to read back
    for _ in 0..<70 {
      if let now = attr(e, kAXValueAttribute) as? String, now != was, norm(now).contains(norm(text)) { return done(true, ["how": how]) }
      usleep(10_000)
    }
    return done(false, ["uncertain": true, "how": how, "error": "the field does not show the text: it may still arrive"])
  case "key":
    guard let code = (r["code"] as? NSNumber)?.uint16Value else { return done(false, ["error": "no key"]) }
    guard keysArrive(t) else { return done(false, ["error": "the browser is behind another app and takes no keys there"]) }
    guard takeFocus(e, t) else { return done(false, ["error": "the field did not take the focus"]) }
    if late() { return done(false, ["error": "deadline passed: skipped"]) }
    strike(code, nil, t.pid)
    return done(true, ["how": how])
  case "choose":
    // an entry of a page's drop-down: pressed directly when the browser lists the entries of a closed one, else opened first
    let want = norm(r["text"] as? String ?? "")
    let chosen = { () -> Bool in norm(words(attr(e, kAXValueAttribute) ?? "" as CFString) ?? "") == want }
    if want.isEmpty { return done(false, ["error": "nothing to choose"]) }
    // an open drop-down keeps the whole browser waiting, and a chosen entry does not close it: Escape does, and the choice stays
    // out of view, in Oni's own window, no key arrives: there the list is closed by an action of its own
    let quiet = r["unseen"] as? Bool ?? false && !keysArrive(t)
    var closed = "by itself"
    let isOpen = { attr(e, kAXExpandedAttribute) as? Bool ?? false }
    let close = { () -> Bool in
      if quiet {
        for _ in 0..<5 { guard isOpen() else { return true }; usleep(10_000) }
        // a press closes it (a cancel does nothing there); open, it would keep the user's whole browser waiting
        AXUIElementPerformAction(e, kAXPressAction as CFString)
        for _ in 0..<50 { guard isOpen() else { closed = "by a press"; return true }; usleep(10_000) }
        return false
      }
      for i in 0..<100 {
        guard attr(e, kAXExpandedAttribute) as? Bool ?? false else { return true }
        if i % 50 == 0 { strike(53, nil, t.pid) }
        usleep(10_000)
      }
      return false
    }
    if chosen() { return close() ? done(true, ["how": "already chosen"]) : done(false, ["error": "the drop-down is open and does not close"]) }
    var entry = option(e, want)
    if entry == nil {
      guard quiet || keysArrive(t) else { return done(false, ["error": "the browser is behind another app and takes no keys there"]) }
      if late() { return done(false, ["error": "deadline passed: skipped"]) }
      guard AXUIElementPerformAction(e, kAXPressAction as CFString) == .success else { return done(false, ["error": "it did not open"]) }
      if isSafari(t.pid) {
        // Safari opens a Mac menu and does not list its entries: typing a name goes to that entry, Return takes it
        for _ in 0..<50 { if attr(e, kAXExpandedAttribute) as? Bool ?? false { break }; usleep(10_000) }
        usleep(100_000)
        for c in r["text"] as? String ?? "" { strike(0, String(c), t.pid); usleep(3000) }
        usleep(150_000)
        strike(36, nil, t.pid)
        for _ in 0..<60 { if chosen() { break }; usleep(10_000) }
        let closed = close()
        if chosen(), closed { return done(true, ["how": how]) }
        return done(false, ["uncertain": true, "how": how, "error": closed ? "the drop-down does not show the choice" : "the drop-down is still open"])
      }
      for _ in 0..<60 { usleep(10_000); entry = option(e, want); if entry != nil { break } }
      guard entry != nil else {
        _ = close() // as it was
        return done(false, ["error": "no such entry"])
      }
    }
    AXUIElementPerformAction(entry!, kAXPressAction as CFString)
    for _ in 0..<60 { if chosen() || (quiet && attr(e, kAXRoleAttribute) == nil) { break }; usleep(10_000) }
    let shut = close(), took = chosen()
    if quiet, shut, !took, attr(e, kAXRoleAttribute) == nil { return done(true, ["how": "the page changed"]) } // the choice led to another page
    if took, shut { return done(true, ["how": quiet ? "\(how), closed \(closed)" : how]) }
    return done(false, ["uncertain": true, "how": how, "error": shut ? "the drop-down does not show the choice" : "the drop-down is still open"])
  case "link":
    // where a link leads, and the address of the page it is on. Nothing is pressed
    let address = { (x: AXUIElement) -> String in (attr(x, "AXURL") as? URL)?.absoluteString ?? (attr(x, "AXURL") as? NSURL)?.absoluteString ?? "" }
    var page = "", up: AXUIElement? = e
    for _ in 0..<80 {
      guard let x = up else { break }
      if attr(x, kAXRoleAttribute) as? String == "AXWebArea" { page = address(x) }
      guard let p = attr(x, kAXParentAttribute) else { break }
      up = (p as! AXUIElement)
    }
    return done(true, ["how": how, "url": address(e), "page": page])
  case "press", "confirm":
    if late() { return done(false, ["error": "deadline passed: skipped"]) }
    let err = AXUIElementPerformAction(e, (op == "press" ? kAXPressAction : kAXConfirmAction) as CFString)
    if err == .success { return done(true, ["how": how]) }
    // -25205 (cannot complete) is also what a timed-out call returns: the press may or may not have happened
    if err == .cannotComplete { return done(false, ["uncertain": true, "how": how, "error": "AXPress could not complete (-25205): it may have happened"]) }
    return done(false, ["error": "AXPress refused (\(err.rawValue))"])
  case "type":
    let text = r["text"] as? String ?? ""
    if insideWebPage(e) { return done(false, ["error": "inside a web page: needs key events"]) }
    guard let before = attr(e, kAXValueAttribute) as? String else { return done(false, ["error": "the field's text can't be read"]) }
    let end = (before as NSString).length // AX text ranges count UTF-16 units
    // never type over a selection: the insert goes at the end of the text, with nothing selected
    guard let sel = selectedRange(e) else { return done(false, ["error": "the field's selection can't be read"]) }
    if !(sel.location == end && sel.length == 0) {
      if late() { return done(false, ["error": "deadline passed: skipped"]) }
      var caret = CFRange(location: end, length: 0)
      guard let v = AXValueCreate(.cfRange, &caret),
            AXUIElementSetAttributeValue(e, kAXSelectedTextRangeAttribute as CFString, v) == .success,
            let now = selectedRange(e), now.location == end, now.length == 0 else {
        return done(false, ["error": "could not put the cursor at the end of the text with nothing selected"])
      }
    }
    if late() { return done(false, ["error": "deadline passed: skipped"]) }
    let err = AXUIElementSetAttributeValue(e, kAXSelectedTextAttribute as CFString, text as CFString)
    if err == .cannotComplete { return done(false, ["uncertain": true, "how": how, "error": "insert could not complete (-25205): it may have happened"]) }
    guard err == .success else { return done(false, ["error": "insert refused (\(err.rawValue))"]) }
    let after = attr(e, kAXValueAttribute) as? String
    // only "done" if the field really changed (some fields accept the write and ignore it)
    if let a = after, a != before, text.isEmpty || a.contains(text) { return done(true, ["how": how]) }
    return done(false, ["error": "the field did not change"])
  case "fill":
    // a field of a page nobody sees: keys would wait until it is shown. Chromium hands a value set this way to the page as input
    let text = r["text"] as? String ?? ""
    guard fields.contains(role), attr(e, kAXSubroleAttribute) as? String != "AXSecureTextField" else { return done(false, ["error": "not a text field"]) }
    let old = words(attr(e, kAXValueAttribute) ?? "" as CFString) ?? "", want = r["replace"] as? Bool == true ? text : old + text
    if late() { return done(false, ["error": "deadline passed: skipped"]) }
    guard AXUIElementSetAttributeValue(e, kAXValueAttribute as CFString, want as CFString) == .success else { return done(false, ["error": "the field takes no value"]) }
    // a page out of view says what it holds a little late: not shown yet is no failure, and a second try could put the text in twice
    for _ in 0..<130 { if norm(words(attr(e, kAXValueAttribute) ?? "" as CFString) ?? "") == norm(want) { return done(true, ["how": how]) }; usleep(10_000) }
    return done(false, ["uncertain": true, "how": how, "error": "the field does not show the text yet"])
  case "set":
    // the same whether it is done once or twice, so a failure is never "uncertain": Cua may simply do it again
    let text = r["text"] as? String ?? ""
    if insideWebPage(e) { return done(false, ["error": "inside a web page: needs key events"]) }
    guard fields.contains(role), attr(e, kAXSubroleAttribute) as? String != "AXSecureTextField" else { return done(false, ["error": "not a text field"]) }
    if late() { return done(false, ["error": "deadline passed: skipped"]) }
    guard AXUIElementSetAttributeValue(e, kAXValueAttribute as CFString, text as CFString) == .success else { return done(false, ["error": "the field takes no value"]) }
    return (attr(e, kAXValueAttribute) as? String ?? "") == text ? done(true, ["how": how]) : done(false, ["error": "the field does not show the text"])
  default:
    return done(false, ["error": "unknown op \(op)"])
  }
}

reply(["ready": true, "trusted": AXIsProcessTrusted()])
// browsers have counted on since this helper last ran: their windows are looked for now, not when a job is waiting for one
for a in NSWorkspace.shared.runningApplications where (a.bundleIdentifier ?? "").range(of: "brave|chrome|edgemac|vivaldi|safari$", options: [.regularExpression, .caseInsensitive]) != nil {
  if a.activationPolicy == .regular { survey(a.processIdentifier, from: known(a.processIdentifier)) }
}
let news = NSWorkspace.shared.notificationCenter
_ = news.addObserver(forName: NSWorkspace.didLaunchApplicationNotification, object: nil, queue: nil) { n in
  if let a = n.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication, a.activationPolicy == .regular { watch(a.processIdentifier) }
}
_ = news.addObserver(forName: NSWorkspace.didTerminateApplicationNotification, object: nil, queue: nil) { n in
  if let a = n.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication { _ = stored { watched.removeValue(forKey: a.processIdentifier) } }
}
DispatchQueue.global().async { for a in NSWorkspace.shared.runningApplications where a.activationPolicy == .regular { watch(a.processIdentifier) } }

// the requests are read beside the main thread, which waits for news of windows
let work = DispatchQueue(label: "fastlane", attributes: .concurrent)
Thread.detachNewThread {
  while let line = readLine() {
    guard let d = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any] else { continue }
    work.async { handle(d) }
  }
  exit(0) // Stage has gone
}
RunLoop.main.run()
