// audio/windows_audio_tap.cs
// Zero-dependency Windows WASAPI Loopback audio capture helper.
// Compiles with stock Windows .NET Framework csc.exe and streams
// 16 kHz mono Int16 little-endian PCM to stdout.
// Supports `--list` to enumerate open application windows with audio potential.

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace MeetingScribeAudioTap
{
    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
    internal class MMDeviceEnumeratorComObject { }

    internal enum EDataFlow { eRender = 0, eCapture = 1, eAll = 2 }
    internal enum ERole { eConsole = 0, eMultimedia = 1, eCommunications = 2 }

    [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    internal interface IMMDeviceEnumerator
    {
        int EnumAudioEndpoints(EDataFlow dataFlow, uint dwStateMask, out IntPtr ppDevices);
        int GetDefaultAudioEndpoint(EDataFlow dataFlow, ERole role, out IMMDevice ppEndpoint);
    }

    [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    internal interface IMMDevice
    {
        int Activate(ref Guid iid, uint dwClsCtx, IntPtr pActivationParams, [MarshalAs(UnmanagedType.IUnknown)] out object ppInterface);
    }

    [StructLayout(LayoutKind.Sequential)]
    internal struct WAVEFORMATEX
    {
        public ushort wFormatTag;
        public ushort nChannels;
        public uint nSamplesPerSec;
        public uint nAvgBytesPerSec;
        public ushort nBlockAlign;
        public ushort wBitsPerSample;
        public ushort cbSize;
    }

    [ComImport, Guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    internal interface IAudioClient
    {
        int Initialize(int ShareMode, uint StreamFlags, long hnsBufferDuration, long hnsPeriodicity, IntPtr pFormat, IntPtr AudioSessionGuid);
        int GetBufferSize(out uint pNumBufferFrames);
        int GetStreamLatency(out long phnsLatency);
        int GetCurrentPadding(out uint pNumPaddingFrames);
        int IsFormatSupported(int ShareMode, IntPtr pFormat, out IntPtr ppClosestMatch);
        int GetMixFormat(out IntPtr ppDeviceFormat);
        int GetDevicePeriod(out long phnsDefaultDevicePeriod, out long phnsMinimumDevicePeriod);
        int Start();
        int Stop();
        int Reset();
        int SetEventHandle(IntPtr eventHandle);
        int GetService(ref Guid riid, [MarshalAs(UnmanagedType.IUnknown)] out object ppv);
    }

    [ComImport, Guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    internal interface IAudioCaptureClient
    {
        int GetBuffer(out IntPtr ppData, out uint pNumFramesToRead, out uint pdwFlags, out ulong pu64DevicePosition, out ulong pu64QPCPosition);
        int ReleaseBuffer(uint NumFramesRead);
        int GetNextPacketSize(out uint pNumFramesInNextPacket);
    }

    internal static class Program
    {
        private const uint AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000;
        private const uint AUDCLNT_BUFFERFLAGS_SILENT = 0x2;
        private const ushort WAVE_FORMAT_IEEE_FLOAT = 0x0003;
        private const ushort WAVE_FORMAT_PCM = 0x0001;
        private const ushort WAVE_FORMAT_EXTENSIBLE = 0xFFFE;
        private static volatile bool _running = true;

        private static string EscapeJson(string s)
        {
            if (string.IsNullOrEmpty(s)) return "";
            return s.Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", " ").Replace("\n", " ");
        }

        private static void ListTargets()
        {
            var sb = new StringBuilder();
            sb.Append("[");
            bool first = true;
            var seenApps = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            foreach (var proc in Process.GetProcesses())
            {
                try
                {
                    if (proc.MainWindowHandle == IntPtr.Zero) continue;
                    string title = proc.MainWindowTitle;
                    string appName = proc.ProcessName;
                    if (string.IsNullOrWhiteSpace(title) || string.IsNullOrWhiteSpace(appName)) continue;

                    if (!seenApps.Contains(appName))
                    {
                        seenApps.Add(appName);
                        if (!first) sb.Append(",");
                        first = false;
                        sb.AppendFormat(
                            "{{\"kind\":\"app\",\"id\":\"{0}\",\"name\":\"App: {0} (System Loopback)\",\"appName\":\"{0}\",\"windowTitle\":\"\"}}",
                            EscapeJson(appName)
                        );
                    }

                    string clipped = title.Length > 42 ? title.Substring(0, 39) + "..." : title;
                    if (!first) sb.Append(",");
                    first = false;
                    sb.AppendFormat(
                        "{{\"kind\":\"window\",\"id\":\"{0}\",\"name\":\"Tab/Window: {1} — {2}\",\"appName\":\"{1}\",\"windowTitle\":\"{3}\"}}",
                        proc.Id,
                        EscapeJson(appName),
                        EscapeJson(clipped),
                        EscapeJson(title)
                    );
                }
                catch { }
            }
            sb.Append("]");
            Console.Out.WriteLine(sb.ToString());
        }

        public static int Main(string[] args)
        {
            if (args.Length > 0 && args[0] == "--list")
            {
                ListTargets();
                return 0;
            }

            Console.CancelKeyPress += (s, e) => { e.Cancel = true; _running = false; };

            try
            {
                var enumerator = (IMMDeviceEnumerator)new MMDeviceEnumeratorComObject();
                IMMDevice device;
                int hr = enumerator.GetDefaultAudioEndpoint(EDataFlow.eRender, ERole.eConsole, out device);
                if (hr != 0 || device == null)
                {
                    Console.Error.WriteLine("ERROR: No default Windows audio output device found.");
                    return 1;
                }

                Guid iidAudioClient = new Guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2");
                object clientObj;
                hr = device.Activate(ref iidAudioClient, 0x17, IntPtr.Zero, out clientObj);
                var audioClient = (IAudioClient)clientObj;

                IntPtr mixFormatPtr;
                audioClient.GetMixFormat(out mixFormatPtr);
                WAVEFORMATEX fmt = (WAVEFORMATEX)Marshal.PtrToStructure(mixFormatPtr, typeof(WAVEFORMATEX));

                int channels = fmt.nChannels;
                int sampleRate = (int)fmt.nSamplesPerSec;
                int bitsPerSample = fmt.wBitsPerSample;
                bool isFloat = (fmt.wFormatTag == WAVE_FORMAT_IEEE_FLOAT);
                if (fmt.wFormatTag == WAVE_FORMAT_EXTENSIBLE && fmt.cbSize >= 22)
                {
                    // SubFormat GUID starts at offset 18 + 6 = 24 bytes in WAVEFORMATEXTENSIBLE
                    byte[] subFormatBytes = new byte[16];
                    Marshal.Copy(IntPtr.Add(mixFormatPtr, 24), subFormatBytes, 0, 16);
                    Guid subFormat = new Guid(subFormatBytes);
                    if (subFormat == new Guid("00000003-0000-0010-8000-00aa00389b71"))
                        isFloat = true;
                }

                hr = audioClient.Initialize(0, AUDCLNT_STREAMFLAGS_LOOPBACK, 1000000, 0, mixFormatPtr, IntPtr.Zero);
                if (hr != 0)
                {
                    Console.Error.WriteLine("ERROR: Failed to initialize WASAPI loopback (0x" + hr.ToString("X") + ").");
                    return 1;
                }

                Guid iidCaptureClient = new Guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317");
                object captureObj;
                audioClient.GetService(ref iidCaptureClient, out captureObj);
                var captureClient = (IAudioCaptureClient)captureObj;

                audioClient.Start();
                Console.Error.WriteLine("READY");
                Console.Error.Flush();

                Stream stdout = Console.OpenStandardOutput();
                double ratio = (double)sampleRate / 16000.0;
                double srcPos = 0.0;

                while (_running)
                {
                    uint packetLength = 0;
                    captureClient.GetNextPacketSize(out packetLength);
                    if (packetLength == 0)
                    {
                        Thread.Sleep(15);
                        continue;
                    }

                    while (packetLength > 0 && _running)
                    {
                        IntPtr dataPtr;
                        uint numFrames;
                        uint flags;
                        ulong devPos, qpcPos;
                        hr = captureClient.GetBuffer(out dataPtr, out numFrames, out flags, out devPos, out qpcPos);
                        if (hr != 0) break;

                        float[] mono = new float[numFrames];
                        if ((flags & AUDCLNT_BUFFERFLAGS_SILENT) == 0 && dataPtr != IntPtr.Zero)
                        {
                            if (isFloat && bitsPerSample == 32)
                            {
                                float[] raw = new float[numFrames * channels];
                                Marshal.Copy(dataPtr, raw, 0, raw.Length);
                                for (uint f = 0; f < numFrames; f++)
                                {
                                    float sum = 0f;
                                    for (int c = 0; c < channels; c++) sum += raw[f * channels + c];
                                    mono[f] = sum / channels;
                                }
                            }
                            else if (bitsPerSample == 16)
                            {
                                short[] raw = new short[numFrames * channels];
                                Marshal.Copy(dataPtr, raw, 0, raw.Length);
                                for (uint f = 0; f < numFrames; f++)
                                {
                                    float sum = 0f;
                                    for (int c = 0; c < channels; c++) sum += raw[f * channels + c] / 32768f;
                                    mono[f] = sum / channels;
                                }
                            }
                        }

                        captureClient.ReleaseBuffer(numFrames);

                        // Downsample to 16 kHz mono Int16 PCM
                        int outSamples = (int)((numFrames - srcPos) / ratio);
                        if (outSamples > 0)
                        {
                            byte[] outBytes = new byte[outSamples * 2];
                            int outIdx = 0;
                            while (srcPos < numFrames && outIdx < outSamples)
                            {
                                int idx = (int)srcPos;
                                float val = Math.Max(-1.0f, Math.Min(1.0f, mono[idx]));
                                short s16 = (short)(val * 32767.0f);
                                outBytes[outIdx * 2] = (byte)(s16 & 0xFF);
                                outBytes[outIdx * 2 + 1] = (byte)((s16 >> 8) & 0xFF);
                                outIdx++;
                                srcPos += ratio;
                            }
                            srcPos -= numFrames;
                            if (srcPos < 0) srcPos = 0;
                            stdout.Write(outBytes, 0, outIdx * 2);
                            stdout.Flush();
                        }
                        else
                        {
                            srcPos = Math.Max(0, srcPos - numFrames);
                        }

                        captureClient.GetNextPacketSize(out packetLength);
                    }
                }

                audioClient.Stop();
                return 0;
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("ERROR: WASAPI capture failed: " + ex.Message);
                return 1;
            }
        }
    }
}
