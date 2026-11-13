import AVFoundation
import CoreMedia
import Foundation
import ScreenCaptureKit

/// Minimal macOS ScreenCaptureKit CLI that captures pure system audio (no mic)
/// and streams 16 kHz mono Int16 little-endian PCM to stdout.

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
    static func main() async {
        let stderr = FileHandle.standardError

        func fail(_ message: String) -> Never {
            if let data = "ERROR: \(message)\n".data(using: .utf8) {
                try? stderr.write(contentsOf: data)
            }
            exit(1)
        }

        do {
            let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
            guard let display = content.displays.first else {
                fail("No display found for ScreenCaptureKit.")
            }

            let filter = SCContentFilter(display: display, excludingWindows: [])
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
