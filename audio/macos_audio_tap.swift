import AVFoundation
import CoreMedia
import Foundation
import ScreenCaptureKit

/// Minimal macOS ScreenCaptureKit CLI that captures pure system audio,
/// a single application's audio (--app <bundleID>), or a single window/tab's
/// audio (--window <windowID>), streaming 16 kHz mono Int16 PCM to stdout.
/// Also supports `--list` to output JSON of available apps and windows.

struct ShareableTarget: Codable {
    let kind: String       // "app" or "window"
    let id: String         // bundleIdentifier or windowID
    let name: String       // Display label
    let appName: String
    let windowTitle: String
}

final class AudioTapDelegate: NSObject, SCStreamOutput, SCStreamDelegate {
    private let stdout = FileHandle.standardOutput
    private let stderr = FileHandle.standardError

    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .audio else { return }
        guard CMSampleBufferDataIsReady(sampleBuffer) else { return }

        guard let formatDesc = CMSampleBufferGetFormatDescription(sampleBuffer),
              let asbdPtr = CMAudioFormatDescriptionGetStreamBasicDescription(formatDesc) else {
            return
        }
        let asbd = asbdPtr.pointee
        let channels = Int(asbd.mChannelsPerFrame)
        let isFloat = (asbd.mFormatFlags & kAudioFormatFlagIsFloat) != 0
        let bitsPerChannel = Int(asbd.mBitsPerChannel)

        var blockBuffer: CMBlockBuffer?

        var bufferListSizeNeeded = 0
        CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
            sampleBuffer,
            bufferListSizeNeededOut: &bufferListSizeNeeded,
            bufferListOut: nil,
            bufferListSize: 0,
            blockBufferAllocator: nil,
            blockBufferMemoryAllocator: nil,
            flags: 0,
            blockBufferOut: nil
        )

        let rawListPtr = UnsafeMutableRawPointer.allocate(
            byteCount: max(bufferListSizeNeeded, MemoryLayout<AudioBufferList>.size),
            alignment: MemoryLayout<AudioBufferList>.alignment
        )
        defer { rawListPtr.deallocate() }
        let ablPtr = rawListPtr.bindMemory(to: AudioBufferList.self, capacity: 1)

        let status = CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
            sampleBuffer,
            bufferListSizeNeededOut: nil,
            bufferListOut: ablPtr,
            bufferListSize: bufferListSizeNeeded,
            blockBufferAllocator: kCFAllocatorDefault,
            blockBufferMemoryAllocator: kCFAllocatorDefault,
            flags: kCMSampleBufferFlag_AudioBufferList_Assure16ByteAlignment,
            blockBufferOut: &blockBuffer
        )

        guard status == noErr else { return }

        let buffers = UnsafeMutableAudioBufferListPointer(ablPtr)
        guard let firstBuf = buffers.first, let dataPtr = firstBuf.mData else { return }

        var pcmOut = Data()

        if isFloat && bitsPerChannel == 32 {
            if buffers.count > 1 {
                // Non-interleaved Float32: average across buffer channels
                let frameCount = Int(firstBuf.mDataByteSize) / MemoryLayout<Float32>.size
                pcmOut.reserveCapacity(frameCount * 2)
                let chCount = Float32(buffers.count)
                for i in 0..<frameCount {
                    var sum: Float32 = 0
                    for b in buffers {
                        if let ptr = b.mData?.assumingMemoryBound(to: Float32.self) {
                            sum += ptr[i]
                        }
                    }
                    let sample = max(-1.0, min(1.0, sum / chCount))
                    var intSample = Int16(sample * 32767.0).littleEndian
                    withUnsafeBytes(of: &intSample) { pcmOut.append(contentsOf: $0) }
                }
            } else {
                // Interleaved Float32
                let totalSamples = Int(firstBuf.mDataByteSize) / MemoryLayout<Float32>.size
                let frameCount = totalSamples / max(1, channels)
                let floatPtr = dataPtr.assumingMemoryBound(to: Float32.self)
                pcmOut.reserveCapacity(frameCount * 2)
                for f in 0..<frameCount {
                    var sum: Float32 = 0
                    for c in 0..<max(1, channels) {
                        sum += floatPtr[f * channels + c]
                    }
                    let sample = max(-1.0, min(1.0, sum / Float32(max(1, channels))))
                    var intSample = Int16(sample * 32767.0).littleEndian
                    withUnsafeBytes(of: &intSample) { pcmOut.append(contentsOf: $0) }
                }
            }
        } else if !isFloat && bitsPerChannel == 16 {
            let totalSamples = Int(firstBuf.mDataByteSize) / MemoryLayout<Int16>.size
            let intPtr = dataPtr.assumingMemoryBound(to: Int16.self)
            if channels <= 1 {
                pcmOut.append(Data(bytes: dataPtr, count: Int(firstBuf.mDataByteSize)))
            } else {
                let frameCount = totalSamples / channels
                pcmOut.reserveCapacity(frameCount * 2)
                for f in 0..<frameCount {
                    var sum: Int32 = 0
                    for c in 0..<channels {
                        sum += Int32(intPtr[f * channels + c])
                    }
                    var intSample = Int16(sum / Int32(channels)).littleEndian
                    withUnsafeBytes(of: &intSample) { pcmOut.append(contentsOf: $0) }
                }
            }
        }

        if !pcmOut.isEmpty {
            try? stdout.write(contentsOf: pcmOut)
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        let msg = "ERROR: SCStream stopped: \(error.localizedDescription)\n"
        if let data = msg.data(using: .utf8) {
            try? stderr.write(contentsOf: data)
        }
        exit(1)
    }
}

