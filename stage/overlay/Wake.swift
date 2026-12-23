// Hands-free: say "Oni" and Stage listens, say "sleep" and it stops. While it sleeps, the microphone's sound is looked at on this
// Mac only: the first two and a half seconds of whatever is said after a silence go to the Mac's own recogniser. What sounds like
// the name becomes a hold of the talk key ("call"), and Stage decides from ElevenLabs' text whether it really was the name.
import AVFoundation
import CoreAudio
import Speech

/** writes out the first words of something said, on this Mac */
@available(macOS 26, *)
final class NameSpotter {
  private static let locale = Locale(identifier: "en-US")
  private static func transcriber() -> DictationTranscriber {
    DictationTranscriber(locale: locale, contentHints: [.shortForm], transcriptionOptions: [],
                         reportingOptions: [.volatileResults, .frequentFinalization, .alternativeTranscriptions], attributeOptions: [])
  }
  /** what it wants to be fed; nil until `prepare` has run (the first time, macOS may have to fetch its language model) */
  private(set) static var format: AVAudioFormat?
  static func prepare() async {
    let t = transcriber()
    if let request = try? await AssetInventory.assetInstallationRequest(supporting: [t]) { try? await request.downloadAndInstall() }
    let f = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [t])
    await MainActor.run { format = f }
  }

  private let feed: AsyncStream<AnalyzerInput>.Continuation
  private var work: Task<Void, Never>?
  private let convert = Converter()

  init(_ heard: @escaping (String) -> Void) {
    let (sound, feed) = AsyncStream<AnalyzerInput>.makeStream()
    self.feed = feed
    work = Task.detached {
      let t = Self.transcriber()
      let analyzer = SpeechAnalyzer(modules: [t], options: .init(priority: .userInitiated, modelRetention: .processLifetime))
      let context = AnalysisContext()
      context.contextualStrings[.general] = ["Oni", "Hey Oni"]
      try? await analyzer.setContext(context)
      let reader = Task {
        do { for try await r in t.results { for a in [r.text] + r.alternatives { let s = String(a.characters); DispatchQueue.main.async { heard(s) } } } } catch {}
      }
      do {
        try await analyzer.start(inputSequence: sound)
        try await analyzer.finalizeAndFinishThroughEndOfInput()
      } catch {}
      await analyzer.cancelAndFinishNow()
      reader.cancel()
    }
  }

  func hear(_ b: AVAudioPCMBuffer) {
    guard let f = Self.format, let out = convert(b, to: f) else { return }
    feed.yield(AnalyzerInput(buffer: out))
  }
  /** no more sound: the words come faster then */
  func end() { feed.finish() }
}

/** sound in another format */
final class Converter {
  private var converter: AVAudioConverter?
  func callAsFunction(_ buf: AVAudioPCMBuffer, to: AVAudioFormat) -> AVAudioPCMBuffer? {
    if buf.format == to { return buf }
    if converter == nil || converter?.inputFormat != buf.format || converter?.outputFormat != to { converter = AVAudioConverter(from: buf.format, to: to) }
    guard let converter, let out = AVAudioPCMBuffer(pcmFormat: to, frameCapacity: AVAudioFrameCount(Double(buf.frameLength) * to.sampleRate / buf.format.sampleRate) + 64) else { return nil }
    var given = false
    converter.convert(to: out, error: nil) { _, status in
      if given { status.pointee = .noDataNow; return nil }
      given = true
      status.pointee = .haveData
      return buf
    }
    return out.frameLength > 0 ? out : nil
  }
}

