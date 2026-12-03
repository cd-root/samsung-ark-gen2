// ArkPatch: dnlib IL tooling for the Ark G4 ratio patch (impl/g4/RATIO-PLAN.md).
// Modes:
//   dump    <dll> <out.txt>            per-method normalized-IL SHA256 (validation)
//   inspect <dll> <type-substr> [method-substr]   human-readable IL listing
//   noop    <in.dll> <out.dll>         behaviour-neutral marker build (Phase 2)
//   ratio   <in.dll> <out.dll>         32_9 build (Phase 3)
// dnlib resave strips the ReadyToRun ManagedNativeHeader module-wide: output is
// pure IL. MetadataFlags.PreserveAll keeps original tokens/rids where feasible.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using dnlib.DotNet;
using dnlib.DotNet.Emit;
using dnlib.DotNet.MD;
using dnlib.DotNet.Writer;
using dnlib.PE;

internal static class Program
{
    private const string MarkerPath = "/run/user/5001/ark-g4-marker.log";
    private const string StackedLayoutName = "L_Screen2_DEFAULT_LL";

    private const uint TokenS1 = 0x0600103Bu; // AppLauncher::GetScreenRatioValue
    private const uint TokenS2 = 0x06001035u; // AppLauncher::LaunchTVViewerAppWithSourceInfo
    private const uint TokenS5 = 0x06001036u; // AppLauncher::LaunchTVViewerAppWithSource
    private const uint TokenGetNextMVState = 0x06000AE4u;
    private const uint TokenGetCurMVState = 0x06000AE7u;
    private const uint TokenGetLayoutData = 0x06000679u;

    private static int Main(string[] args)
    {
        if (args.Length < 3 && !(args.Length == 3 || (args.Length >= 3 && args[0] == "inspect")))
        {
            Console.Error.WriteLine("usage: ArkPatch <dump|inspect|noop|ratio> ...");
            return 2;
        }
        try
        {
            switch (args[0])
            {
                case "dump":
                    if (args.Length != 3) { Console.Error.WriteLine("usage: ArkPatch dump <dll> <out.txt>"); return 2; }
                    return Dump(args[1], args[2]);
                case "inspect":
                    if (args.Length < 3 || args.Length > 4) { Console.Error.WriteLine("usage: ArkPatch inspect <dll> <type-substr> [method-substr]"); return 2; }
                    return Inspect(args[1], args[2], args.Length > 3 ? args[3] : null);
                case "noop":
                    if (args.Length != 3) { Console.Error.WriteLine("usage: ArkPatch noop <in.dll> <out.dll>"); return 2; }
                    return Patch(args[1], args[2], noop: true);
                case "ratio":
                    if (args.Length != 3) { Console.Error.WriteLine("usage: ArkPatch ratio <in.dll> <out.dll>"); return 2; }
                    return Patch(args[1], args[2], noop: false);
                default:
                    Console.Error.WriteLine("unknown mode " + args[0]);
                    return 2;
            }
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine("FATAL: " + ex);
            return 1;
        }
    }

    // ---------------- dump / inspect ----------------

    private static string OperandRepr(Instruction ins, Dictionary<Instruction, int> index)
    {
        object op = ins.Operand;
        switch (op)
        {
            case null: return "";
            case Instruction t: return "->" + index[t];
            case Instruction[] ts: return "->[" + string.Join(",", ts.Select(t => index[t].ToString())) + "]";
            case Local l: return "local" + l.Index + ":" + l.Type.FullName;
            case Parameter p: return "param" + p.Index + ":" + p.Type.FullName;
            case IMethod m: return m.FullName;
            case IField f: return f.FullName;
            case ITypeDefOrRef tr: return tr.FullName;
            case string s: return "\"" + s + "\"";
            default: return op.ToString();
        }
    }

    private static string MethodHash(MethodDef m)
    {
        var sb = new StringBuilder();
        sb.Append("sig:").Append(m.MethodSig.ToString()).Append('\n');
        var body = m.Body;
        if (body == null) { sb.Append("nobody\n"); }
        else
        {
            sb.Append("locals:").Append(string.Join(",", body.Variables.Select(v => v.Type.FullName))).Append('\n');
            sb.Append("maxstack:").Append(body.MaxStack).Append(" initlocals:").Append(body.InitLocals).Append('\n');
            var index = new Dictionary<Instruction, int>();
            for (int i = 0; i < body.Instructions.Count; i++) index[body.Instructions[i]] = i;
            for (int i = 0; i < body.Instructions.Count; i++)
            {
                var ins = body.Instructions[i];
                sb.Append(i).Append(' ').Append(ins.OpCode.Code).Append(' ').Append(OperandRepr(ins, index)).Append('\n');
            }
            foreach (var eh in body.ExceptionHandlers)
            {
                sb.Append("eh ").Append(eh.HandlerType)
                  .Append(" try ").Append(index[eh.TryStart]).Append('-').Append(eh.TryEnd == null ? body.Instructions.Count : index[eh.TryEnd])
                  .Append(" handler ").Append(index[eh.HandlerStart]).Append('-').Append(eh.HandlerEnd == null ? body.Instructions.Count : index[eh.HandlerEnd])
                  .Append(" catch ").Append(eh.CatchType?.FullName ?? "")
                  .Append(" filter ").Append(eh.FilterStart == null ? -1 : index[eh.FilterStart]).Append('\n');
            }
        }
        using (var sha = SHA256.Create())
            return Convert.ToHexString(sha.ComputeHash(Encoding.UTF8.GetBytes(sb.ToString()))).ToLowerInvariant();
    }

    private static int Dump(string dll, string outTxt)
    {
        using var mod = ModuleDefMD.Load(dll);
        var lines = new List<string>();
        foreach (var t in mod.GetTypes())
            foreach (var m in t.Methods)
                lines.Add($"{m.MDToken.Raw:x8} {t.FullName}::{m.Name} {MethodHash(m)}");
        lines.Sort(StringComparer.Ordinal);
        File.WriteAllText(outTxt, string.Join("\n", lines) + "\n");
        Console.WriteLine($"dumped {lines.Count} methods from {dll}");
        return 0;
    }

    private static int Inspect(string dll, string typeSub, string methSub)
    {
        using var mod = ModuleDefMD.Load(dll);
        Console.WriteLine($"module: {mod.Name} corlib: {mod.CorLibTypes.AssemblyRef.FullName}");
        foreach (var ar in mod.GetAssemblyRefs()) Console.WriteLine("  ref: " + ar.FullName);
        foreach (var t in mod.GetTypes().Where(t => t.FullName.Contains(typeSub)))
        {
            Console.WriteLine($"== TYPE {t.FullName} base={t.BaseType?.FullName}");
            foreach (var f in t.Fields) Console.WriteLine($"   field {f.FieldSig.Type.FullName} {f.Name}");
            foreach (var m in t.Methods.Where(m => methSub == null || m.Name.Contains(methSub)))
            {
                Console.WriteLine($"-- METHOD {m.MDToken} {m.FullName} sig={m.MethodSig}");
                if (m.Body == null) { Console.WriteLine("   (no body)"); continue; }
                var index = new Dictionary<Instruction, int>();
                for (int i = 0; i < m.Body.Instructions.Count; i++) index[m.Body.Instructions[i]] = i;
                Console.WriteLine("   locals: " + string.Join(", ", m.Body.Variables.Select(v => v.Index + ":" + v.Type.FullName)));
                for (int i = 0; i < m.Body.Instructions.Count; i++)
                {
                    var ins = m.Body.Instructions[i];
                    Console.WriteLine($"   {i,4} {ins.OpCode,-12} {OperandRepr(ins, index)}");
                }
                foreach (var eh in m.Body.ExceptionHandlers)
                    Console.WriteLine($"   EH {eh.HandlerType} try {index[eh.TryStart]}-{(eh.TryEnd == null ? m.Body.Instructions.Count : index[eh.TryEnd])} handler {index[eh.HandlerStart]}-{(eh.HandlerEnd == null ? m.Body.Instructions.Count : index[eh.HandlerEnd])} catch {eh.CatchType?.FullName}");
            }
        }
        return 0;
    }

