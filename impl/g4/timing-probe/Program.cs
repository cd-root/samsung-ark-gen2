using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.Loader;
using System.Threading;
using Tizen.TV.Broadcast.TVService;
using Tizen.TV.Broadcast.TVService.API.Interface;
using Tizen.TV.Broadcast.TVService.Types;
using Tizen.TV.Multiview;
using Tizen.TV.Multiview.MultiviewAPIEnum;

namespace TvsTimingProbe
{
    internal static class Program
    {
        private const string DefaultFrameworkDir = "/usr/share/dotnet.tizen/framework";
        private const string MultiviewProbeAppId = "org.tizen.tv-timing-probe";
        private const int ListenMinSecs = 10;
        private const int ListenMaxSecs = 120;

        // Bounded candidate handles evidenced from decompiled MSView/ScreenOnScreen,
        // live current_configuration (RscID 1, 2), and Profile enum (Main=1, PIP=101, Dual=201).
        private static readonly (string Name, int ProfileId, ushort SubId)[] CandidateHandles =
        {
            ("Main", 1, 0),
            ("Main", 1, 1),
            ("Main", 1, 2),
            ("Main", 1, 3),
            ("PIP", 101, 0),
            ("PIP", 101, 1),
            ("Dual", 201, 0),
            ("Dual", 201, 1),
        };

        // Main subs 0..3 for bounded signal listening.
        private static readonly ushort[] ListenMainSubs = { 0, 1, 2, 3 };

        // Exact SignalType IDs from decompiled SignalType.cs:
        //   26  SignalExtSourceSignalOk
        //   28  SignalExtSourceNoSignal
        //   29  SignalExtSourceUnplug
        //   66  SignalResolutionChanged
        //   73  SignalSourceStateChanged
        //   82  SignalPictureSizeChange
        //   128 SignalSourceInfoChange
        //   190 SignalSourceChangeFinished
        private static readonly int[] ListenSignalIds = { 26, 28, 29, 66, 73, 82, 128, 190 };

        private static readonly object ConsoleLock = new object();
        private static string _frameworkDir = DefaultFrameworkDir;

        // Rooted static references so native libtvs-api-lite.so IPC callbacks cannot hit a GC'd delegate.
        private static object _rootedCallback;
        private static object _rootedSubscriber;
        private static Stopwatch _listenWatch;
        private static int _callbackCount;

        public static int Main(string[] args)
        {
            // Strict CLI validation BEFORE printing PROBE_START, registering assembly resolver,
            // or touching TVService / MultiviewAPI.
            if (args.Length == 0)
            {
                PrintUsage();
                return 2;
            }

            string mode = args[0];
            int listenSecs = 0;

            if (mode == "poll")
            {
                if (args.Length != 1)
                {
                    PrintUsage();
                    return 2;
                }
            }
            else if (mode == "listen")
            {
                if (args.Length != 2)
                {
                    Console.Error.WriteLine("LISTEN_REJECTED reason=arity allowed=10..120");
                    PrintUsage();
                    return 2;
                }

                if (!int.TryParse(args[1], NumberStyles.Integer, CultureInfo.InvariantCulture, out listenSecs)
                    || listenSecs < ListenMinSecs
                    || listenSecs > ListenMaxSecs)
                {
                    Console.Error.WriteLine($"LISTEN_REJECTED secs={OneLine(args[1])} allowed=10..120");
                    PrintUsage();
                    return 2;
                }
            }
            else
            {
                PrintUsage();
                return 2;
            }

            string envDir = Environment.GetEnvironmentVariable("TVS_PROBE_FRAMEWORK_DIR");
            if (!string.IsNullOrWhiteSpace(envDir))
            {
                _frameworkDir = envDir;
            }

            string smack = ReadTrimmedOrPlaceholder("/proc/self/attr/current");
            if (mode == "listen")
            {
                Console.WriteLine(
                    $"PROBE_START mode=listen secs={listenSecs} pid={Environment.ProcessId} smack={smack} fwdir={_frameworkDir} fwdir_exists={Directory.Exists(_frameworkDir)}");
            }
            else
            {
                Console.WriteLine(
                    $"PROBE_START mode=poll pid={Environment.ProcessId} smack={smack} fwdir={_frameworkDir} fwdir_exists={Directory.Exists(_frameworkDir)}");
            }
            Console.Out.Flush();

            AssemblyLoadContext.Default.Resolving += ResolveFrameworkAssembly;

            if (mode == "poll")
            {
                RunPoll();
                Console.WriteLine("TIMING_DONE");
                Console.Out.Flush();
                return 0;
            }

            RunListen(listenSecs);
            Console.WriteLine("TIMING_DONE");
            Console.Out.Flush();
            return 0;
        }