final class HandsFree {
  enum Kind: String { case call, awake }
  /** the words so far could be the name. Wide on purpose: the Mac writes "Oni" as only, honey, funny, Annie, or drops it before "open" */
  static func couldBeName(_ words: String) -> Bool {
    words.range(of: #"^\W*(?:(?:hey|ok|okay|hi|pay|they)\W+)?(?:[a-z]{0,2}[aeiou]w?h?n+l?(?:y|ie|ey|ee|i|e)|on (?:me|knee|it|e)|oh (?:me|my|knee|nee|ni|any)|open)\b"#, options: [.regularExpression, .caseInsensitive]) != nil
  }

  var on = false { didSet { if !on { reset(); awake = false } } }
  /** Oni was called and listens to everything until "sleep" */
  var awake = false { didSet { if awake != oldValue { changed?(awake) } } }
  var lastUse: CFTimeInterval = 0
  /** Stage's own voice is in the room: it is not taken for an order, only the name counts */
  var speaking: () -> Bool = { false }
  var start: ((Kind, [AVAudioPCMBuffer]) -> Void)?
  var stop: (() -> Void)?
  var changed: ((Bool) -> Void)?

  private enum Phase { case quiet, spotting, holding, ignoring }
  private var phase = Phase.quiet
  private var recent: [AVAudioPCMBuffer] = [] // quiet: the last half second, so that the first sound is whole; spotting: everything since
  private var floor: Float = 0.005
  private var loudFor = 0.0, began: CFTimeInterval = 0, lastLoud: CFTimeInterval = 0
  private var spotter: AnyObject?
  private var turn = 0

  static let END_SILENCE = 1.1, SPOT_SECONDS = 2.5, IDLE_SECONDS = 120.0

  /** every piece of sound from the microphone */
  func hear(_ b: AVAudioPCMBuffer) {
    guard on, let p = b.int16ChannelData, b.frameLength > 0 else { return }
    let now = CACurrentMediaTime(), seconds = Double(b.frameLength) / b.format.sampleRate
    var sum: Float = 0
    for i in 0..<Int(b.frameLength) { let x = Float(p[0][i]) / 32768; sum += x * x }
    let level = (sum / Float(b.frameLength)).squareRoot()
    if phase == .quiet || level < floor { floor = level < floor ? floor * 0.9 + level * 0.1 : min(0.02, floor * 1.003) }
    let loud = level > max(0.006, floor * 3)
    if loud { lastLoud = now }
    let silence = now - lastLoud

    switch phase {
    case .quiet:
      recent.append(b)
      while Double(recent.count) * seconds > 0.5 { recent.removeFirst() }
      loudFor = loud ? loudFor + seconds : max(0, loudFor - seconds)
      guard loudFor > 0.06 else { return }
      loudFor = 0
      began = now
      if awake && !speaking() { phase = .holding; let r = recent; recent = []; start?(.awake, r) } else { spot() }
    case .spotting:
      recent.append(b)
      if #available(macOS 26, *), let s = spotter as? NameSpotter { s.hear(b); if silence > 0.35 { s.end() } }
      if now - began > Self.SPOT_SECONDS || silence > 1.5 { ignore() }
    case .holding:
      if silence > Self.END_SILENCE || now - began > 60 { phase = .quiet; recent = []; lastUse = now; stop?() }
    case .ignoring:
      if silence > 0.5 { reset() }
    }
  }

  private func spot() {
    guard #available(macOS 26, *), NameSpotter.format != nil else { return ignore() }
    phase = .spotting
    turn += 1
    let mine = turn
    let s = NameSpotter { [weak self] words in
      guard let self, self.phase == .spotting, self.turn == mine, Self.couldBeName(words) else { return }
      s_end(self.spotter)
      self.phase = .holding
      let r = self.recent
      self.recent = []
      self.start?(.call, r)
    }
    spotter = s
    for b in recent { s.hear(b) }
  }

  /** what is being said is not for Oni: wait until it is over */
  func ignore() { s_end(spotter); spotter = nil; recent = []; phase = .ignoring }
  func reset() { s_end(spotter); spotter = nil; recent = []; loudFor = 0; phase = .quiet }
}

private func s_end(_ s: AnyObject?) { if #available(macOS 26, *) { (s as? NameSpotter)?.end() } }

/** the microphone to keep open: never a headset's. An open Bluetooth microphone turns the music in it to telephone quality */
func microphoneToKeepOpen() -> AudioDeviceID? {
  func number(_ id: AudioObjectID, _ what: AudioObjectPropertySelector, _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal) -> UInt32? {
    var a = AudioObjectPropertyAddress(mSelector: what, mScope: scope, mElement: kAudioObjectPropertyElementMain), v: UInt32 = 0, n = UInt32(4)
    return AudioObjectGetPropertyData(id, &a, 0, nil, &n, &v) == noErr ? v : nil
  }
  let system = AudioObjectID(kAudioObjectSystemObject)
  guard let standard = number(system, kAudioHardwarePropertyDefaultInputDevice), let kind = number(standard, kAudioDevicePropertyTransportType),
        kind == kAudioDeviceTransportTypeBluetooth || kind == kAudioDeviceTransportTypeBluetoothLE else { return nil }
  var a = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDevices, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain), size: UInt32 = 0
  guard AudioObjectGetPropertyDataSize(system, &a, 0, nil, &size) == noErr else { return nil }
  var ids = [AudioDeviceID](repeating: 0, count: Int(size) / MemoryLayout<AudioDeviceID>.size)
  guard AudioObjectGetPropertyData(system, &a, 0, nil, &size, &ids) == noErr else { return nil }
  return ids.first {
    var s = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyStreams, mScope: kAudioObjectPropertyScopeInput, mElement: kAudioObjectPropertyElementMain), n: UInt32 = 0
    return number($0, kAudioDevicePropertyTransportType) == kAudioDeviceTransportTypeBuiltIn && AudioObjectGetPropertyDataSize($0, &s, 0, nil, &n) == noErr && n > 0
  }
}