    // ---------------- lookup / assert / IL helpers ----------------

    private static TypeDef FindType(ModuleDefMD mod, string fullName)
    {
        var matches = mod.GetTypes().Where(t => t.FullName == fullName).ToList();
        if (matches.Count != 1)
            throw new InvalidOperationException($"Expected exactly 1 type '{fullName}', found {matches.Count}");
        return matches[0];
    }

    private static MethodDef FindMethodByTokenAndName(TypeDef type, uint token, string name, int explicitParamCount)
    {
        var m = type.Methods.FirstOrDefault(x => x.MDToken.Raw == token);
        if (m == null)
            throw new InvalidOperationException($"Method token 0x{token:x8} ({name}) not found on {type.FullName}");
        if (m.Name != name)
            throw new InvalidOperationException($"Method token 0x{token:x8} has name '{m.Name}', expected '{name}'");
        if (m.MethodSig == null || m.MethodSig.Params.Count != explicitParamCount)
            throw new InvalidOperationException($"Method {m.FullName} has {m.MethodSig?.Params.Count} params, expected {explicitParamCount}");
        if (m.Body == null)
            throw new InvalidOperationException($"Method {m.FullName} has no IL body");
        return m;
    }

    private static MethodDef FindMethodOnType(TypeDef type, string name, int explicitParamCount)
    {
        var matches = type.Methods.Where(x => x.Name == name && x.MethodSig != null && x.MethodSig.Params.Count == explicitParamCount).ToList();
        if (matches.Count != 1)
            throw new InvalidOperationException($"Expected exactly 1 method '{name}' ({explicitParamCount} params) on {type.FullName}, found {matches.Count}");
        return matches[0];
    }

    private static FieldDef FindFieldOnType(TypeDef type, string name)
    {
        var matches = type.Fields.Where(f => f.Name == name).ToList();
        if (matches.Count != 1)
            throw new InvalidOperationException($"Expected exactly 1 field '{name}' on {type.FullName}, found {matches.Count}");
        return matches[0];
    }

    private static IMethod FindCallOperand(ModuleDefMD mod, string pattern, bool exact = true)
    {
        var found = new Dictionary<string, IMethod>(StringComparer.Ordinal);
        foreach (var t in mod.GetTypes())
        {
            foreach (var m in t.Methods)
            {
                if (m.Body == null) continue;
                foreach (var ins in m.Body.Instructions)
                {
                    if (ins.Operand is IMethod im)
                    {
                        string fn = im.FullName;
                        bool match = exact ? fn == pattern : fn.Contains(pattern, StringComparison.Ordinal);
                        if (match && !found.ContainsKey(fn))
                            found[fn] = im;
                    }
                }
            }
        }
        if (found.Count == 0)
            throw new InvalidOperationException($"FindCallOperand: no instruction operand matching '{pattern}' (exact={exact})");
        if (found.Count > 1)
            throw new InvalidOperationException($"FindCallOperand: ambiguous pattern '{pattern}' matched {found.Count}: {string.Join(" | ", found.Keys)}");
        return found.Values.First();
    }

    private static IField FindFieldOperand(ModuleDefMD mod, string fullName)
    {
        foreach (var t in mod.GetTypes())
        {
            foreach (var m in t.Methods)
            {
                if (m.Body == null) continue;
                foreach (var ins in m.Body.Instructions)
                {
                    if (ins.Operand is IField fld && fld.FullName == fullName)
                        return fld;
                }
            }
        }
        throw new InvalidOperationException($"FindFieldOperand: no instruction operand matching '{fullName}'");
    }

    private static void AssertInstr(MethodDef m, int idx, Code expectedCode, string operandContains = null)
    {
        var insns = m.Body.Instructions;
        if (idx < 0 || idx >= insns.Count)
            throw new InvalidOperationException($"{m.FullName}: instruction index {idx} out of range (count={insns.Count})");
        var ins = insns[idx];
        if (ins.OpCode.Code != expectedCode)
            throw new InvalidOperationException($"{m.FullName}[{idx}]: expected {expectedCode}, got {ins.OpCode.Code} ({ins.Operand})");
        if (operandContains != null)
        {
            string repr = ins.Operand switch
            {
                IMethod im => im.FullName,
                IField f => f.FullName,
                ITypeDefOrRef tr => tr.FullName,
                Local l => $"local{l.Index}:{l.Type.FullName}",
                Parameter p => $"param{p.Index}:{p.Type.FullName}",
                null => "",
                _ => ins.Operand.ToString() ?? ""
            };
            if (!repr.Contains(operandContains, StringComparison.Ordinal))
                throw new InvalidOperationException($"{m.FullName}[{idx}]: expected operand containing '{operandContains}', got '{repr}'");
        }
    }

    private static void AssertBranchTarget(MethodDef m, int idx, int expectedTargetIdx)
    {
        var insns = m.Body.Instructions;
        if (insns[idx].Operand is not Instruction target || target != insns[expectedTargetIdx])
            throw new InvalidOperationException($"{m.FullName}[{idx}]: expected branch target ins[{expectedTargetIdx}], got {insns[idx].Operand}");
    }

    private static void RetargetReferences(CilBody body, Instruction oldTarget, Instruction newTarget)
    {
        foreach (var ins in body.Instructions)
        {
            if (ReferenceEquals(ins.Operand, oldTarget))
                ins.Operand = newTarget;
            else if (ins.Operand is Instruction[] targets)
            {
                for (int i = 0; i < targets.Length; i++)
                {
                    if (ReferenceEquals(targets[i], oldTarget))
                        targets[i] = newTarget;
                }
            }
        }
        foreach (var eh in body.ExceptionHandlers)
        {
            if (ReferenceEquals(eh.TryStart, oldTarget)) eh.TryStart = newTarget;
            if (ReferenceEquals(eh.TryEnd, oldTarget)) eh.TryEnd = newTarget;
            if (ReferenceEquals(eh.HandlerStart, oldTarget)) eh.HandlerStart = newTarget;
            if (ReferenceEquals(eh.HandlerEnd, oldTarget)) eh.HandlerEnd = newTarget;
            if (ReferenceEquals(eh.FilterStart, oldTarget)) eh.FilterStart = newTarget;
        }
    }

    private static void InsertBefore(CilBody body, Instruction anchor, IList<Instruction> toInsert, bool retargetAnchor)
    {
        if (toInsert.Count == 0) return;
        int idx = body.Instructions.IndexOf(anchor);
        if (idx < 0)
            throw new InvalidOperationException("InsertBefore: anchor instruction not found in body");
        if (retargetAnchor)
            RetargetReferences(body, anchor, toInsert[0]);
        for (int i = 0; i < toInsert.Count; i++)
            body.Instructions.Insert(idx + i, toInsert[i]);
    }

