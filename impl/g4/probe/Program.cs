using System;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.Loader;
using System.Threading;
using Tizen.TV.Broadcast.TVService;
using Tizen.TV.Broadcast.TVService.API.Interface;
using Tizen.TV.Broadcast.TVService.Types;

namespace TvsProbe
{
    internal static class Program
    {
        private const string DefaultFrameworkDir = "/usr/share/dotnet.tizen/framework";

        // Bounded candidate handles evidenced from decompiled MSView (MVConfig.TvViewerList
        // 0..4, ExtSourceInfoHandler Profile.Main + index), ScreenOnScreen (SubType 1..4),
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

        private static string _frameworkDir = DefaultFrameworkDir;

        public static int Main(string[] args)
        {
            string mode = args.Length == 0 ? "get" : args[0];
            int cropDstW = 0;
            int cropDstH = 0;

            // Strict CLI validation BEFORE registering assembly resolver or touching TVService.
            if (mode == "get" || mode == "get2" || mode == "revert")
            {
                if (args.Length > 1)
                {
                    PrintUsage();
                    return 2;
                }
            }
            else if (mode == "crop")
            {
                if (args.Length != 3)
                {
                    Console.WriteLine("CROP_REJECTED reason=arity allowed=3840x1080|1920x540");
                    PrintUsage();
                    return 2;
                }

                if (!int.TryParse(args[1], NumberStyles.Integer, CultureInfo.InvariantCulture, out cropDstW)
                    || !int.TryParse(args[2], NumberStyles.Integer, CultureInfo.InvariantCulture, out cropDstH)
                    || !IsAllowedCropDst(cropDstW, cropDstH))
                {
                    Console.WriteLine(
                        $"CROP_REJECTED dst={OneLine(args[1])}x{OneLine(args[2])} allowed=3840x1080|1920x540");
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
            if (mode == "crop")
            {
                Console.WriteLine(
                    $"PROBE_START mode=crop target=Main(1) sub=1 dst=0,0,{cropDstW}x{cropDstH} pid={Environment.ProcessId} smack={smack} fwdir={_frameworkDir} fwdir_exists={Directory.Exists(_frameworkDir)}");
            }
            else if (mode == "revert")
            {
                Console.WriteLine(
                    $"PROBE_START mode=revert target=Main(1) sub=1 pid={Environment.ProcessId} smack={smack} fwdir={_frameworkDir} fwdir_exists={Directory.Exists(_frameworkDir)}");
            }
            else
            {
                Console.WriteLine(
                    $"PROBE_START mode={mode} pid={Environment.ProcessId} smack={smack} fwdir={_frameworkDir} fwdir_exists={Directory.Exists(_frameworkDir)}");
            }

            AssemblyLoadContext.Default.Resolving += ResolveFrameworkAssembly;

            if (mode == "get")
            {
                for (int i = 0; i < CandidateHandles.Length; i++)
                {
                    var h = CandidateHandles[i];
                    try
                    {
                        ProbeHandleGet(h.Name, h.ProfileId, h.SubId);
                    }
                    catch (Exception ex)
                    {
                        Console.WriteLine($"HANDLE screen={h.Name}({h.ProfileId}) sub={h.SubId} -> EX {FormatException(ex)}");
                    }
                }

                Console.WriteLine("PROBE_DONE");
                return 0;
            }

            if (mode == "get2")
            {
                for (int i = 0; i < CandidateHandles.Length; i++)
                {
                    var h = CandidateHandles[i];
                    try
                    {
                        ProbeHandleGet2(h.Name, h.ProfileId, h.SubId);
                    }
                    catch (Exception ex)
                    {
                        Console.WriteLine($"HANDLE2 screen={h.Name}({h.ProfileId}) sub={h.SubId} -> EX {FormatException(ex)}");
                    }
                }

                Console.WriteLine("PROBE_DONE");
                return 0;
            }

            if (mode == "crop")
            {
                try
                {
                    bool ok = RunCropSub1(cropDstW, cropDstH);
                    if (!ok)
                    {
                        return 3;
                    }
                }
                catch (Exception ex)
                {
                    Console.WriteLine($"CROP_EX screen=Main(1) sub=1 -> EX {FormatException(ex)}");
                    Console.WriteLine("CROP_ABORT_NO_SRC reason=tvs_exception");
                    return 3;
                }

                Console.WriteLine("PROBE_DONE");
                return 0;
            }

            // mode == "revert"
            try
            {
                bool ok = RunRevertSub1();
                if (!ok)
                {
                    return 3;
                }
            }
            catch (Exception ex)
            {
                Console.WriteLine($"REVERT_EX screen=Main(1) sub=1 -> EX {FormatException(ex)}");
                Console.WriteLine("REVERT_ABORT reason=tvs_exception");
                return 3;
            }

            Console.WriteLine("PROBE_DONE");
            return 0;
        }

        private static bool IsAllowedCropDst(int w, int h)
        {
            return (w == 3840 && h == 1080) || (w == 1920 && h == 540);
        }

        private static void PrintUsage()
        {
            Console.Error.WriteLine("usage: TvsProbe.dll [get | get2 | crop <3840 1080 | 1920 540> | revert]");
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
                Console.WriteLine($"RESOLVE {name.Name} -> {candidate}");
                return alc.LoadFromAssemblyPath(candidate);
            }

            if (_frameworkDir != DefaultFrameworkDir)
            {
                string fallback = Path.Combine(DefaultFrameworkDir, name.Name + ".dll");
                if (File.Exists(fallback))
                {
                    Console.WriteLine($"RESOLVE {name.Name} -> {fallback}");
                    return alc.LoadFromAssemblyPath(fallback);
                }
            }

            return null;
        }

        // Kept strictly out of Main via NoInlining so PROBE_START always prints before
        // the JIT resolves any Tizen.TV.Broadcast.TVService type references.
        [MethodImpl(MethodImplOptions.NoInlining)]
        private static void ProbeHandleGet(string profileName, int profileId, ushort subId)
        {
            TVServiceAPI api = TVServiceAPI.Instance();
            using IVideoControl vc = api.CreateVideoControl((Profile)profileId, subId);

            PictureSizeType picSize = (PictureSizeType)(-1);
            int picRet = vc.GetPictureSize(ref picSize);
            string picEnumName = Enum.IsDefined(typeof(PictureSizeType), picSize)
                ? picSize.ToString()
                : "UNKNOWN";

            string chkPart = ReadCheckPictureSize32(vc);
            string sizePart = ReadSizePart(vc);

            Console.WriteLine(
                $"HANDLE screen={profileName}({profileId}) sub={subId} -> picSize={(int)picSize} ({picEnumName}) ret={picRet} {chkPart} {sizePart}");
        }

        // Extended read-only probe (v2).
        // Note: GetScreenFitOption exists only as internal VideoControl.FunctionCode=34 in pinned
        // Tizen.TV.Broadcast.TVService.dll (c20adac8...); no managed method is exposed on IVideoControl.
        [MethodImpl(MethodImplOptions.NoInlining)]
        private static void ProbeHandleGet2(string profileName, int profileId, ushort subId)
        {
            TVServiceAPI api = TVServiceAPI.Instance();
            using IVideoControl vc = api.CreateVideoControl((Profile)profileId, subId);

            string picPart = ReadPictureSizePart(vc);
            string chkPart = ReadCheckPictureSize32(vc);
            string sizePart = ReadSizePart(vc);
            string srcPart = ReadSrcSizePart(vc, out _, out _, out _, out _, out _, out _);

            string gbZoomPart;
            try
            {
                bool avail = false;
                int gbRet = vc.IsGameBarZoomAvailable(ref avail);
                gbZoomPart = $"gbZoom={avail}({gbRet})";
            }
            catch (Exception ex)
            {
                gbZoomPart = $"gbZoom=EX({ex.GetType().Name})";
            }

            string gbSharePart;
            try
            {
                ZoomSharingAvailableType shareType = (ZoomSharingAvailableType)(-1);
                int gbsRet = vc.GetGameBarZoomSharingAvailableType(ref shareType);
                string shareName = Enum.IsDefined(typeof(ZoomSharingAvailableType), shareType)
                    ? shareType.ToString()
                    : "UNKNOWN";
                gbSharePart = $"gbShare={(int)shareType}({shareName})({gbsRet})";
            }
            catch (Exception ex)
            {
                gbSharePart = $"gbShare=EX({ex.GetType().Name})";
            }

            Console.WriteLine(
                $"HANDLE2 screen={profileName}({profileId}) sub={subId} -> {picPart} {chkPart} {sizePart} {srcPart} {gbZoomPart} {gbSharePart} screenFit=UNEXPOSED");
        }

        // Tightly scoped SetCropVideo A/B path: HARDCODED to Profile.Main (1), sub=1 ONLY.
        // Never touches sub2, never calls SetPictureSize, aborts with CROP_ABORT_NO_SRC if live GetSRCSize fails/zero.
        [MethodImpl(MethodImplOptions.NoInlining)]
        private static bool RunCropSub1(int dstW, int dstH)
        {
            if (!IsAllowedCropDst(dstW, dstH))
            {
                Console.WriteLine($"CROP_REJECTED dst={dstW}x{dstH} reason=inner_guard");
                return false;
            }

            TVServiceAPI api = TVServiceAPI.Instance();
            using IVideoControl vc = api.CreateVideoControl(Profile.Main, 1);

            string prePic = ReadPictureSizePart(vc);
            string preSize = ReadSizePart(vc);
            string preSrc = ReadSrcSizePart(vc, out bool srcCallOk, out int srcRet, out int srcX, out int srcY, out int srcW, out int srcH);

            Console.WriteLine($"PRE screen=Main(1) sub=1 -> {prePic} {preSize} {preSrc}");

            if (!srcCallOk || srcRet <= 0 || srcW <= 0 || srcH <= 0)
            {
                Console.WriteLine($"CROP_ABORT_NO_SRC ret={srcRet} src={srcX},{srcY},{srcW}x{srcH}");
                return false;
            }

            // Set RectangleInformation properties BY NAME (Type Tag order is X, Y, Height, Width;
            // ctor arg order is X, Y, Width, Height; named property setters avoid any ambiguity).
            var srcRect = new RectangleInformation
            {
                X = 0,
                Y = 0,
                Width = srcW,
                Height = srcH,
            };
            var dstRect = new RectangleInformation
            {
                X = 0,
                Y = 0,
                Width = dstW,
                Height = dstH,
            };

            int cropRet = vc.SetCropVideo(srcRect, dstRect);
            Console.WriteLine(
                $"SETCROP screen=Main(1) sub=1 src={srcRect.X},{srcRect.Y},{srcRect.Width}x{srcRect.Height} dst={dstRect.X},{dstRect.Y},{dstRect.Width}x{dstRect.Height} -> ret={cropRet}");

            Thread.Sleep(1000);

            string postSize = ReadSizePart(vc);
            string postPic = ReadPictureSizePart(vc);
            Console.WriteLine($"POST screen=Main(1) sub=1 -> {postSize} {postPic}");
            return true;
        }

        // Revert path: HARDCODED to Profile.Main (1), sub=1 ONLY. Calls SetDefaultSize() to restore ScreenState=0.
        [MethodImpl(MethodImplOptions.NoInlining)]
        private static bool RunRevertSub1()
        {
            TVServiceAPI api = TVServiceAPI.Instance();
            using IVideoControl vc = api.CreateVideoControl(Profile.Main, 1);

            int defRet = vc.SetDefaultSize();
            Console.WriteLine($"SETDEFAULT screen=Main(1) sub=1 -> ret={defRet}");

            string postSize = ReadSizePart(vc);
            string postPic = ReadPictureSizePart(vc);
            Console.WriteLine($"POST screen=Main(1) sub=1 -> {postSize} {postPic}");
            return true;
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        private static string ReadPictureSizePart(IVideoControl vc)
        {
            try
            {
                PictureSizeType picSize = (PictureSizeType)(-1);
                int picRet = vc.GetPictureSize(ref picSize);
                string picEnumName = Enum.IsDefined(typeof(PictureSizeType), picSize)
                    ? picSize.ToString()
                    : "UNKNOWN";
                return $"picSize={(int)picSize} ({picEnumName}) ret={picRet}";
            }
            catch (Exception ex)
            {
                return $"picSize=EX({ex.GetType().Name})";
            }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        private static string ReadCheckPictureSize32(IVideoControl vc)
        {
            try
            {
                bool chk32 = false;
                int chkRet = vc.CheckPictureSize(PictureSizeType.P32x9, ref chk32);
                return $"chk32={chk32}({chkRet})";
            }
            catch (Exception ex)
            {
                return $"chk32=EX({ex.GetType().Name})";
            }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        private static string ReadSizePart(IVideoControl vc)
        {
            try
            {
                int x = 0, y = 0, h = 0, w = 0;
                int szRet = vc.GetSize(ref x, ref y, ref h, ref w);
                return $"size={x},{y},{w}x{h}({szRet})";
            }
            catch (Exception ex)
            {
                return $"size=EX({ex.GetType().Name})";
            }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        private static string ReadSrcSizePart(
            IVideoControl vc,
            out bool ok,
            out int ret,
            out int x,
            out int y,
            out int w,
            out int h)
        {
            ok = false;
            ret = -1;
            x = 0;
            y = 0;
            w = 0;
            h = 0;
            try
            {
                int sx = 0, sy = 0, sh = 0, sw = 0;
                int srcRet = vc.GetSRCSize(ref sx, ref sy, ref sh, ref sw);
                ok = true;
                ret = srcRet;
                x = sx;
                y = sy;
                w = sw;
                h = sh;
                return $"src={sx},{sy},{sw}x{sh}({srcRet})";
            }
            catch (Exception ex)
            {
                return $"src=EX({ex.GetType().Name})";
            }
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