@main
struct MacOSAudioTap {
    private static let ignoredBundles: Set<String> = [
        "com.apple.dock",
        "com.apple.WindowServer",
        "com.apple.controlcenter",
        "com.apple.systemuiserver",
        "com.apple.notificationcenterui",
        "com.apple.Spotlight",
        "com.apple.finder",
        "com.apple.loginwindow",
        "com.apple.TextInputMenuAgent",
        "com.apple.TextInputSwitcher",
        "com.apple.WallpaperAgent",
        "com.apple.universalcontrol",
        "com.apple.AirPlayUIAgent",
        "com.ninacunha.meetingscribe",
        "com.ninacunha.meetingscribe.audiotap",
    ]

    private static let priorityKeywords: [String] = [
        "safari", "chrome", "firefox", "arc", "brave", "edge", "opera", "vivaldi", "zen",
        "zoom", "teams", "discord", "webex", "slack", "skype", "meet", "facetime",
        "vlc", "quicktime", "iina", "spotify", "music", "podcasts", "tv",
    ]

    static func main() async {
        let stderr = FileHandle.standardError
        let stdout = FileHandle.standardOutput
        let args = Array(CommandLine.arguments.dropFirst())

        func fail(_ message: String) -> Never {
            if let data = "ERROR: \(message)\n".data(using: .utf8) {
                try? stderr.write(contentsOf: data)
            }
            exit(1)
        }

        do {
            let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: false)

            if args.first == "--list" {
                var targets: [ShareableTarget] = []

                // Collect apps that own at least one substantive window
                var appsWithWindows = Set<String>()
                var validWindows: [SCWindow] = []

                for win in content.windows {
                    guard let app = win.owningApplication else { continue }
                    let bundle = app.bundleIdentifier
                    if bundle.isEmpty || ignoredBundles.contains(bundle) { continue }
                    if win.frame.width < 120 || win.frame.height < 80 { continue }
                    appsWithWindows.insert(bundle)
                    let title = (win.title ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                    if !title.isEmpty && title.lowercased() != app.applicationName.lowercased() {
                        validWindows.append(win)
                    }
                }

                // Sort apps: priority media/browser/meeting apps first, then alphabetical
                let sortedApps = content.applications.filter { app in
                    let b = app.bundleIdentifier
                    guard !b.isEmpty, !ignoredBundles.contains(b) else { return false }
                    let nameLower = app.applicationName.lowercased()
                    let isPriority = priorityKeywords.contains { nameLower.contains($0) || b.lowercased().contains($0) }
                    return appsWithWindows.contains(b) || isPriority
                }.sorted { a, b in
                    let aName = a.applicationName.lowercased()
                    let bName = b.applicationName.lowercased()
                    let aPrio = priorityKeywords.contains { aName.contains($0) }
                    let bPrio = priorityKeywords.contains { bName.contains($0) }
                    if aPrio != bPrio { return aPrio }
                    return aName < bName
                }

                var seenBundles = Set<String>()
                for app in sortedApps {
                    let b = app.bundleIdentifier
                    if seenBundles.contains(b) { continue }
                    seenBundles.insert(b)
                    targets.append(
                        ShareableTarget(
                            kind: "app",
                            id: b,
                            name: "App: \(app.applicationName)",
                            appName: app.applicationName,
                            windowTitle: ""
                        )
                    )
                }

                // Sort windows: browser/meeting windows first so active tabs are easy to pick
                let sortedWindows = validWindows.sorted { a, b in
                    let aApp = (a.owningApplication?.applicationName ?? "").lowercased()
                    let bApp = (b.owningApplication?.applicationName ?? "").lowercased()
                    let aPrio = priorityKeywords.contains { aApp.contains($0) }
                    let bPrio = priorityKeywords.contains { bApp.contains($0) }
                    if aPrio != bPrio { return aPrio }
                    return aApp < bApp
                }

                for win in sortedWindows.prefix(25) {
                    guard let app = win.owningApplication else { continue }
                    let rawTitle = (win.title ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                    let clipped = rawTitle.count > 42 ? String(rawTitle.prefix(39)) + "..." : rawTitle
                    targets.append(
                        ShareableTarget(
                            kind: "window",
                            id: String(win.windowID),
                            name: "Tab/Window: \(app.applicationName) — \(clipped)",
                            appName: app.applicationName,
                            windowTitle: rawTitle
                        )
                    )
                }

                let encoder = JSONEncoder()
                if let jsonData = try? encoder.encode(targets) {
                    try? stdout.write(contentsOf: jsonData)
                    if let nl = "\n".data(using: .utf8) {
                        try? stdout.write(contentsOf: nl)
                    }
                }
                exit(0)
            }

            guard let display = content.displays.first else {
                fail("No display found for ScreenCaptureKit.")
            }

            let filter: SCContentFilter
            if args.count >= 2 && args[0] == "--app" {
                let targetId = args[1]
                guard let app = content.applications.first(where: {
                    $0.bundleIdentifier == targetId || $0.applicationName.caseInsensitiveCompare(targetId) == .orderedSame
                }) else {
                    fail("Application '\(targetId)' is no longer running.")
                }
                filter = SCContentFilter(display: display, including: [app], exceptingWindows: [])
            } else if args.count >= 2 && args[0] == "--window" {
                guard let winId = CGWindowID(args[1]),
                      let win = content.windows.first(where: { $0.windowID == winId }) else {
                    fail("Selected window/tab (ID \(args[1])) is no longer open.")
                }
                filter = SCContentFilter(desktopIndependentWindow: win)
            } else {
                filter = SCContentFilter(display: display, excludingWindows: [])
            }

            let config = SCStreamConfiguration()
            config.capturesAudio = true
            config.excludesCurrentProcessAudio = true
            config.sampleRate = 16000
            config.channelCount = 1
            config.width = 2
            config.height = 2
            config.minimumFrameInterval = CMTime(value: 1, timescale: 1)

            let delegate = AudioTapDelegate()
            let stream = SCStream(filter: filter, configuration: config, delegate: delegate)
            let audioQueue = DispatchQueue(label: "meeting_scribe.macos_audio_tap")
            try stream.addStreamOutput(delegate, type: .audio, sampleHandlerQueue: audioQueue)
            try await stream.startCapture()

            if let readyData = "READY\n".data(using: .utf8) {
                try? stderr.write(contentsOf: readyData)
            }

            signal(SIGINT, SIG_IGN)
            signal(SIGTERM, SIG_IGN)

            let sigintSource = DispatchSource.makeSignalSource(signal: SIGINT, queue: .main)
            let sigtermSource = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)

            let stopAndExit: () -> Void = {
                Task {
                    try? await stream.stopCapture()
                    exit(0)
                }
            }

            sigintSource.setEventHandler(handler: stopAndExit)
            sigtermSource.setEventHandler(handler: stopAndExit)
            sigintSource.resume()
            sigtermSource.resume()

            await withCheckedContinuation { (_: CheckedContinuation<Void, Never>) in
                // Run until SIGINT or SIGTERM
            }
        } catch {
            fail("ScreenCaptureKit permission or capture failed: \(error.localizedDescription)")
        }
    }
}
