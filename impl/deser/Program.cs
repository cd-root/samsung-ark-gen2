// Offline System.Text.Json deserialize check replicating the monitor's exact call:
//   JsonSerializer.Deserialize<Dictionary<string, MVLayoutStyleJson>>(json, JsonUtil.serializerOptions)
// (MVLayoutDataManager.LoadEachMVLayout). Types copied from decompiled MSView +
// Tizen.TV.FLUX.Component (ilspy of the pulled device DLL, full FluxLayoutParam
// surface incl. LayoutItemParam base). Options are JsonUtil.serializerOptions
// verbatim (incl. StringToBooleanConverter). Beyond deserializing, this ASSERTS
// the typed object graph for L_Screen2_DEFAULT_LL when --expect-stacked or
// --expect-stock is passed for a file: exact geometry, non-null LayoutParam
// recursively, enum values. Serializer: net8.0 System.Text.Json 8 (device app
// targets net6.0; no observed behaviour depends on the major version).
// Usage: DeserCheck [--expect-stacked|--expect-stock] <file.json> [more.json ...]
// Exit 0 = all deserialize + assertions clean.
using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace Tizen.TV.FLUX.Component
{
    public enum LayoutTypes { FlexV, FlexH, Linear, Frame, Table, Box, None }
    public enum Aligns { none, TopLeft, TopCenter, TopRight, CenterLeft, Center, CenterRight, BottomLeft, BottomCenter, BottomRight }
    public enum RearrangeRules { On, Off }
    public enum MarginAreaPolicy { Disable, EnableAll, EnableRight, EnableLeft }
    public enum ResizePolicyTypes { None, Fixed, Reserved, Shared, MatchParent, Wrap }
    public enum OmissionRules { Off, On }

    public class Padding
    {
        // Real setters clamp negatives to 0 (ilspy of device FLUX dll).
        private int _left, _right, _top, _bottom, _all;
        public int Left { get => _left; set => _left = value < 0 ? 0 : value; }
        public int Right { get => _right; set => _right = value < 0 ? 0 : value; }
        public int Top { get => _top; set => _top = value < 0 ? 0 : value; }
        public int Bottom { get => _bottom; set => _bottom = value < 0 ? 0 : value; }
        public int All { get => _all; set => _all = value < 0 ? 0 : value; }
    }
    public class TableLayoutInfo
    {
        public int ColumnCount { get; set; }
        public int RowCount { get; set; }
    }
    public class TableLayoutItemInfo
    {
        public int ColumnIndex { get; set; }
        public int RowIndex { get; set; }
        public int ColumnSpan { get; set; }
        public int RowSpan { get; set; }
    }
    // Real base chain: FluxLayoutParam : LayoutItemParam : LayoutParam.
    // Flattened here to the settable JSON surface observed via ilspy.
    public class FluxLayoutParam
    {
        [JsonConverter(typeof(JsonStringEnumConverter))]
        public Aligns Align { get; set; }
        // Field defaults mirror the real FluxLayoutParam (itemGap=1, padding=new Padding()).
        public int ItemGap { get; set; } = 1;
        public int? RearrangeGap { get; set; }
        public Padding Padding { get; set; } = new Padding();
        public RearrangeRules Rearrange { get; set; }
        public MarginAreaPolicy MarginAreaPolicy { get; set; }
        public int Col { get; set; }
        public int Row { get; set; }
        public bool EnableRTL { get; set; } = true;
        public TableLayoutInfo TableLayoutInfo { get; set; } = new TableLayoutInfo();
        // LayoutItemParam (base) surface; defaults from ilspy field initializers:
        public ResizePolicyTypes WidthResizePolicy { get; set; } = ResizePolicyTypes.Reserved;
        public ResizePolicyTypes HeightResizePolicy { get; set; } = ResizePolicyTypes.Reserved;
        public OmissionRules Omission { get; set; }
        public int Weight { get; set; } = 1;
        private int _priority = 1;
        public int Priority
        {
            get => _priority;
            set
            {
                if (value > 100) throw new ArgumentOutOfRangeException("Priority value should not be greater than MAX_PRIORITY_VALUE(100)");
                _priority = value;
            }
        }
        public bool ExpandWidthToUIArea { get; set; }
        public bool EnableGetHeightByWidth { get; set; }
        public TableLayoutItemInfo TableLayoutItemInfo { get; set; }
        public Aligns ItemAlign { get; set; } = Aligns.TopLeft;
    }
}