        private static void PrintUsage()
        {
            Console.Error.WriteLine("usage: TvsTimingProbe.dll <poll | listen <10..120>>");
        }

        private static Assembly ResolveFrameworkAssembly(AssemblyLoadContext alc, AssemblyName name)
        {
            if (string.IsNullOrEmpty(name.Name))
            {
                return null;
            }

            string candidate = Path.Combine(_frameworkDir, name.Name + ".dll");
            if (File.Exists(candidate))
            {
                WriteLineLocked($"RESOLVE {name.Name} -> {candidate}");
                return alc.LoadFromAssemblyPath(candidate);
            }

            if (_frameworkDir != DefaultFrameworkDir)
            {
                string fallback = Path.Combine(DefaultFrameworkDir, name.Name + ".dll");
                if (File.Exists(fallback))
                {
                    WriteLineLocked($"RESOLVE {name.Name} -> {fallback}");
                    return alc.LoadFromAssemblyPath(fallback);
                }
            }

            return null;
        }

        private static void RunPoll()
        {
            for (int i = 0; i < CandidateHandles.Length; i++)
            {
                var h = CandidateHandles[i];
                try
                {
                    PollHandleTvs(h.Name, h.ProfileId, h.SubId);
                }
                catch (Exception ex)
                {
                    WriteLineLocked($"HANDLE screen={h.Name}({h.ProfileId}) sub={h.SubId} -> EX {FormatException(ex)}");
                }
            }

            try
            {
                PollMultiviewApi();
            }
            catch (Exception ex)
            {
                WriteLineLocked($"MVAPI_EX outer -> EX {FormatException(ex)}");
            }
        }

