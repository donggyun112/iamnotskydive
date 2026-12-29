// Writes down what the microphone hears, on this Mac. The sound is neither kept nor sent anywhere.
// Each line is everything heard since the start. Its last words may still change in the next one.
// With the path of a sound file it hears that instead, at the speed it was spoken.
import AVFoundation
import Speech

setvbuf(stdout, nil, _IOLBF, 0)

func fail(_ why: String) -> Never {
    FileHandle.standardError.write(Data((why+"\n").utf8))
    exit(1)
}

func converted(_ buffer: AVAudioPCMBuffer, _ converter: AVAudioConverter) -> AVAudioPCMBuffer? {
    let ratio = converter.outputFormat.sampleRate/buffer.format.sampleRate
    guard let out = AVAudioPCMBuffer(pcmFormat: converter.outputFormat, frameCapacity: AVAudioFrameCount(Double(buffer.frameLength)*ratio)+64)
    else { return nil }
    var given = false
    var error: NSError?
    converter.convert(to: out, error: &error) { _, status in
        status.pointee = given ? .noDataNow : .haveData
        defer { given = true }
        return given ? nil : buffer
    }
    return error == nil && out.frameLength > 0 ? out : nil
}

// The field that started it is gone, however that happened.
let parent = getppid()
Thread.detachNewThread {
    while getppid() == parent { sleep(1) }
    exit(0)
}

let language = Locale(identifier: Locale.preferredLanguages.first ?? "en-US")
guard let locale = await SpeechTranscriber.supportedLocale(equivalentTo: language) else { fail("macOS cannot write down \(language.identifier)") }
let writer = SpeechTranscriber(locale: locale, transcriptionOptions: [], reportingOptions: [.volatileResults, .fastResults], attributeOptions: [])
do {
    if let missing = try await AssetInventory.assetInstallationRequest(supporting: [writer]) { try await missing.downloadAndInstall() }
} catch { fail("the speech model of macOS is missing: \(error.localizedDescription)") }
guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [writer]) else { fail("no speech model") }
let analyzer = SpeechAnalyzer(modules: [writer])
let (sound, into) = AsyncStream<AnalyzerInput>.makeStream()

let writing = Task {
    var settled = "", last = ""
    for try await result in writer.results {
        let words = String(result.text.characters)
        let all = (settled+words).split(whereSeparator: \.isWhitespace).joined(separator: " ")
        if result.isFinal { settled += words+" " }
        if !all.isEmpty && all != last {
            print(all)
            last = all
        }
    }
}

let engine = AVAudioEngine()
do {
    try await analyzer.start(inputSequence: sound)
    if CommandLine.arguments.count > 1 {
        let file = try AVAudioFile(forReading: URL(fileURLWithPath: CommandLine.arguments[1]))
        guard let converter = AVAudioConverter(from: file.processingFormat, to: format) else { fail("unknown sound format") }
        let size = AVAudioFrameCount(file.processingFormat.sampleRate/10)
        while file.framePosition < file.length {
            let buffer = AVAudioPCMBuffer(pcmFormat: file.processingFormat, frameCapacity: size)!
            try file.read(into: buffer, frameCount: size)
            if let out = converted(buffer, converter) { into.yield(AnalyzerInput(buffer: out)) }
            try await Task.sleep(for: .milliseconds(100))
        }
        into.finish()
        try await analyzer.finalizeAndFinishThroughEndOfInput()
    } else {
        guard await AVCaptureDevice.requestAccess(for: .audio) else {
            fail("Allow the microphone for your terminal in System Settings, Privacy & Security")
        }
        func open() throws {
            let natural = engine.inputNode.outputFormat(forBus: 0)
            guard natural.sampleRate > 0, let converter = AVAudioConverter(from: natural, to: format) else { fail("no microphone") }
            engine.inputNode.installTap(onBus: 0, bufferSize: 4096, format: natural) { buffer, _ in
                if let out = converted(buffer, converter) { into.yield(AnalyzerInput(buffer: out)) }
            }
            engine.prepare()
            try engine.start()
        }
        try open()
        // Another microphone, such as headphones put on, stops the engine.
        for await _ in NotificationCenter.default.notifications(named: .AVAudioEngineConfigurationChange, object: engine).map({ _ in () }) {
            engine.inputNode.removeTap(onBus: 0)
            try open()
        }
    }
    try await writing.value
} catch { fail(error.localizedDescription) }