namespace MSView.Models.MVLayout
{
    using Tizen.TV.FLUX.Component;

    public enum DeviceRotationType { Invalid, Landscape, Portrait }
    public enum ScreenType { Invalid, Screen1, Screen2, Screen3, Screen4, Screen5 }
    public enum ScreenInfo { Invalid, ScreenInfo1, ScreenInfo2, ScreenInfo3, ScreenInfo4, ScreenInfo5 }
    public enum LayoutSizeType { Invalid, DEFAULT, LS, SL, EVEN, ONEBIG, DEFAULT_REVERSE, EVEN_REVERSE, ONEBIG_REVERSE }
    public enum ScreenRotationType { Invalid, Landscape, Portrait }
    public enum ScreenSizeType { Invalid, Small, MediumSmall, Medium, MediumLarge, Large }
    public enum LayoutChangeAction
    {
        Invalid, Device_Rotate, Screen_Switch, Column_Switch,
        Screen1_ToSmall, Screen1_ToMediumSmall, Screen1_ToMedium, Screen1_ToMediumLarge, Screen1_ToLarge,
        Screen2_ToSmall, Screen2_ToMediumSmall, Screen2_ToMedium, Screen2_ToMediumLarge, Screen2_ToLarge,
        Screen3_ToSmall, Screen3_ToMediumSmall, Screen3_ToMedium, Screen3_ToMediumLarge, Screen3_ToLarge,
        Screen4_ToSmall, Screen4_ToMediumSmall, Screen4_ToMedium, Screen4_ToMediumLarge, Screen4_ToLarge,
        Screen5_ToSmall, Screen5_ToMediumSmall, Screen5_ToMedium, Screen5_ToMediumLarge, Screen5_ToLarge,
        Screen1_Rotate, Screen2_Rotate, Screen3_Rotate, Screen4_Rotate, Screen5_Rotate,
        Screen1_Switch, Screen2_Switch, Screen3_Switch, Screen4_Switch, Screen5_Switch,
        ToEven, Screen1_ToPIP, Screen2_ToPIP,
        Screen1_ToControl, Screen2_ToControl, Screen3_ToControl, Screen4_ToControl, Screen5_ToControl,
        LandScapeScreen_Add, PortraitScreen_Add,
        Screen1_Remove, Screen2_Remove, Screen3_Remove, Screen4_Remove, Screen5_Remove,
        Right, Left, Up, Down, Return, TopLeft, TopRight, BottomLeft, BottomRight,
        ToTop, ToMiddle, ToBottom, ToPAP,
        Screen1_ToTop, Screen2_ToTop, Screen3_ToTop, Screen1_ToBottom, Screen2_ToBottom, Screen3_ToBottom,
        MAX, ToSingleView
    }

    public class MVLayoutJson
    {
        [JsonPropertyName("W")] public int Width { get; set; }
        [JsonPropertyName("H")] public int Height { get; set; }
        [JsonPropertyName("MiniMap_W")] public int MM_Width { get; set; }
        [JsonPropertyName("MiniMap_H")] public int MM_Height { get; set; }
        public string Name { get; set; }
        public string ThemeBackgroundColorChip { get; set; }
        public LayoutTypes LayoutTypes { get; set; }
        public int MinWidth { get; set; }
        public FluxLayoutParam LayoutParam { get; set; }
        public List<MVLayoutJson> Layout { get; set; }
        public string Screen { get; set; }
    }