    // ---------------- structural assertions for S1 / S2 / S5 ----------------

    private static void AssertS1Structure(MethodDef s1)
    {
        if (s1.HasThis) throw new InvalidOperationException("S1 expected static");
        if (s1.Body.Instructions.Count != 57)
            throw new InvalidOperationException($"S1 expected 57 instructions, got {s1.Body.Instructions.Count}");
        if (s1.Body.Variables.Count != 6)
            throw new InvalidOperationException($"S1 expected 6 locals, got {s1.Body.Variables.Count}");
        AssertInstr(s1, 3, Code.Ldarg_1);
        AssertInstr(s1, 4, Code.Ldc_I4_1);
        AssertInstr(s1, 6, Code.Ldarg_0);
        AssertInstr(s1, 7, Code.Callvirt, "MSView.Models.Layout.MVState::IsUltraWideMode()");
        AssertInstr(s1, 27, Code.Br_S);
        AssertBranchTarget(s1, 27, 55);
        AssertInstr(s1, 52, Code.Ldstr, "16_9");
        AssertInstr(s1, 54, Code.Br_S);
        AssertBranchTarget(s1, 54, 55);
        AssertInstr(s1, 55, Code.Ldloc_S, "local4:System.String");
        AssertInstr(s1, 56, Code.Ret);
    }

    private static void AssertS2Structure(MethodDef s2)
    {
        if (!s2.HasThis) throw new InvalidOperationException("S2 expected instance method");
        if (s2.Body.Instructions.Count != 76)
            throw new InvalidOperationException($"S2 expected 76 instructions, got {s2.Body.Instructions.Count}");
        if (s2.Body.Variables.Count != 4)
            throw new InvalidOperationException($"S2 expected 4 locals, got {s2.Body.Variables.Count}");
        if (s2.Body.ExceptionHandlers.Count != 1)
            throw new InvalidOperationException($"S2 expected 1 EH, got {s2.Body.ExceptionHandlers.Count}");
        if (s2.Body.Variables[0].Type.FullName != "MSView.Controls.Common.AppLauncher/<>c__DisplayClass19_0")
            throw new InvalidOperationException($"S2 local0 unexpected type: {s2.Body.Variables[0].Type.FullName}");

        AssertInstr(s2, 15, Code.Ldloc_0);
        AssertInstr(s2, 16, Code.Ldsfld, "System.String System.String::Empty");
        AssertInstr(s2, 17, Code.Stfld, "<>c__DisplayClass19_0::ratio");
        AssertInstr(s2, 18, Code.Ldloc_0);
        AssertInstr(s2, 19, Code.Ldfld, "<>c__DisplayClass19_0::isRelaunchCase");
        AssertInstr(s2, 20, Code.Stloc_1);
        AssertInstr(s2, 21, Code.Ldloc_1);
        AssertInstr(s2, 22, Code.Brfalse_S);
        AssertBranchTarget(s2, 22, 32);
        AssertInstr(s2, 24, Code.Ldloc_0);
        AssertInstr(s2, 25, Code.Call, "VirtualScreenContext>::GetInstance()");
        AssertInstr(s2, 26, Code.Callvirt, "VirtualScreenContext::get_LaunchState()");
        AssertInstr(s2, 27, Code.Ldloc_0);
        AssertInstr(s2, 28, Code.Ldfld, "<>c__DisplayClass19_0::pos");
        AssertInstr(s2, 29, Code.Call, "AppLauncher::GetScreenRatioValue(");
        AssertInstr(s2, 30, Code.Stfld, "<>c__DisplayClass19_0::ratio");
        AssertInstr(s2, 32, Code.Ldarg_S, "param4:System.Boolean");
        AssertInstr(s2, 58, Code.Call, "MVLauncher::LaunchTVViewerAppWithSourceInfo(");

        var eh = s2.Body.ExceptionHandlers[0];
        if (eh.TryStart != s2.Body.Instructions[47])
            throw new InvalidOperationException("S2 EH TryStart is not ins[47]");
        if (eh.CatchType == null || eh.CatchType.FullName != "System.Exception")
            throw new InvalidOperationException($"S2 EH CatchType unexpected: {eh.CatchType?.FullName}");
    }

    private static void AssertS5Structure(MethodDef s5)
    {
        if (!s5.HasThis) throw new InvalidOperationException("S5 expected instance method");
        if (s5.Body.Instructions.Count != 56)
            throw new InvalidOperationException($"S5 expected 56 instructions, got {s5.Body.Instructions.Count}");
        if (s5.Body.Variables.Count != 3)
            throw new InvalidOperationException($"S5 expected 3 locals, got {s5.Body.Variables.Count}");
        if (s5.Body.ExceptionHandlers.Count != 1)
            throw new InvalidOperationException($"S5 expected 1 EH, got {s5.Body.ExceptionHandlers.Count}");

        AssertInstr(s5, 0, Code.Newobj, "<>c__DisplayClass20_0::.ctor()");
        AssertInstr(s5, 3, Code.Ldarg_1);
        AssertInstr(s5, 6, Code.Ldarg_2);
        AssertInstr(s5, 9, Code.Ldarg_3);
        AssertInstr(s5, 13, Code.Ldc_I4_1);
        AssertInstr(s5, 38, Code.Call, "MVLauncher::LaunchTVViewerAppWithSource(");
        if (s5.Body.ExceptionHandlers[0].TryStart != s5.Body.Instructions[33])
            throw new InvalidOperationException("S5 EH TryStart is not ins[33]");
    }

    // ---------------- noop mode builders ----------------

    private static MethodDef BuildMarkMethod(ModuleDefMD mod, TypeDef appLauncher, ITypeDefOrRef exceptionType)
    {
        // Reuse exact System.IO.File TypeRef already present in MSView.dll (e.g. from File.Exists)
        var fileExists = FindCallOperand(mod, "System.Boolean System.IO.File::Exists(System.String)");
        if (fileExists is not MemberRef fileExistsMr || fileExistsMr.Class is not ITypeDefOrRef fileTypeRef || fileTypeRef.FullName != "System.IO.File")
            throw new InvalidOperationException($"Unexpected System.IO.File::Exists operand: {fileExists?.GetType().Name} {fileExists?.FullName}");

        Console.WriteLine($"[noop] System.IO.File TypeRef scope = {fileTypeRef.Scope?.ToString() ?? "<null>"}");

        var appendAllTextRef = new MemberRefUser(
            mod,
            "AppendAllText",
            MethodSig.CreateStatic(mod.CorLibTypes.Void, mod.CorLibTypes.String, mod.CorLibTypes.String),
            fileTypeRef);

        var m = new MethodDefUser(
            "Mark",
            MethodSig.CreateStatic(mod.CorLibTypes.Void, mod.CorLibTypes.String),
            MethodImplAttributes.IL | MethodImplAttributes.Managed,
            MethodAttributes.Private | MethodAttributes.Static | MethodAttributes.HideBySig);
        m.ParamDefs.Add(new ParamDefUser("line", 1, (ParamAttributes)0));

        var body = new CilBody { InitLocals = true, KeepOldMaxStack = false };
        m.Body = body;

        var tryStart = OpCodes.Ldstr.ToInstruction(MarkerPath);
        var handlerStart = OpCodes.Pop.ToInstruction();
        var retIns = OpCodes.Ret.ToInstruction();

        body.Instructions.Add(tryStart);
        body.Instructions.Add(OpCodes.Ldarg_0.ToInstruction());
        body.Instructions.Add(OpCodes.Call.ToInstruction(appendAllTextRef));
        body.Instructions.Add(OpCodes.Leave_S.ToInstruction(retIns));
        body.Instructions.Add(handlerStart);
        body.Instructions.Add(OpCodes.Leave_S.ToInstruction(retIns));
        body.Instructions.Add(retIns);

        body.ExceptionHandlers.Add(new ExceptionHandler(ExceptionHandlerType.Catch)
        {
            TryStart = tryStart,
            TryEnd = handlerStart,
            HandlerStart = handlerStart,
            HandlerEnd = retIns,
            CatchType = exceptionType
        });

        body.OptimizeMacros();
        appLauncher.Methods.Add(m);
        return m;
    }