        // Kept strictly out of Main/RunPoll via NoInlining so PROBE_START always prints before
        // the JIT resolves any Tizen.TV.Broadcast.TVService type references.
        [MethodImpl(MethodImplOptions.NoInlining)]
        private static void PollHandleTvs(string profileName, int profileId, ushort subId)
        {
            TVServiceAPI api = TVServiceAPI.Instance();
            Profile profile = (Profile)profileId;

            // 1. IAVControl.GetResolution (strictly read-only; prints enum + all 18 ResolutionInformation fields).
            try
            {
                using IAVControl av = api.CreateAVControl(profile, subId);
                if (av == null)
                {
                    WriteLineLocked($"AV screen={profileName}({profileId}) sub={subId} -> NULL");
                }
                else
                {
                    Resolution res = Resolution.Min;
                    ResolutionInformation info = new ResolutionInformation();
                    int ret = av.GetResolution(ref res, info);
                    string resName = Enum.IsDefined(typeof(Resolution), res) ? res.ToString() : "UNKNOWN";
                    string arName = Enum.IsDefined(typeof(AspectRatioType), info.aspectRatio)
                        ? info.aspectRatio.ToString()
                        : "UNKNOWN";
                    WriteLineLocked(
                        $"AV screen={profileName}({profileId}) sub={subId} -> ret={ret} res={(int)res}({resName}) " +
                        $"horiz={info.horizontal} vert={info.vertical} freq={info.frequency} hFreq={info.hFrequency} " +
                        $"status={info.status} scanType={info.scanType} aspect={(int)info.aspectRatio}({arName}) " +
                        $"nearFreq={info.nearFreqency} hdcp={info.hdcpType} hTotal={info.hTotal} vTotal={info.vTotal} " +
                        $"hPol={info.hSyncPolarity} vPol={info.vSyncPolarity} colorFmt={info.colorFormat} " +
                        $"HStart={info.HStart} VStart={info.VStart} SyncLock={info.SyncLock} IsPipDisable={info.IsPipDisable}");
                }
            }
            catch (Exception ex)
            {
                WriteLineLocked($"AV screen={profileName}({profileId}) sub={subId} -> EX {FormatException(ex)}");
            }

            // 2. ISourceControl.GetCurrentSourceInfo + GetSourceState (strictly read-only).
            try
            {
                using ISourceControl sc = api.CreateSourceControl(profile, subId);
                if (sc == null)
                {
                    WriteLineLocked($"SRC screen={profileName}({profileId}) sub={subId} -> NULL");
                }
                else
                {
                    string srcPart = ReadCurrentSourcePart(sc);
                    string statePart = ReadSourceStatePart(sc);
                    WriteLineLocked($"SRC screen={profileName}({profileId}) sub={subId} -> {srcPart} {statePart}");
                }
            }
            catch (Exception ex)
            {
                WriteLineLocked($"SRC screen={profileName}({profileId}) sub={subId} -> EX {FormatException(ex)}");
            }

            // 3. IVideoControl.GetSRCSize + GetSize + GetPictureSize (strictly read-only context).
            try
            {
                using IVideoControl vc = api.CreateVideoControl(profile, subId);
                if (vc == null)
                {
                    WriteLineLocked($"VID screen={profileName}({profileId}) sub={subId} -> NULL");
                }
                else
                {
                    string srcSizePart = ReadSrcSizePart(vc);
                    string sizePart = ReadSizePart(vc);
                    string picPart = ReadPictureSizePart(vc);
                    WriteLineLocked($"VID screen={profileName}({profileId}) sub={subId} -> {srcSizePart} {sizePart} {picPart}");
                }
            }
            catch (Exception ex)
            {
                WriteLineLocked($"VID screen={profileName}({profileId}) sub={subId} -> EX {FormatException(ex)}");
            }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        private static string ReadCurrentSourcePart(ISourceControl sc)
        {
            try
            {
                Source src = Source.Undefined;
                int ret = sc.GetCurrentSourceInfo(ref src);
                string name = Enum.IsDefined(typeof(Source), src) ? src.ToString() : "UNKNOWN";
                return $"source={(int)src}({name})({ret})";
            }
            catch (Exception ex)
            {
                return $"source=EX({ex.GetType().Name}:{OneLine(ex.Message)})";
            }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        private static string ReadSourceStatePart(ISourceControl sc)
        {
            try
            {
                SourceState st = SourceState.None;
                int ret = sc.GetSourceState(ref st);
                string name = Enum.IsDefined(typeof(SourceState), st) ? st.ToString() : "UNKNOWN";
                return $"state={(int)st}({name})({ret})";
            }
            catch (Exception ex)
            {
                return $"state=EX({ex.GetType().Name}:{OneLine(ex.Message)})";
            }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        private static string ReadSrcSizePart(IVideoControl vc)
        {
            try
            {
                int sx = 0, sy = 0, sh = 0, sw = 0;
                int ret = vc.GetSRCSize(ref sx, ref sy, ref sh, ref sw);
                return $"src={sx},{sy},{sw}x{sh}({ret})";
            }
            catch (Exception ex)
            {
                return $"src=EX({ex.GetType().Name}:{OneLine(ex.Message)})";
            }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        private static string ReadSizePart(IVideoControl vc)
        {
            try
            {
                int x = 0, y = 0, h = 0, w = 0;
                int ret = vc.GetSize(ref x, ref y, ref h, ref w);
                return $"size={x},{y},{w}x{h}({ret})";
            }
            catch (Exception ex)
            {
                return $"size=EX({ex.GetType().Name}:{OneLine(ex.Message)})";
            }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        private static string ReadPictureSizePart(IVideoControl vc)
        {
            try
            {
                PictureSizeType picSize = (PictureSizeType)(-1);
                int ret = vc.GetPictureSize(ref picSize);
                string name = Enum.IsDefined(typeof(PictureSizeType), picSize)
                    ? picSize.ToString()
                    : "UNKNOWN";
                return $"picSize={(int)picSize}({name})({ret})";
            }
            catch (Exception ex)
            {
                return $"picSize=EX({ex.GetType().Name}:{OneLine(ex.Message)})";
            }
        }

        // Kept strictly out of Main/RunPoll via NoInlining so Tizen.TV.Multiview is resolved
        // independently of TVService; Cynara check runs in MultiviewAPI static ctor.
        [MethodImpl(MethodImplOptions.NoInlining)]
        private static void PollMultiviewApi()
        {
            IntPtr handle = IntPtr.Zero;
            try
            {
                handle = MultiviewAPI.Create(MultiviewProbeAppId);
                WriteLineLocked($"MVAPI create appId={MultiviewProbeAppId} handle=0x{handle.ToInt64():X} valid={handle != IntPtr.Zero}");
                if (handle == IntPtr.Zero)
                {
                    return;
                }

                try
                {
                    int ret = MultiviewAPI.GetMode(handle, out MultiviewMode mvMode);
                    string modeName = Enum.IsDefined(typeof(MultiviewMode), mvMode) ? mvMode.ToString() : "UNKNOWN";
                    WriteLineLocked($"MVAPI GetMode ret={ret} mode={(int)mvMode}({modeName})");
                }
                catch (Exception ex)
                {
                    WriteLineLocked($"MVAPI_EX GetMode -> EX {FormatException(ex)}");
                }

                string curLayoutId = null;
                try
                {
                    int ret = MultiviewAPI.GetCurrentLayoutId(handle, out curLayoutId);
                    WriteLineLocked($"MVAPI GetCurrentLayoutId ret={ret} layout={FormatStr(curLayoutId)}");
                }
                catch (Exception ex)
                {
                    WriteLineLocked($"MVAPI_EX GetCurrentLayoutId -> EX {FormatException(ex)}");
                }

                try
                {
                    int ret = MultiviewAPI.GetNextLayoutId(handle, out string nextLayoutId);
                    WriteLineLocked($"MVAPI GetNextLayoutId ret={ret} layout={FormatStr(nextLayoutId)}");
                }
                catch (Exception ex)
                {
                    WriteLineLocked($"MVAPI_EX GetNextLayoutId -> EX {FormatException(ex)}");
                }

                try
                {
                    int ret = MultiviewAPI.GetFocusedAppid(handle, out string focusedAppId);
                    WriteLineLocked($"MVAPI GetFocusedAppid ret={ret} appid={FormatStr(focusedAppId)}");
                }
                catch (Exception ex)
                {
                    WriteLineLocked($"MVAPI_EX GetFocusedAppid -> EX {FormatException(ex)}");
                }

                try
                {
                    string queryLayout = curLayoutId ?? string.Empty;
                    int ret = MultiviewAPI.IsLayoutControlMode(handle, queryLayout, out bool isCtrl);
                    WriteLineLocked($"MVAPI IsLayoutControlMode ret={ret} layout={FormatStr(queryLayout)} isControl={isCtrl}");
                }
                catch (Exception ex)
                {
                    WriteLineLocked($"MVAPI_EX IsLayoutControlMode -> EX {FormatException(ex)}");
                }
            }
            catch (Exception ex)
            {
                WriteLineLocked($"MVAPI_EX Create -> EX {FormatException(ex)}");
            }
            finally
            {
                if (handle != IntPtr.Zero)
                {
                    try
                    {
                        MultiviewAPI.Destroy(handle);
                        WriteLineLocked($"MVAPI Destroy handle=0x{handle.ToInt64():X} ok=True");
                    }
                    catch (Exception ex)
                    {
                        WriteLineLocked($"MVAPI_EX Destroy -> EX {FormatException(ex)}");
                    }
                }
            }
        }

        private static void RunListen(int secs)
        {
            try
            {
                RunListenTvs(secs);
            }
            catch (Exception ex)
            {
                WriteLineLocked($"SUB_EX init -> EX {FormatException(ex)}");
                WriteLineLocked($"LISTEN_UNSUPPORTED reason=init_exception type={ex.GetType().Name}");
            }
        }

        // Kept strictly out of Main/RunListen via NoInlining so PROBE_START always prints before
        // the JIT resolves TVService types, and host runs catch assembly load failure cleanly.
        [MethodImpl(MethodImplOptions.NoInlining)]
        private static void RunListenTvs(int secs)
        {
            Volatile.Write(ref _callbackCount, 0);
            _listenWatch = Stopwatch.StartNew();

            SignalCallbackObject cb = OnSignalReceived;
            _rootedCallback = cb;

            ISignalSubscriber sub;
            try
            {
                TVServiceAPI api = TVServiceAPI.Instance();
                sub = api.CreateSignalSubscriber(cb);
                _rootedSubscriber = sub;
            }
            catch (Exception ex)
            {
                WriteLineLocked($"SUB_EX create -> EX {FormatException(ex)}");
                WriteLineLocked($"LISTEN_UNSUPPORTED reason=create_subscriber_ex type={ex.GetType().Name}");
                return;
            }

            if (sub == null)
            {
                WriteLineLocked("LISTEN_UNSUPPORTED reason=subscriber_null");
                return;
            }

            var subscribed = new List<(ushort SubId, SignalType Type)>();
            try
            {
                for (int sIdx = 0; sIdx < ListenMainSubs.Length; sIdx++)
                {
                    ushort subId = ListenMainSubs[sIdx];
                    for (int tIdx = 0; tIdx < ListenSignalIds.Length; tIdx++)
                    {
                        SignalType sigType = (SignalType)ListenSignalIds[tIdx];
                        string sigName = Enum.IsDefined(typeof(SignalType), sigType)
                            ? sigType.ToString()
                            : "UNKNOWN";
                        string tag = $"Main:{subId}:{(int)sigType}";
                        try
                        {
                            int ret = sub.Subscribe(sigType, tag, Profile.Main, subId);
                            if (ret > 0)
                            {
                                subscribed.Add((subId, sigType));
                                WriteLineLocked($"SUB_OK sub={subId} type={(int)sigType}({sigName}) ret={ret}");
                            }
                            else
                            {
                                WriteLineLocked($"SUB_EX sub={subId} type={(int)sigType}({sigName}) ret={ret} reason=subscribe_returned_nonpositive");
                            }
                        }
                        catch (Exception ex)
                        {
                            WriteLineLocked($"SUB_EX sub={subId} type={(int)sigType}({sigName}) -> EX {FormatException(ex)}");
                        }
                    }
                }

                if (subscribed.Count == 0)
                {
                    WriteLineLocked($"LISTEN_UNSUPPORTED reason=zero_subscriptions attempted={ListenMainSubs.Length * ListenSignalIds.Length}");
                    return;
                }

                _listenWatch.Restart();
                WriteLineLocked($"LISTEN_READY subs={subscribed.Count} secs={secs}");

                long targetMs = (long)secs * 1000L;
                while (_listenWatch.ElapsedMilliseconds < targetMs)
                {
                    long remaining = targetMs - _listenWatch.ElapsedMilliseconds;
                    int slice = remaining > 250 ? 250 : (remaining > 0 ? (int)remaining : 1);
                    Thread.Sleep(slice);
                }
            }
            finally
            {
                int unsubOk = 0;
                int unsubZero = 0;
                int unsubEx = 0;

                for (int i = 0; i < subscribed.Count; i++)
                {
                    var item = subscribed[i];
                    try
                    {
                        int ret = sub.Unsubscribe(item.Type, Profile.Main, item.SubId);
                        if (ret > 0)
                        {
                            unsubOk++;
                        }
                        else
                        {
                            unsubZero++;
                        }
                    }
                    catch (Exception ex)
                    {
                        unsubEx++;
                        string sigName = Enum.IsDefined(typeof(SignalType), item.Type)
                            ? item.Type.ToString()
                            : "UNKNOWN";
                        WriteLineLocked($"UNSUB_EX sub={item.SubId} type={(int)item.Type}({sigName}) -> EX {FormatException(ex)}");
                    }
                }

                // Note: ISignalSubscriber does not implement IDisposable and concrete SignalSubscriber.Dispose()
                // throws NotImplementedException() in pinned TVService.dll (SignalSubscriber.cs:225-228).
                GC.KeepAlive(cb);
                GC.KeepAlive(sub);
                _rootedSubscriber = null;
                _rootedCallback = null;

                long elapsed = _listenWatch != null ? _listenWatch.ElapsedMilliseconds : 0;
                WriteLineLocked($"UNSUB_SUMMARY ok={unsubOk} zero={unsubZero} ex={unsubEx}");
                WriteLineLocked($"LISTEN_SUMMARY callbacks={Volatile.Read(ref _callbackCount)} elapsed_ms={elapsed}");
            }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        private static int OnSignalReceived(
            SignalType type,
            Profile profile,
            ushort screenid,
            SignalData signaldata,
            object userdata)
        {
            try
            {
                long elapsedMs = _listenWatch != null ? _listenWatch.ElapsedMilliseconds : -1;
                int seq = Interlocked.Increment(ref _callbackCount);
                string typeName = Enum.IsDefined(typeof(SignalType), type) ? type.ToString() : "UNKNOWN";
                string profName = Enum.IsDefined(typeof(Profile), profile) ? profile.ToString() : "UNKNOWN";
                string dataStr = FormatSignalData(signaldata);
                string tag = userdata == null ? "null" : OneLine(userdata.ToString());
                WriteLineLocked(
                    $"SIGNAL seq={seq} elapsed_ms={elapsedMs} type={(int)type}({typeName}) " +
                    $"profile={(int)profile}({profName}) screen={screenid} {dataStr} userdata={tag}");
            }
            catch (Exception ex)
            {
                WriteLineLocked($"SIGNAL_CB_EX -> EX {FormatException(ex)}");
            }
            return 0;
        }

        private static unsafe string FormatSignalData(SignalData sd)
        {
            return
                $"ll=0x{sd.ll:X16}({sd.ll}) " +
                $"l=[{sd.l[0]},{sd.l[1]}] " +
                $"s=[{sd.s[0]},{sd.s[1]},{sd.s[2]},{sd.s[3]}] " +
                $"c=[{sd.c[0]},{sd.c[1]},{sd.c[2]},{sd.c[3]},{sd.c[4]},{sd.c[5]},{sd.c[6]},{sd.c[7]}]";
        }

        private static void WriteLineLocked(string line)
        {
            lock (ConsoleLock)
            {
                Console.WriteLine(line);
                Console.Out.Flush();
            }
        }

        private static string FormatStr(string s)
        {
            if (s == null)
            {
                return "<null>";
            }
            string cleaned = OneLine(s);
            return cleaned.Length == 0 ? "<empty>" : cleaned;
        }

        private static string ReadTrimmedOrPlaceholder(string path)
        {
            try
            {
                if (!File.Exists(path))
                {
                    return "none";
                }
                string text = File.ReadAllText(path).Replace('\0', ' ').Replace('\r', ' ').Replace('\n', ' ').Trim();
                return string.IsNullOrEmpty(text) ? "empty" : text;
            }
            catch (Exception ex)
            {
                return $"err:{ex.GetType().Name}";
            }
        }

        private static string FormatException(Exception ex)
        {
            string result = $"{ex.GetType().Name}: {OneLine(ex.Message)}";
            Exception cur = ex.InnerException;
            int depth = 0;
            while (cur != null && depth < 4)
            {
                result += $" | inner={cur.GetType().Name}: {OneLine(cur.Message)}";
                cur = cur.InnerException;
                depth++;
            }
            return result;
        }

        private static string OneLine(string s)
        {
            if (string.IsNullOrEmpty(s))
            {
                return string.Empty;
            }
            return s.Replace('\r', ' ').Replace('\n', ' ').Trim();
        }
    }
}