    public class MVScreenInfoPositionJson
    {
        [JsonPropertyName("x")] public float X { get; set; }
        [JsonPropertyName("y")] public float Y { get; set; }
    }
    public class MVScreenInfoSizeJson
    {
        [JsonPropertyName("w")] public float Width { get; set; }
        [JsonPropertyName("h")] public float Height { get; set; }
    }
    public class MVScreenInfoJson
    {
        public ScreenRotationType ScreenRotationType { get; set; }
        public ScreenSizeType ScreenSizeType { get; set; }
        public MVScreenInfoPositionJson position { get; set; }
        public MVScreenInfoSizeJson size { get; set; }
    }

    public class MVLayoutStyleJson
    {
        public int Index { get; set; }
        public string LayoutID { get; set; }
        public string LegacyStyle { get; set; }
        public DeviceRotationType RotationType { get; set; }
        public ScreenType ScreenCount { get; set; }
        public ScreenInfo UltraWideScreen { get; set; }
        public LayoutSizeType LayoutSizeType { get; set; }
        public MVLayoutJson Layout { get; set; }
        public Dictionary<ScreenInfo, MVScreenInfoJson> ScreenInfo { get; set; }
        public Dictionary<LayoutChangeAction, string> ActionMap { get; set; }
    }
}

public class StringToBooleanConverter : JsonConverter<bool>
{
    public override bool Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options)
    {
        switch (reader.TokenType)
        {
            case JsonTokenType.True: return true;
            case JsonTokenType.False: return false;
            case JsonTokenType.String:
                string s = reader.GetString();
                if (s == "true") return true;
                if (s == "false") return false;
                throw new JsonException();
            default: throw new JsonException();
        }
    }
    public override void Write(Utf8JsonWriter writer, bool value, JsonSerializerOptions options)
        => writer.WriteBooleanValue(value);
}

public static class Program
{
    private static readonly JsonSerializerOptions Opts = new JsonSerializerOptions
    {
        NumberHandling = JsonNumberHandling.AllowReadingFromString,
        PropertyNameCaseInsensitive = true,
        Converters = { new JsonStringEnumConverter(), new StringToBooleanConverter() }
    };

    private static void Assert(bool cond, string what)
    {
        if (!cond) throw new Exception("ASSERT " + what);
    }

    private static void AssertParamsNonNull(MSView.Models.MVLayout.MVLayoutJson n, string path)
    {
        if (n == null) return;
        Assert(n.LayoutParam != null, path + ".LayoutParam null");
        Assert(n.LayoutParam.Padding != null, path + ".LayoutParam.Padding null");
        if (n.Layout != null)
            for (int i = 0; i < n.Layout.Count; i++)
                AssertParamsNonNull(n.Layout[i], path + ".Layout[" + i + "]");
    }