    private static MethodDef BuildMarkS1Method(
        ModuleDefMD mod,
        TypeDef appLauncher,
        MethodDef markMethod,
        TypeSig mvStateSig,
        TypeSig mvScreenPosSig,
        IField stateNameField,
        IMethod int32ToString,
        IMethod strConcat2,
        IMethod strConcat3,
        IMethod strConcat4)
    {
        var m = new MethodDefUser(
            "MarkS1",
            MethodSig.CreateStatic(mod.CorLibTypes.Void, mvStateSig, mvScreenPosSig, mod.CorLibTypes.String),
            MethodImplAttributes.IL | MethodImplAttributes.Managed,
            MethodAttributes.Private | MethodAttributes.Static | MethodAttributes.HideBySig);
        m.ParamDefs.Add(new ParamDefUser("state", 1, (ParamAttributes)0));
        m.ParamDefs.Add(new ParamDefUser("pos", 2, (ParamAttributes)0));
        m.ParamDefs.Add(new ParamDefUser("ratio", 3, (ParamAttributes)0));

        var body = new CilBody { InitLocals = true, KeepOldMaxStack = false };
        m.Body = body;

        var locName = new Local(mod.CorLibTypes.String);
        var locPosInt = new Local(mod.CorLibTypes.Int32);
        var locRatio = new Local(mod.CorLibTypes.String);
        body.Variables.Add(locName);
        body.Variables.Add(locPosInt);
        body.Variables.Add(locRatio);

        var nameNull = OpCodes.Ldstr.ToInstruction("<null>");
        var nameDone = OpCodes.Stloc.ToInstruction(locName);
        var ratioDone = OpCodes.Stloc.ToInstruction(locRatio);

        // nameStr = (state != null && state.Name != null) ? state.Name : "<null>"
        body.Instructions.Add(OpCodes.Ldarg_0.ToInstruction());
        body.Instructions.Add(OpCodes.Brfalse.ToInstruction(nameNull));
        body.Instructions.Add(OpCodes.Ldarg_0.ToInstruction());
        body.Instructions.Add(OpCodes.Ldfld.ToInstruction(stateNameField));
        body.Instructions.Add(OpCodes.Dup.ToInstruction());
        body.Instructions.Add(OpCodes.Brtrue.ToInstruction(nameDone));
        body.Instructions.Add(OpCodes.Pop.ToInstruction());
        body.Instructions.Add(nameNull);
        body.Instructions.Add(nameDone);

        // posInt = (int)pos
        body.Instructions.Add(OpCodes.Ldarg_1.ToInstruction());
        body.Instructions.Add(OpCodes.Stloc.ToInstruction(locPosInt));

        // ratioStr = ratio ?? "<null>"
        body.Instructions.Add(OpCodes.Ldarg_2.ToInstruction());
        body.Instructions.Add(OpCodes.Dup.ToInstruction());
        body.Instructions.Add(OpCodes.Brtrue.ToInstruction(ratioDone));
        body.Instructions.Add(OpCodes.Pop.ToInstruction());
        body.Instructions.Add(OpCodes.Ldstr.ToInstruction("<null>"));
        body.Instructions.Add(ratioDone);

        // Mark(Concat(Concat("S1|name=", nameStr, "|pos=", posInt.ToString()), Concat("|ratio=", ratioStr, "\n")))
        body.Instructions.Add(OpCodes.Ldstr.ToInstruction("S1|name="));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locName));
        body.Instructions.Add(OpCodes.Ldstr.ToInstruction("|pos="));
        body.Instructions.Add(OpCodes.Ldloca.ToInstruction(locPosInt));
        body.Instructions.Add(OpCodes.Call.ToInstruction(int32ToString));
        body.Instructions.Add(OpCodes.Call.ToInstruction(strConcat4));
        body.Instructions.Add(OpCodes.Ldstr.ToInstruction("|ratio="));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locRatio));
        body.Instructions.Add(OpCodes.Ldstr.ToInstruction("\n"));
        body.Instructions.Add(OpCodes.Call.ToInstruction(strConcat3));
        body.Instructions.Add(OpCodes.Call.ToInstruction(strConcat2));
        body.Instructions.Add(OpCodes.Call.ToInstruction(markMethod));
        body.Instructions.Add(OpCodes.Ret.ToInstruction());

        body.OptimizeMacros();
        appLauncher.Methods.Add(m);
        return m;
    }

    private static MethodDef BuildMarkS2Method(
        ModuleDefMD mod,
        TypeDef appLauncher,
        MethodDef markMethod,
        TypeSig mvScreenPosSig,
        IMethod int32ToString,
        IMethod strConcat3,
        IMethod strConcat4)
    {
        var m = new MethodDefUser(
            "MarkS2",
            MethodSig.CreateStatic(mod.CorLibTypes.Void, mvScreenPosSig, mod.CorLibTypes.Boolean, mod.CorLibTypes.Boolean, mod.CorLibTypes.String),
            MethodImplAttributes.IL | MethodImplAttributes.Managed,
            MethodAttributes.Private | MethodAttributes.Static | MethodAttributes.HideBySig);
        m.ParamDefs.Add(new ParamDefUser("pos", 1, (ParamAttributes)0));
        m.ParamDefs.Add(new ParamDefUser("isAsync", 2, (ParamAttributes)0));
        m.ParamDefs.Add(new ParamDefUser("isRelaunchCase", 3, (ParamAttributes)0));
        m.ParamDefs.Add(new ParamDefUser("ratio", 4, (ParamAttributes)0));

        var body = new CilBody { InitLocals = true, KeepOldMaxStack = false };
        m.Body = body;

        var locPosInt = new Local(mod.CorLibTypes.Int32);
        var locRatio = new Local(mod.CorLibTypes.String);
        body.Variables.Add(locPosInt);
        body.Variables.Add(locRatio);

        var ratioDone = OpCodes.Stloc.ToInstruction(locRatio);
        var asyncOne = OpCodes.Ldstr.ToInstruction("1");
        var asyncDone = OpCodes.Call.ToInstruction(strConcat4);
        var relOne = OpCodes.Ldstr.ToInstruction("1");
        var relDone = OpCodes.Ldstr.ToInstruction("|ratio=");

        body.Instructions.Add(OpCodes.Ldarg_0.ToInstruction());
        body.Instructions.Add(OpCodes.Stloc.ToInstruction(locPosInt));

        body.Instructions.Add(OpCodes.Ldarg_3.ToInstruction());
        body.Instructions.Add(OpCodes.Dup.ToInstruction());
        body.Instructions.Add(OpCodes.Brtrue.ToInstruction(ratioDone));
        body.Instructions.Add(OpCodes.Pop.ToInstruction());
        body.Instructions.Add(OpCodes.Ldstr.ToInstruction("<null>"));
        body.Instructions.Add(ratioDone);

        // part1 = Concat("S2|pos=", posInt.ToString(), "|async=", isAsync ? "1" : "0")
        body.Instructions.Add(OpCodes.Ldstr.ToInstruction("S2|pos="));
        body.Instructions.Add(OpCodes.Ldloca.ToInstruction(locPosInt));
        body.Instructions.Add(OpCodes.Call.ToInstruction(int32ToString));
        body.Instructions.Add(OpCodes.Ldstr.ToInstruction("|async="));
        body.Instructions.Add(OpCodes.Ldarg_1.ToInstruction());
        body.Instructions.Add(OpCodes.Brtrue.ToInstruction(asyncOne));
        body.Instructions.Add(OpCodes.Ldstr.ToInstruction("0"));
        body.Instructions.Add(OpCodes.Br.ToInstruction(asyncDone));
        body.Instructions.Add(asyncOne);
        body.Instructions.Add(asyncDone);

        // part2 = Concat("|relaunch=", isRelaunchCase ? "1" : "0", "|ratio=", ratioStr)
        body.Instructions.Add(OpCodes.Ldstr.ToInstruction("|relaunch="));
        body.Instructions.Add(OpCodes.Ldarg_2.ToInstruction());
        body.Instructions.Add(OpCodes.Brtrue.ToInstruction(relOne));
        body.Instructions.Add(OpCodes.Ldstr.ToInstruction("0"));
        body.Instructions.Add(OpCodes.Br.ToInstruction(relDone));
        body.Instructions.Add(relOne);
        body.Instructions.Add(relDone);
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locRatio));
        body.Instructions.Add(OpCodes.Call.ToInstruction(strConcat4));

        // Mark(Concat(part1, part2, "\n"))
        body.Instructions.Add(OpCodes.Ldstr.ToInstruction("\n"));
        body.Instructions.Add(OpCodes.Call.ToInstruction(strConcat3));
        body.Instructions.Add(OpCodes.Call.ToInstruction(markMethod));
        body.Instructions.Add(OpCodes.Ret.ToInstruction());

        body.OptimizeMacros();
        appLauncher.Methods.Add(m);
        return m;
    }

    private static void ApplyNoopPatch(ModuleDefMD mod, TypeDef appLauncher, MethodDef s1, MethodDef s2)
    {
        AssertS1Structure(s1);
        AssertS2Structure(s2);

        var stateNameField = FindFieldOperand(mod, "System.String Tizen.TV.ScreenOnScreen.StateMachine.State::Name");
        var int32ToString = FindCallOperand(mod, "System.String System.Int32::ToString()");
        var strConcat2 = FindCallOperand(mod, "System.String System.String::Concat(System.String,System.String)");
        var strConcat3 = FindCallOperand(mod, "System.String System.String::Concat(System.String,System.String,System.String)");
        var strConcat4 = FindCallOperand(mod, "System.String System.String::Concat(System.String,System.String,System.String,System.String)");

        var exceptionType = s2.Body.ExceptionHandlers[0].CatchType;
        var mvStateSig = s1.MethodSig.Params[0];
        var mvScreenPosSig = s1.MethodSig.Params[1];

        var mark = BuildMarkMethod(mod, appLauncher, exceptionType);
        var markS1 = BuildMarkS1Method(mod, appLauncher, mark, mvStateSig, mvScreenPosSig, stateNameField, int32ToString, strConcat2, strConcat3, strConcat4);
        var markS2 = BuildMarkS2Method(mod, appLauncher, mark, mvScreenPosSig, int32ToString, strConcat3, strConcat4);

        // Patch S1: insert MarkS1(state, pos, local4) immediately before ins[55] (ldloc.s local4; ret), retargeting branches to ins[55]
        {
            var retLdloc = s1.Body.Instructions[55];
            var retLocal = s1.Body.Variables[4];
            s1.Body.SimplifyMacros(s1.Parameters);
            var insert = new List<Instruction>
            {
                OpCodes.Ldarg_0.ToInstruction(),
                OpCodes.Ldarg_1.ToInstruction(),
                OpCodes.Ldloc.ToInstruction(retLocal),
                OpCodes.Call.ToInstruction(markS1)
            };
            InsertBefore(s1.Body, retLdloc, insert, retargetAnchor: true);
            s1.Body.OptimizeMacros();
            s1.Body.KeepOldMaxStack = false;
        }

        // Patch S2: insert MarkS2(dc.pos, isAsync, dc.isRelaunchCase, dc.ratio) immediately before ins[32] (ldarg.s param4), retargeting ins[22] brfalse
        {
            var dcType = FindType(mod, "MSView.Controls.Common.AppLauncher/<>c__DisplayClass19_0");
            var fPos = FindFieldOnType(dcType, "pos");
            var fIsRelaunch = FindFieldOnType(dcType, "isRelaunchCase");
            var fRatio = FindFieldOnType(dcType, "ratio");

            var anchorIsAsync = s2.Body.Instructions[32];
            var dcLocal = s2.Body.Variables[0];
            var isAsyncParam = s2.Parameters[4]; // param0=this, 1=pos, 2=sourceInfo, 3=appID, 4=isAsync, 5=isRelaunchCase

            s2.Body.SimplifyMacros(s2.Parameters);
            var insert = new List<Instruction>
            {
                OpCodes.Ldloc.ToInstruction(dcLocal),
                OpCodes.Ldfld.ToInstruction(fPos),
                OpCodes.Ldarg.ToInstruction(isAsyncParam),
                OpCodes.Ldloc.ToInstruction(dcLocal),
                OpCodes.Ldfld.ToInstruction(fIsRelaunch),
                OpCodes.Ldloc.ToInstruction(dcLocal),
                OpCodes.Ldfld.ToInstruction(fRatio),
                OpCodes.Call.ToInstruction(markS2)
            };
            InsertBefore(s2.Body, anchorIsAsync, insert, retargetAnchor: true);
            s2.Body.OptimizeMacros();
            s2.Body.KeepOldMaxStack = false;
        }
    }

    // ---------------- ratio mode builders ----------------

    private static MethodDef BuildIsStackedMethod(ModuleDefMD mod, TypeDef appLauncher, TypeSig mvStateSig)
    {
        var mvStateType = FindType(mod, "MSView.Models.Layout.MVState");
        var layoutStyleType = FindType(mod, "MSView.Models.MVLayout.MVLayoutStyleJson");
        var layoutJsonType = FindType(mod, "MSView.Models.MVLayout.MVLayoutJson");
        var screenInfoJsonType = FindType(mod, "MSView.Models.MVLayout.MVScreenInfoJson");
        var screenInfoSizeJsonType = FindType(mod, "MSView.Models.MVLayout.MVScreenInfoSizeJson");

        var getLayoutData = FindMethodByTokenAndName(mvStateType, TokenGetLayoutData, "GetLayoutData", 0);
        var getLayout = FindMethodOnType(layoutStyleType, "get_Layout", 0);
        var getScreenInfo = FindMethodOnType(layoutStyleType, "get_ScreenInfo", 0);
        var getLayoutTypes = FindMethodOnType(layoutJsonType, "get_LayoutTypes", 0);
        var getSize = FindMethodOnType(screenInfoJsonType, "get_size", 0);
        var getWidth = FindMethodOnType(screenInfoSizeJsonType, "get_Width", 0);
        var getHeight = FindMethodOnType(screenInfoSizeJsonType, "get_Height", 0);

        var stateNameField = FindFieldOperand(mod, "System.String Tizen.TV.ScreenOnScreen.StateMachine.State::Name");
        var stringEq = FindCallOperand(mod, "System.Boolean System.String::op_Equality(System.String,System.String)");
        var dictTryGetValue = FindCallOperand(
            mod,
            "System.Boolean System.Collections.Generic.Dictionary`2<MSView.Models.MVLayout.ScreenInfo,MSView.Models.MVLayout.MVScreenInfoJson>::TryGetValue(MSView.Models.MVLayout.ScreenInfo,MSView.Models.MVLayout.MVScreenInfoJson&)");

        var m = new MethodDefUser(
            "IsStacked",
            MethodSig.CreateStatic(mod.CorLibTypes.Boolean, mvStateSig),
            MethodImplAttributes.IL | MethodImplAttributes.Managed,
            MethodAttributes.Private | MethodAttributes.Static | MethodAttributes.HideBySig);
        m.ParamDefs.Add(new ParamDefUser("state", 1, (ParamAttributes)0));

        var body = new CilBody { InitLocals = true, KeepOldMaxStack = false };
        m.Body = body;

        var locData = new Local(layoutStyleType.ToTypeSig());
        var locLayout = new Local(layoutJsonType.ToTypeSig());
        var locScreenInfo = new Local(getScreenInfo.MethodSig.RetType);
        var locS1 = new Local(screenInfoJsonType.ToTypeSig());
        var locS2 = new Local(screenInfoJsonType.ToTypeSig());
        var locSz1 = new Local(screenInfoSizeJsonType.ToTypeSig());
        var locSz2 = new Local(screenInfoSizeJsonType.ToTypeSig());

        body.Variables.Add(locData);
        body.Variables.Add(locLayout);
        body.Variables.Add(locScreenInfo);
        body.Variables.Add(locS1);
        body.Variables.Add(locS2);
        body.Variables.Add(locSz1);
        body.Variables.Add(locSz2);

        var retFalse = OpCodes.Ldc_I4_0.ToInstruction();

        // if (state == null || state.Name != "L_Screen2_DEFAULT_LL") return false;
        body.Instructions.Add(OpCodes.Ldarg_0.ToInstruction());
        body.Instructions.Add(OpCodes.Brfalse.ToInstruction(retFalse));
        body.Instructions.Add(OpCodes.Ldarg_0.ToInstruction());
        body.Instructions.Add(OpCodes.Ldfld.ToInstruction(stateNameField));
        body.Instructions.Add(OpCodes.Ldstr.ToInstruction(StackedLayoutName));
        body.Instructions.Add(OpCodes.Call.ToInstruction(stringEq));
        body.Instructions.Add(OpCodes.Brfalse.ToInstruction(retFalse));

        // MVLayoutStyleJson data = state.GetLayoutData(); if (data == null) return false;
        body.Instructions.Add(OpCodes.Ldarg_0.ToInstruction());
        body.Instructions.Add(OpCodes.Callvirt.ToInstruction(getLayoutData));
        body.Instructions.Add(OpCodes.Stloc.ToInstruction(locData));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locData));
        body.Instructions.Add(OpCodes.Brfalse.ToInstruction(retFalse));

        // MVLayoutJson layout = data.Layout; if (layout == null) return false;
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locData));
        body.Instructions.Add(OpCodes.Callvirt.ToInstruction(getLayout));
        body.Instructions.Add(OpCodes.Stloc.ToInstruction(locLayout));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locLayout));
        body.Instructions.Add(OpCodes.Brfalse.ToInstruction(retFalse));

        // Dictionary<ScreenInfo, MVScreenInfoJson> screenInfo = data.ScreenInfo; if (screenInfo == null) return false;
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locData));
        body.Instructions.Add(OpCodes.Callvirt.ToInstruction(getScreenInfo));
        body.Instructions.Add(OpCodes.Stloc.ToInstruction(locScreenInfo));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locScreenInfo));
        body.Instructions.Add(OpCodes.Brfalse.ToInstruction(retFalse));

        // if (layout.LayoutTypes != LayoutTypes.FlexV) return false;  (FlexV == 0, FlexH == 1)
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locLayout));
        body.Instructions.Add(OpCodes.Callvirt.ToInstruction(getLayoutTypes));
        body.Instructions.Add(OpCodes.Ldc_I4_0.ToInstruction());
        body.Instructions.Add(OpCodes.Bne_Un.ToInstruction(retFalse));

        // if (!screenInfo.TryGetValue(ScreenInfo.ScreenInfo1, out s1) || s1 == null || s1.size == null) return false;
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locScreenInfo));
        body.Instructions.Add(OpCodes.Ldc_I4_1.ToInstruction()); // ScreenInfo.ScreenInfo1 == 1
        body.Instructions.Add(OpCodes.Ldloca.ToInstruction(locS1));
        body.Instructions.Add(OpCodes.Callvirt.ToInstruction(dictTryGetValue));
        body.Instructions.Add(OpCodes.Brfalse.ToInstruction(retFalse));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locS1));
        body.Instructions.Add(OpCodes.Brfalse.ToInstruction(retFalse));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locS1));
        body.Instructions.Add(OpCodes.Callvirt.ToInstruction(getSize));
        body.Instructions.Add(OpCodes.Stloc.ToInstruction(locSz1));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locSz1));
        body.Instructions.Add(OpCodes.Brfalse.ToInstruction(retFalse));

        // if (!screenInfo.TryGetValue(ScreenInfo.ScreenInfo2, out s2) || s2 == null || s2.size == null) return false;
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locScreenInfo));
        body.Instructions.Add(OpCodes.Ldc_I4_2.ToInstruction()); // ScreenInfo.ScreenInfo2 == 2
        body.Instructions.Add(OpCodes.Ldloca.ToInstruction(locS2));
        body.Instructions.Add(OpCodes.Callvirt.ToInstruction(dictTryGetValue));
        body.Instructions.Add(OpCodes.Brfalse.ToInstruction(retFalse));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locS2));
        body.Instructions.Add(OpCodes.Brfalse.ToInstruction(retFalse));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locS2));
        body.Instructions.Add(OpCodes.Callvirt.ToInstruction(getSize));
        body.Instructions.Add(OpCodes.Stloc.ToInstruction(locSz2));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locSz2));
        body.Instructions.Add(OpCodes.Brfalse.ToInstruction(retFalse));

        // return sz1.Width == 240f && sz1.Height == 68f && sz2.Width == 240f && sz2.Height == 67f;
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locSz1));
        body.Instructions.Add(OpCodes.Callvirt.ToInstruction(getWidth));
        body.Instructions.Add(OpCodes.Ldc_R4.ToInstruction(240f));
        body.Instructions.Add(OpCodes.Bne_Un.ToInstruction(retFalse));

        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locSz1));
        body.Instructions.Add(OpCodes.Callvirt.ToInstruction(getHeight));
        body.Instructions.Add(OpCodes.Ldc_R4.ToInstruction(68f));
        body.Instructions.Add(OpCodes.Bne_Un.ToInstruction(retFalse));

        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locSz2));
        body.Instructions.Add(OpCodes.Callvirt.ToInstruction(getWidth));
        body.Instructions.Add(OpCodes.Ldc_R4.ToInstruction(240f));
        body.Instructions.Add(OpCodes.Bne_Un.ToInstruction(retFalse));

        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locSz2));
        body.Instructions.Add(OpCodes.Callvirt.ToInstruction(getHeight));
        body.Instructions.Add(OpCodes.Ldc_R4.ToInstruction(67f));
        body.Instructions.Add(OpCodes.Bne_Un.ToInstruction(retFalse));

        body.Instructions.Add(OpCodes.Ldc_I4_1.ToInstruction());
        body.Instructions.Add(OpCodes.Ret.ToInstruction());

        body.Instructions.Add(retFalse);
        body.Instructions.Add(OpCodes.Ret.ToInstruction());

        body.OptimizeMacros();
        appLauncher.Methods.Add(m);
        return m;
    }

    private static MethodDef BuildResolveTargetStateMethod(ModuleDefMD mod, TypeDef appLauncher, TypeSig mvStateSig)
    {
        var smcType = FindType(mod, "MSView.Controls.StateChange.StateMachineControl");
        var vscType = FindType(mod, "MSView.Controls.VirtualScreen.VirtualScreenContext");

        var smcGetNext = FindMethodByTokenAndName(smcType, TokenGetNextMVState, "GetNextMVState", 0);
        var smcGetCur = FindMethodByTokenAndName(smcType, TokenGetCurMVState, "GetCurMVState", 0);
        var vscGetLaunchState = FindMethodOnType(vscType, "get_LaunchState", 0);

        var smcGetInstance = FindCallOperand(mod, "StateMachineControl>::GetInstance", exact: false);
        var vscGetInstance = FindCallOperand(mod, "VirtualScreenContext>::GetInstance", exact: false);

        var m = new MethodDefUser(
            "ResolveTargetState",
            MethodSig.CreateStatic(mvStateSig, mod.CorLibTypes.Boolean),
            MethodImplAttributes.IL | MethodImplAttributes.Managed,
            MethodAttributes.Private | MethodAttributes.Static | MethodAttributes.HideBySig);
        m.ParamDefs.Add(new ParamDefUser("isRelaunchCase", 1, (ParamAttributes)0));

        var body = new CilBody { InitLocals = true, KeepOldMaxStack = false };
        m.Body = body;

        var locSmc = new Local(smcType.ToTypeSig());
        var locNext = new Local(mvStateSig);
        var locVsc = new Local(vscType.ToTypeSig());
        body.Variables.Add(locSmc);
        body.Variables.Add(locNext);
        body.Variables.Add(locVsc);

        var checkRelaunch = OpCodes.Ldarg_0.ToInstruction();
        var useCurState = OpCodes.Ldloc.ToInstruction(locSmc);
        var retNull = OpCodes.Ldnull.ToInstruction();

        // StateMachineControl smc = Singleton<StateMachineControl>.GetInstance();
        // if (smc != null) { MVState next = smc.GetNextMVState(); if (next != null) return next; }
        body.Instructions.Add(OpCodes.Call.ToInstruction(smcGetInstance));
        body.Instructions.Add(OpCodes.Stloc.ToInstruction(locSmc));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locSmc));
        body.Instructions.Add(OpCodes.Brfalse.ToInstruction(checkRelaunch));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locSmc));
        body.Instructions.Add(OpCodes.Callvirt.ToInstruction(smcGetNext));
        body.Instructions.Add(OpCodes.Stloc.ToInstruction(locNext));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locNext));
        body.Instructions.Add(OpCodes.Brfalse.ToInstruction(checkRelaunch));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locNext));
        body.Instructions.Add(OpCodes.Ret.ToInstruction());

        // if (isRelaunchCase) { VirtualScreenContext vsc = Singleton<VirtualScreenContext>.GetInstance(); return vsc != null ? vsc.LaunchState : null; }
        body.Instructions.Add(checkRelaunch);
        body.Instructions.Add(OpCodes.Brfalse.ToInstruction(useCurState));
        body.Instructions.Add(OpCodes.Call.ToInstruction(vscGetInstance));
        body.Instructions.Add(OpCodes.Stloc.ToInstruction(locVsc));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locVsc));
        body.Instructions.Add(OpCodes.Brfalse.ToInstruction(retNull));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locVsc));
        body.Instructions.Add(OpCodes.Callvirt.ToInstruction(vscGetLaunchState));
        body.Instructions.Add(OpCodes.Ret.ToInstruction());

        // return smc != null ? smc.GetCurMVState() : null;
        body.Instructions.Add(useCurState);
        body.Instructions.Add(OpCodes.Brfalse.ToInstruction(retNull));
        body.Instructions.Add(OpCodes.Ldloc.ToInstruction(locSmc));
        body.Instructions.Add(OpCodes.Callvirt.ToInstruction(smcGetCur));
        body.Instructions.Add(OpCodes.Ret.ToInstruction());

        body.Instructions.Add(retNull);
        body.Instructions.Add(OpCodes.Ret.ToInstruction());

        body.OptimizeMacros();
        appLauncher.Methods.Add(m);
        return m;
    }

    private static void ApplyRatioPatch(ModuleDefMD mod, TypeDef appLauncher, MethodDef s1, MethodDef s2, MethodDef s5)
    {
        AssertS1Structure(s1);
        AssertS2Structure(s2);
        AssertS5Structure(s5);

        var mvStateSig = s1.MethodSig.Params[0];
        var mvLaunchSourceInfoSig = s2.MethodSig.Params[1];
        var stringEmptyField = FindFieldOperand(mod, "System.String System.String::Empty");
        var sourceInfoCtor = FindCallOperand(mod, "System.Void Tizen.TV.ScreenOnScreen.MVLaunchData.MVLaunchSourceInfo::.ctor()");
        var sourceInfoSetChangeSource = FindCallOperand(mod, "System.Void Tizen.TV.ScreenOnScreen.MVLaunchData.MVLaunchSourceInfo::set_change_source(System.String)");

        var isStacked = BuildIsStackedMethod(mod, appLauncher, mvStateSig);
        var resolveTargetState = BuildResolveTargetStateMethod(mod, appLauncher, mvStateSig);

        // 1. Patch S1 (GetScreenRatioValue): prepend IsStacked(state) -> "32_9" and state == null -> "16_9"
        {
            var origEntry = s1.Body.Instructions[0];
            s1.Body.SimplifyMacros(s1.Parameters);

            var checkNull = OpCodes.Ldarg_0.ToInstruction();
            var prefix = new List<Instruction>
            {
                OpCodes.Ldarg_0.ToInstruction(),
                OpCodes.Call.ToInstruction(isStacked),
                OpCodes.Brfalse.ToInstruction(checkNull),
                OpCodes.Ldstr.ToInstruction("32_9"),
                OpCodes.Ret.ToInstruction(),
                checkNull,
                OpCodes.Brtrue.ToInstruction(origEntry),
                OpCodes.Ldstr.ToInstruction("16_9"),
                OpCodes.Ret.ToInstruction()
            };
            InsertBefore(s1.Body, origEntry, prefix, retargetAnchor: false);
            s1.Body.OptimizeMacros();
            s1.Body.KeepOldMaxStack = false;
        }

        // 2. Patch S2 (LaunchTVViewerAppWithSourceInfo): replace ins[18..31] with synchronous targetState + GetScreenRatioValue
        {
            var dcType = FindType(mod, "MSView.Controls.Common.AppLauncher/<>c__DisplayClass19_0");
            var fPos = FindFieldOnType(dcType, "pos");
            var fIsRelaunch = FindFieldOnType(dcType, "isRelaunchCase");
            var fRatio = FindFieldOnType(dcType, "ratio");

            var dcLocal = s2.Body.Variables[0];
            var anchorIsAsync = s2.Body.Instructions[32];
            var toRemove = new List<Instruction>();
            for (int i = 18; i <= 31; i++)
                toRemove.Add(s2.Body.Instructions[i]);

            s2.Body.SimplifyMacros(s2.Parameters);

            // Verify nothing outside ins[18..31] targets any removed instruction
            var removedSet = new HashSet<Instruction>(toRemove);
            foreach (var ins in s2.Body.Instructions)
            {
                if (removedSet.Contains(ins)) continue;
                if (ins.Operand is Instruction tgt && removedSet.Contains(tgt))
                    throw new InvalidOperationException("S2: unexpected branch into removed range ins[18..31]");
            }
            foreach (var ins in toRemove)
                s2.Body.Instructions.Remove(ins);

            var targetStateLocal = new Local(mvStateSig);
            s2.Body.Variables.Add(targetStateLocal);

            var replacement = new List<Instruction>
            {
                OpCodes.Ldloc.ToInstruction(dcLocal),
                OpCodes.Ldfld.ToInstruction(fIsRelaunch),
                OpCodes.Call.ToInstruction(resolveTargetState),
                OpCodes.Stloc.ToInstruction(targetStateLocal),
                OpCodes.Ldloc.ToInstruction(dcLocal),
                OpCodes.Ldloc.ToInstruction(targetStateLocal),
                OpCodes.Ldloc.ToInstruction(dcLocal),
                OpCodes.Ldfld.ToInstruction(fPos),
                OpCodes.Call.ToInstruction(s1),
                OpCodes.Stfld.ToInstruction(fRatio)
            };
            InsertBefore(s2.Body, anchorIsAsync, replacement, retargetAnchor: true);
            s2.Body.OptimizeMacros();
            s2.Body.KeepOldMaxStack = false;
        }

        // 3. Patch S5 (LaunchTVViewerAppWithSource): if IsStacked(ResolveTargetState(false)), delegate to patched S2
        {
            var origEntry = s5.Body.Instructions[0];
            s5.Body.SimplifyMacros(s5.Parameters);

            var targetStateLocal = new Local(mvStateSig);
            var infoLocal = new Local(mvLaunchSourceInfoSig);
            var effAsyncLocal = new Local(mod.CorLibTypes.Boolean);
            s5.Body.Variables.Add(targetStateLocal);
            s5.Body.Variables.Add(infoLocal);
            s5.Body.Variables.Add(effAsyncLocal);

            var effFalse = OpCodes.Ldc_I4_0.ToInstruction();
            var effDone = OpCodes.Stloc.ToInstruction(effAsyncLocal);

            var prefix = new List<Instruction>
            {
                OpCodes.Ldc_I4_0.ToInstruction(),
                OpCodes.Call.ToInstruction(resolveTargetState),
                OpCodes.Stloc.ToInstruction(targetStateLocal),
                OpCodes.Ldloc.ToInstruction(targetStateLocal),
                OpCodes.Call.ToInstruction(isStacked),
                OpCodes.Brfalse.ToInstruction(origEntry),

                OpCodes.Newobj.ToInstruction(sourceInfoCtor),
                OpCodes.Stloc.ToInstruction(infoLocal),
                OpCodes.Ldloc.ToInstruction(infoLocal),
                OpCodes.Ldarg_2.ToInstruction(), // source
                OpCodes.Callvirt.ToInstruction(sourceInfoSetChangeSource),

                // effAsync = isAsync && (pos != MVScreenPosition.Screen1)
                OpCodes.Ldarg_3.ToInstruction(), // isAsync
                OpCodes.Brfalse.ToInstruction(effFalse),
                OpCodes.Ldarg_1.ToInstruction(), // pos
                OpCodes.Ldc_I4_1.ToInstruction(), // Screen1 == 1
                OpCodes.Ceq.ToInstruction(),
                OpCodes.Ldc_I4_0.ToInstruction(),
                OpCodes.Ceq.ToInstruction(),
                OpCodes.Br.ToInstruction(effDone),
                effFalse,
                effDone,

                // this.LaunchTVViewerAppWithSourceInfo(pos, info, string.Empty, effAsync, false)
                OpCodes.Ldarg_0.ToInstruction(),
                OpCodes.Ldarg_1.ToInstruction(),
                OpCodes.Ldloc.ToInstruction(infoLocal),
                OpCodes.Ldsfld.ToInstruction(stringEmptyField),
                OpCodes.Ldloc.ToInstruction(effAsyncLocal),
                OpCodes.Ldc_I4_0.ToInstruction(),
                OpCodes.Call.ToInstruction(s2),
                OpCodes.Ret.ToInstruction()
            };

            InsertBefore(s5.Body, origEntry, prefix, retargetAnchor: false);
            s5.Body.OptimizeMacros();
            s5.Body.KeepOldMaxStack = false;
        }
    }

    // ---------------- patch driver ----------------

    private static int Patch(string input, string output, bool noop)
    {
        if (!File.Exists(input))
            throw new FileNotFoundException("Input DLL not found", input);

        string outDir = Path.GetDirectoryName(Path.GetFullPath(output));
        if (!string.IsNullOrEmpty(outDir))
            Directory.CreateDirectory(outDir);

        using (var mod = ModuleDefMD.Load(input))
        {
            // Keep original MaxStack on all untouched methods so normalized-IL hashes match orig byte-for-byte;
            // patched and newly added methods explicitly set KeepOldMaxStack = false.
            foreach (var t in mod.GetTypes())
            {
                foreach (var m in t.Methods)
                {
                    if (m.Body != null)
                        m.Body.KeepOldMaxStack = true;
                }
            }

            var appLauncher = FindType(mod, "MSView.Controls.Common.AppLauncher");
            var s1 = FindMethodByTokenAndName(appLauncher, TokenS1, "GetScreenRatioValue", 2);
            var s2 = FindMethodByTokenAndName(appLauncher, TokenS2, "LaunchTVViewerAppWithSourceInfo", 5);

            if (noop)
            {
                ApplyNoopPatch(mod, appLauncher, s1, s2);
            }
            else
            {
                var s5 = FindMethodByTokenAndName(appLauncher, TokenS5, "LaunchTVViewerAppWithSource", 3);
                ApplyRatioPatch(mod, appLauncher, s1, s2, s5);
            }

            var opts = new ModuleWriterOptions(mod);
            opts.MetadataOptions.Flags = MetadataFlags.PreserveAll;
            opts.PEHeadersOptions.Machine = Machine.I386; // 0x014c pure-IL (strips 0x7abd R2R machine)
            opts.PEHeadersOptions.TimeDateStamp = mod.Metadata.PEImage.ImageNTHeaders.FileHeader.TimeDateStamp;
            opts.Cor20HeaderOptions.Flags = ComImageFlags.ILOnly; // 0x1 ILONLY (strips 0x4 ILLibrary)
            opts.WritePdb = false;

            mod.Write(output, opts);
        }

        // Reload output with dnlib to prove metadata & IL parse cleanly
        using (var verifyMod = ModuleDefMD.Load(output))
        {
            var vt = FindType(verifyMod, "MSView.Controls.Common.AppLauncher");
            Console.WriteLine($"[{(noop ? "noop" : "ratio")}] wrote & verified reload: {output} ({new FileInfo(output).Length} bytes, AppLauncher methods={vt.Methods.Count})");
        }
        return 0;
    }
}