    private static void AssertEntry(MSView.Models.MVLayout.MVLayoutStyleJson e, bool stacked)
    {
        var L = e.Layout;
        Assert(L != null, "Layout null");
        Assert(L.LayoutTypes == (stacked ? Tizen.TV.FLUX.Component.LayoutTypes.FlexV : Tizen.TV.FLUX.Component.LayoutTypes.FlexH), "root LayoutTypes");
        Assert(L.Width == 240 && L.Height == 135, "root 240x135");
        AssertParamsNonNull(L, "Layout");
        Assert(L.Layout != null && L.Layout.Count == 2, "children=2");
        var expW = stacked ? 240 : 120;
        Assert(L.Layout[0].Width == expW && L.Layout[0].Height == 68 && L.Layout[0].Screen == "ScreenInfo1", "child1 geometry");
        Assert(L.Layout[1].Width == expW && L.Layout[1].Height == (stacked ? 67 : 68) && L.Layout[1].Screen == "ScreenInfo2", "child2 geometry");
        Assert(e.ScreenInfo != null && e.ScreenInfo.Count == 2, "ScreenInfo=2");
        var s1 = e.ScreenInfo[MSView.Models.MVLayout.ScreenInfo.ScreenInfo1];
        var s2 = e.ScreenInfo[MSView.Models.MVLayout.ScreenInfo.ScreenInfo2];
        Assert(s1.size != null && s1.size.Width == expW && s1.size.Height == 68, "s1 size");
        Assert(s2.size != null && s2.size.Width == expW && s2.size.Height == (stacked ? 67 : 68), "s2 size");
        if (stacked)
        {
            Assert(s1.position.X == 0 && s1.position.Y == 0, "s1 position 0,0");
            Assert(s2.position.X == 0 && s2.position.Y == 68, "s2 position 0,68");
        }
        Assert(s1.ScreenSizeType == MSView.Models.MVLayout.ScreenSizeType.Medium, "s1 Medium");
        Assert(s2.ScreenSizeType == MSView.Models.MVLayout.ScreenSizeType.Medium, "s2 Medium");
        Assert(e.ActionMap != null && e.ActionMap.Count == 16, "ActionMap=16");
        Assert(e.ActionMap.ContainsKey(MSView.Models.MVLayout.LayoutChangeAction.Screen1_ToControl), "ToControl1");
        Assert(e.ActionMap.ContainsKey(MSView.Models.MVLayout.LayoutChangeAction.Screen2_ToControl), "ToControl2");
        Assert(e.RotationType == MSView.Models.MVLayout.DeviceRotationType.Landscape, "Landscape");
        Assert(e.ScreenCount == MSView.Models.MVLayout.ScreenType.Screen2, "Screen2");
    }

    public static int Main(string[] args)
    {
        var files = new List<string>();
        string expect = null;
        foreach (var a in args)
        {
            if (a == "--expect-stacked") expect = "stacked";
            else if (a == "--expect-stock") expect = "stock";
            else if (a.StartsWith("--")) { Console.Error.WriteLine("unknown option " + a); return 2; }
            else files.Add(a);
        }
        if (files.Count == 0) { Console.Error.WriteLine("usage: DeserCheck [--expect-stacked|--expect-stock] <file.json> ..."); return 2; }
        int rc = 0;
        foreach (var path in files)
        {
            try
            {
                string json = File.ReadAllText(path);
                var dict = JsonSerializer.Deserialize<Dictionary<string, MSView.Models.MVLayout.MVLayoutStyleJson>>(json, Opts);
                if (dict == null) { Console.WriteLine($"FAIL {path}: null dictionary"); rc = 1; continue; }
                foreach (var kv in dict)
                    Assert(kv.Value != null, "entry " + kv.Key + " null");
                Console.WriteLine($"OK {path}: {dict.Count} layouts");
                if (dict.TryGetValue("L_Screen2_DEFAULT_LL", out var e))
                {
                    Console.WriteLine($"  L_Screen2_DEFAULT_LL: LayoutTypes={e.Layout?.LayoutTypes} W={e.Layout?.Width} H={e.Layout?.Height} " +
                        $"children={e.Layout?.Layout?.Count} ScreenInfo={e.ScreenInfo?.Count} ActionMap={e.ActionMap?.Count}");
                    if (e.Layout?.Layout != null)
                        foreach (var c in e.Layout.Layout)
                            Console.WriteLine($"    child Screen={c.Screen} {c.Width}x{c.Height}");
                    if (expect != null)
                    {
                        AssertEntry(e, expect == "stacked");
                        Console.WriteLine($"  ASSERTS PASSED (expect-{expect})");
                    }
                }
                else if (expect != null)
                {
                    Console.WriteLine($"FAIL {path}: L_Screen2_DEFAULT_LL missing under --expect-{expect}");
                    rc = 1;
                }
            }
            catch (Exception ex)
            {
                Console.WriteLine($"FAIL {path}: {ex.GetType().Name}: {ex.Message}");
                rc = 1;
            }
        }
        return rc;
    }
}
