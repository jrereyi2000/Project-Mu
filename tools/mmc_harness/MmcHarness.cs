// MmcHarness: a headless, windowless front end over MMC Editor's own Frosty libraries.
//
// Build:   bash tools/mmc_harness/build.sh   (C# 5, csc.exe from .NET Framework 4.x, x64,
//          /target:winexe: a GUI-subsystem exe so WSL interop never opens a console window)
// Output:  C:\Madden27Modding\MuHarness\bin\MmcHarness.exe (outside the repo)
//
// Every MMC DLL is loaded at run time from the editor folder (env MU_MMC_EDITOR_DIR) by an
// AssemblyResolve handler. No MMC file is ever copied.
//
// Each command prints exactly one JSON object on stdout ({"ok": true, ...} or
// {"ok": false, "error": "..."}); everything else (SDK logging, progress) goes to stderr.
// Exit code 0 means ok.
//
// NEVER CALL: FrostyModCryptor (any member), FrostyModKeyProvider (any member),
// FrostyModReader.GetResourceData, or anything else that decrypts mods. This program only
// builds our own mods; it never reads or decrypts anyone else's.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.Serialization;
using System.Text;
using FrostySdk;
using FrostySdk.Interfaces;
using FrostySdk.IO;
using FrostySdk.Managers;
using FrostySdk.Managers.Entries;
using FrostySdk.Resources;

namespace MuHarness
{
    // ------------------------------------------------------------------ JSON

    /// <summary>Ordered JSON object.</summary>
    class JObj : List<KeyValuePair<string, object>>
    {
        public JObj Set(string key, object value)
        {
            for (int i = 0; i < Count; i++)
                if (this[i].Key == key) { this[i] = new KeyValuePair<string, object>(key, value); return this; }
            Add(new KeyValuePair<string, object>(key, value));
            return this;
        }
    }

    static class Json
    {
        public static string Write(object v, bool pretty)
        {
            var sb = new StringBuilder();
            WriteValue(sb, v, pretty, 0);
            return sb.ToString();
        }

        static void Indent(StringBuilder sb, bool pretty, int level)
        {
            if (!pretty) return;
            sb.Append('\n');
            sb.Append(' ', level * 2);
        }

        static void WriteValue(StringBuilder sb, object v, bool pretty, int level)
        {
            if (v == null) { sb.Append("null"); return; }
            if (v is string) { WriteString(sb, (string)v); return; }
            if (v is bool) { sb.Append((bool)v ? "true" : "false"); return; }
            if (v is float || v is double)
            {
                double d = Convert.ToDouble(v, CultureInfo.InvariantCulture);
                if (double.IsNaN(d) || double.IsInfinity(d)) { WriteString(sb, d.ToString(CultureInfo.InvariantCulture)); return; }
                sb.Append(v is float ? ((float)v).ToString("R", CultureInfo.InvariantCulture) : d.ToString("R", CultureInfo.InvariantCulture));
                return;
            }
            if (v is sbyte || v is byte || v is short || v is ushort || v is int || v is uint || v is long || v is ulong || v is decimal)
            {
                sb.Append(Convert.ToString(v, CultureInfo.InvariantCulture));
                return;
            }
            var obj = v as JObj;
            if (obj != null)
            {
                if (obj.Count == 0) { sb.Append("{}"); return; }
                sb.Append('{');
                for (int i = 0; i < obj.Count; i++)
                {
                    if (i > 0) sb.Append(',');
                    Indent(sb, pretty, level + 1);
                    WriteString(sb, obj[i].Key);
                    sb.Append(pretty ? ": " : ":");
                    WriteValue(sb, obj[i].Value, pretty, level + 1);
                }
                Indent(sb, pretty, level);
                sb.Append('}');
                return;
            }
            var en = v as IEnumerable;
            if (en != null)
            {
                var items = en.Cast<object>().ToList();
                if (items.Count == 0) { sb.Append("[]"); return; }
                sb.Append('[');
                for (int i = 0; i < items.Count; i++)
                {
                    if (i > 0) sb.Append(',');
                    Indent(sb, pretty, level + 1);
                    WriteValue(sb, items[i], pretty, level + 1);
                }
                Indent(sb, pretty, level);
                sb.Append(']');
                return;
            }
            WriteString(sb, v.ToString());
        }

        static void WriteString(StringBuilder sb, string s)
        {
            sb.Append('"');
            foreach (char c in s)
            {
                switch (c)
                {
                    case '"': sb.Append("\\\""); break;
                    case '\\': sb.Append("\\\\"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    default:
                        if (c < 0x20) sb.Append("\\u").Append(((int)c).ToString("x4"));
                        else sb.Append(c);
                        break;
                }
            }
            sb.Append('"');
        }
    }

    // ------------------------------------------------------------------ logging

    class StderrLogger : ILogger
    {
        public void Log(string t, params object[] v) { Console.Error.WriteLine("log: " + Fmt(t, v)); }
        public void LogWarning(string t, params object[] v) { Console.Error.WriteLine("warn: " + Fmt(t, v)); }
        public void LogError(string t, params object[] v) { Console.Error.WriteLine("error: " + Fmt(t, v)); }
        static string Fmt(string t, object[] v)
        {
            try { return v == null || v.Length == 0 ? t : string.Format(t, v); } catch { return t; }
        }
    }

    class HarnessException : Exception
    {
        public HarnessException(string msg) : base(msg) { }
        public HarnessException(string msg, Exception inner) : base(msg, inner) { }
    }

    // ------------------------------------------------------------------ entry point

    static class Program
    {
        internal static string EditorDir;
        internal static string GameDir;
        static Assembly sdkAsm;
        static bool loadingSdk;
        static readonly Dictionary<string, Assembly> resolved = new Dictionary<string, Assembly>(StringComparer.OrdinalIgnoreCase);

        [System.Runtime.InteropServices.DllImport("kernel32.dll")]
        static extern IntPtr GetStdHandle(int nStdHandle);
        [System.Runtime.InteropServices.DllImport("kernel32.dll")]
        static extern bool SetStdHandle(int nStdHandle, IntPtr handle);

        [STAThread]
        static int Main(string[] args)
        {
            EditorDir = Environment.GetEnvironmentVariable("MU_MMC_EDITOR_DIR");
            if (string.IsNullOrEmpty(EditorDir))
                EditorDir = @"C:\Madden27Modding\MMC_Modding_Tools_v1.1.0.7\MMC_Editor_v1.1.0.7";
            GameDir = Environment.GetEnvironmentVariable("MU_MADDEN_GAME_DIR");
            if (string.IsNullOrEmpty(GameDir))
                GameDir = @"C:\Program Files\EA Games\Madden NFL 27";

            // stdout carries exactly one JSON object: route everything else to stderr. Keep a stream
            // on the real stdout, then point the process's Win32 stdout handle at stderr too, so
            // native DLLs loaded later (dxtex.dll prints "[Using DirectCompute ...]") write there.
            var realOut = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false));
            realOut.AutoFlush = true;
            Console.SetOut(Console.Error);
            try { SetStdHandle(-11, GetStdHandle(-12)); } catch { }

            AppDomain.CurrentDomain.AssemblyResolve += Resolve;

            JObj result;
            try
            {
                if (!Directory.Exists(EditorDir))
                    throw new HarnessException("MMC Editor folder not found: " + EditorDir + " (set MU_MMC_EDITOR_DIR)");
                result = Commands.Dispatch(args);
                if (result.All(kv => kv.Key != "ok"))
                    result.Insert(0, new KeyValuePair<string, object>("ok", true));
            }
            catch (Exception ex)
            {
                var inner = ex;
                while (inner is TargetInvocationException && inner.InnerException != null) inner = inner.InnerException;
                Console.Error.WriteLine(inner.ToString());
                result = new JObj().Set("ok", false).Set("error", inner is HarnessException ? inner.Message : inner.GetType().Name + ": " + inner.Message);
            }
            bool ok = result.Any(kv => kv.Key == "ok" && kv.Value is bool && (bool)kv.Value);
            realOut.WriteLine(Json.Write(result, false));
            realOut.Flush();
            // Some SDK/WPF threads are foreground; do not wait for them.
            Environment.Exit(ok ? 0 : 1);
            return ok ? 0 : 1;
        }

        static Assembly Resolve(object sender, ResolveEventArgs e)
        {
            var name = new AssemblyName(e.Name).Name;
            if (name.EndsWith(".resources", StringComparison.OrdinalIgnoreCase)) return null;
            if (name == "EbxClasses")
            {
                // The profile SDK. Guard re-entry: LoadFile can trigger another resolve of the same name.
                if (sdkAsm == null && !loadingSdk)
                {
                    loadingSdk = true;
                    try { sdkAsm = Assembly.LoadFile(Path.Combine(EditorDir, "Profiles", "MADDEN27SDK.dll")); }
                    finally { loadingSdk = false; }
                }
                return sdkAsm;
            }
            Assembly cached;
            if (resolved.TryGetValue(name, out cached)) return cached;
            foreach (var la in AppDomain.CurrentDomain.GetAssemblies())
                if (la.GetName().Name == name) { resolved[name] = la; return la; }
            foreach (var d in new[] { EditorDir, Path.Combine(EditorDir, "Plugins"), Path.Combine(EditorDir, "ThirdParty"), Path.Combine(EditorDir, "Profiles") })
            {
                var p = Path.Combine(d, name + ".dll");
                if (File.Exists(p)) { var a = Assembly.LoadFrom(p); resolved[name] = a; return a; }
            }
            return null;
        }
    }

    // ------------------------------------------------------------------ start-up

    static class Boot
    {
        internal static FileSystemManager Fs;
        internal static ResourceManager Rm;
        internal static AssetManager Am;
        internal static ILogger Log = new StderrLogger();
        internal static string ProfileKey;
        internal static string KeyFile;
        internal static string KeySource = "none";
        static bool booted;
        /// <summary>Set before Start by the legacy commands: registers MMC's legacy file manager.</summary>
        internal static bool WantLegacy;
        internal static string LegacyManager;

        /// <summary>The game key MMC Editor adds itself: the byte array FrostyProfileTaskWindow's
        /// Window_Loaded state machine builds with RuntimeHelpers.InitializeArray before
        /// KeyManager.AddKey("Key1", ...). Found by its ldtoken in that method's IL, so a new MMC
        /// build keeps working. Returns null if the method or array isn't there.</summary>
        static byte[] EditorBuiltInKey()
        {
            var core = typeof(Frosty.Core.App).Assembly;
            Type sm;
            try { sm = core.GetTypes().FirstOrDefault(t => t.FullName != null && t.FullName.StartsWith("Frosty.Core.Windows.FrostyProfileTaskWindow+<Window_Loaded>")); }
            catch (ReflectionTypeLoadException ex) { sm = ex.Types.FirstOrDefault(t => t != null && t.FullName != null && t.FullName.StartsWith("Frosty.Core.Windows.FrostyProfileTaskWindow+<Window_Loaded>")); }
            var move = sm == null ? null : sm.GetMethod("MoveNext", BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public);
            var body = move == null ? null : move.GetMethodBody();
            if (body == null) return null;
            var il = body.GetILAsByteArray();
            for (int i = 0; i + 4 < il.Length; i++)
            {
                if (il[i] != 0xD0) continue;                       // ldtoken
                int tok = BitConverter.ToInt32(il, i + 1);
                if ((tok >> 24) != 0x04) continue;                 // a field token
                FieldInfo f;
                try { f = move.Module.ResolveField(tok); } catch { continue; }
                if (f == null || !f.IsStatic || (f.Attributes & FieldAttributes.HasFieldRVA) == 0) continue;
                int size = System.Runtime.InteropServices.Marshal.SizeOf(f.FieldType);
                if (size != 16) continue;                          // Key1 is a 16-byte AES key
                var key = new byte[size];
                RuntimeHelpers.InitializeArray(key, f.FieldHandle);
                return key;
            }
            return null;
        }

        internal static bool InitfsLoaded { get { return Fs != null && Fs.EnumerateFilesInMemoryFs().Any(); } }

        /// <summary>Ebx reads need the shared type descriptors from the (encrypted) initfs.</summary>
        internal static void RequireInitfs()
        {
            if (InitfsLoaded) return;
            throw new HarnessException("the game's initfs isn't loaded, so ebx can't be read: neither MMC's built-in game key (FrostyProfileTaskWindow) nor a key file at "
                + (KeyFile ?? "<editor>\\madden27.key") + " was found. Check the MMC Editor install opens Madden 27.");
        }
        static System.Windows.Application wpfApp;

        /// <summary>The start-up sequence proven by spike S-c (MOD_BUILDER_PLAN §3).</summary>
        [MethodImpl(MethodImplOptions.NoInlining)]
        internal static void Start()
        {
            if (booted) return;
            var sw = Stopwatch.StartNew();

            // A WPF Application with a hidden main window: some editor code reads Application.Current.
            // It is never shown (no Show()); keep this windowless setup even though the exe is now
            // a GUI-subsystem binary.
            wpfApp = new System.Windows.Application();
            wpfApp.ShutdownMode = System.Windows.ShutdownMode.OnExplicitShutdown;
            var hidden = new System.Windows.Window();
            hidden.Width = 1; hidden.Height = 1; hidden.Left = -10000;
            hidden.ShowInTaskbar = false; hidden.WindowStyle = System.Windows.WindowStyle.None;
            wpfApp.MainWindow = hidden;

            // 1. The editor folder is the working directory (dxtex.dll, Profiles, Caches are relative).
            Environment.CurrentDirectory = Program.EditorDir;

            var cfg = Path.Combine(Path.GetTempPath(), "mu_mmc_harness_config.json");
            if (!File.Exists(cfg)) File.WriteAllText(cfg, "{}");
            Frosty.Core.Config.Load(cfg);

            // 2. Load the embedded profile list, then the Madden27 profile.
            var initList = typeof(ProfilesLibrary).GetMethods().First(m => m.Name == "Initialize" && m.GetParameters().Length == 1 && m.GetParameters()[0].ParameterType != typeof(string));
            var elem = initList.GetParameters()[0].ParameterType.GetGenericArguments()[0];
            initList.Invoke(null, new object[] { Array.CreateInstance(elem, 0) });
            var profs = (IEnumerable)typeof(ProfilesLibrary).GetField("m_profiles", BindingFlags.NonPublic | BindingFlags.Static).GetValue(null);
            var names = new List<string>();
            foreach (var pr in profs) names.Add(Member(pr, "Name").ToString());
            ProfileKey = names.FirstOrDefault(k => k.Equals("Madden27", StringComparison.OrdinalIgnoreCase))
                ?? names.FirstOrDefault(k => k.ToLowerInvariant().Contains("madden27"));
            if (ProfileKey == null) throw new HarnessException("no Madden27 profile in FrostySdk (profiles: " + string.Join(", ", names) + ")");
            if (!ProfilesLibrary.Initialize(ProfileKey)) throw new HarnessException("ProfilesLibrary.Initialize(" + ProfileKey + ") failed");

            // 3. EbxClasses resolves to Profiles\MADDEN27SDK.dll (Program.Resolve).
            TypeLibrary.Initialize(true);

            // 4. File system.
            if (!Directory.Exists(Program.GameDir)) throw new HarnessException("game folder not found: " + Program.GameDir + " (set MU_MADDEN_GAME_DIR)");
            Fs = new FileSystemManager(Program.GameDir);
            foreach (var src in ProfilesLibrary.Sources)
                Fs.AddSource((string)Member(src, "Path"), (bool)Member(src, "SubDirs"));
            // The game's initfs is encrypted. MMC Editor's profile window (FrostyCore's
            // FrostyProfileTaskWindow.Window_Loaded) adds MMC's built-in game key as Key1 when the
            // profile requires one, then lets <editor>\<cache>.key override it. We do the same, in
            // memory only (JR, 2026-10-31: "mods should be created the way the editor does"). The key
            // is never written, logged or printed. Without it textures work but ebx can't be read.
            byte[] key = null;
            if (ProfilesLibrary.RequiresKey)
            {
                var builtIn = EditorBuiltInKey();
                if (builtIn != null) { KeyManager.Instance.AddKey("Key1", builtIn); key = builtIn; KeySource = "editor_builtin"; }
                KeyFile = Environment.GetEnvironmentVariable("MU_MMC_KEY_FILE");
                if (string.IsNullOrEmpty(KeyFile)) KeyFile = Path.Combine(Program.EditorDir, ProfilesLibrary.CacheName + ".key");
                if (File.Exists(KeyFile))
                {
                    var data = File.ReadAllBytes(KeyFile);
                    if (data.Length >= 16)
                    {
                        key = new byte[16]; Array.Copy(data, key, 16);
                        KeyManager.Instance.AddKey("Key1", key);
                        if (data.Length >= 32) { var k2 = new byte[16]; Array.Copy(data, 16, k2, 0, 16); KeyManager.Instance.AddKey("Key2", k2); }
                        if (data.Length >= 32 + 16384) { var k3 = new byte[16384]; Array.Copy(data, 32, k3, 0, 16384); KeyManager.Instance.AddKey("Key3", k3); }
                        KeySource = "key_file";
                    }
                }
                if (key == null) Console.Error.WriteLine("harness: no game key (MMC's built-in key not found, no key file at " + KeyFile + "); the initfs is not loaded (ebx commands will fail)");
            }
            Fs.Initialize(key);
            Console.Error.WriteLine("harness: file system head=" + Fs.Head + " catalogs=" + Fs.CatalogCount + " " + sw.Elapsed);

            // 5. Resource and asset managers (uses the editor's existing cache).
            Rm = new ResourceManager(Fs); Rm.SetLogger(Log); Rm.Initialize();
            Am = new AssetManager(Fs, Rm); Am.SetLogger(Log);

            // 6. The Frosty.Core.App globals the editor code reads.
            Frosty.Core.App.FileSystemManager = Fs;
            Frosty.Core.App.ResourceManager = Rm;
            Frosty.Core.App.AssetManager = Am;
            Frosty.Core.App.Logger = Log;
            Frosty.Core.App.IsEditor = true;
            Frosty.Core.App.SelectedProfile = ProfileKey;
            Frosty.Core.App.NotificationManager = new Frosty.Core.Managers.NotificationManager();
            Frosty.Core.App.PluginManager = new Frosty.Core.PluginManager(Log, Frosty.Core.PluginManagerType.Editor);
            try { Frosty.Core.App.PluginManager.Initialize(); }
            catch (Exception ex) { Console.Error.WriteLine("harness: PluginManager.Initialize failed (continuing): " + ex.Message); }

            if (WantLegacy) RegisterLegacy();
            Am.Initialize(true, new AssetManagerImportResult());
            Console.Error.WriteLine("harness: asset manager ebx=" + Am.GetEbxCount() + " " + sw.Elapsed);
            booted = true;
        }

        // MMC Editor registers its legacy file manager (FrostyCore) from the profile window, which the
        // harness never builds; so the legacy commands register it here, before Am.Initialize.
        // Madden27 needs LegacyFileManagerV2 (checked 2026-11-10: V3 throws in Initialize, the
        // original lists nothing); MU_MMC_LEGACY_MANAGER names another. Registering modifies nothing;
        // only import-legacy writes, and only into its project.
        static void RegisterLegacy()
        {
            var reg = typeof(AssetManager).GetMethods().FirstOrDefault(m => m.Name == "RegisterCustomAssetManager"
                && m.GetParameters().Length == 2 && m.GetParameters()[1].ParameterType == typeof(Type));
            if (reg == null) throw new HarnessException("AssetManager.RegisterCustomAssetManager(string, Type) not found");
            Type[] types;
            try { types = typeof(Frosty.Core.App).Assembly.GetTypes(); }
            catch (ReflectionTypeLoadException ex) { types = ex.Types.Where(t => t != null).ToArray(); }
            var only = Environment.GetEnvironmentVariable("MU_MMC_LEGACY_MANAGER");
            var name = string.IsNullOrEmpty(only) ? "LegacyFileManagerV2" : only;
            var mgr = types.FirstOrDefault(x => x.Name == name && !x.IsAbstract);
            if (mgr == null) throw new HarnessException("no legacy file manager named " + name + " in FrostyCore");
            try { reg.Invoke(Am, new object[] { "legacy", mgr }); }
            catch (TargetInvocationException ex) { throw new HarnessException("registering " + mgr.FullName + " failed: " + ex.InnerException.Message); }
            LegacyManager = mgr.FullName;
        }

        internal static object Member(object o, string name)
        {
            var t = o.GetType();
            var f = t.GetField(name);
            if (f != null) return f.GetValue(o);
            var p = t.GetProperty(name);
            if (p != null) return p.GetValue(o, null);
            throw new HarnessException("no member " + t.Name + "." + name);
        }
    }

    // ------------------------------------------------------------------ projects

    static class Projects
    {
        /// <summary>
        /// Loads a .fbproject without a window. FrostyProject.Load runs its body inside
        /// FrostyTaskWindow.Show (a WPF dialog that cannot be built headless), so this repeats
        /// Load/InternalLoad's header checks and then calls the private LoadTaskBody with a
        /// never-shown FrostyTaskWindow (its Update only sets two fields).
        /// </summary>
        internal static Frosty.Core.FrostyProject Open(string path)
        {
            var project = new Frosty.Core.FrostyProject();
            if (!File.Exists(path)) return project;
            EbxWriterUnblock.EnsureTypeTablesRepaired();
            var t = typeof(Frosty.Core.FrostyProject);
            Field(t, "filename").SetValue(project, path);
            var mig = t.GetField("requiresSchemaMigrationBackup", AnyField);
            if (mig != null) mig.SetValue(project, false);

            ulong magic = Convert.ToUInt64(Field(t, "Magic").GetValue(null));
            using (var reader = new NativeReader(new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read)))
            {
                if (reader.ReadULong() != magic)
                    throw new HarnessException("not a current-format .fbproject (legacy projects are not supported headless): " + path);
                uint version = reader.ReadUInt();
                Field(t, "projectVersion").SetValue(project, version);
                uint current = Convert.ToUInt32(Field(t, "FormatVersion").GetValue(null));
                if (version != current)
                    throw new HarnessException("project format version " + version + " != editor's " + current + "; open and re-save it in MMC Editor first");
                string profile = reader.ReadNullTerminatedString();
                Field(t, "gameProfile").SetValue(project, profile);
                if (!string.Equals(profile, ProfilesLibrary.ProfileName, StringComparison.OrdinalIgnoreCase))
                    throw new HarnessException("project is for profile " + profile + ", not " + ProfilesLibrary.ProfileName);

                var task = (Frosty.Core.Windows.FrostyTaskWindow)FormatterServices.GetUninitializedObject(typeof(Frosty.Core.Windows.FrostyTaskWindow));
                var body = t.GetMethod("LoadTaskBody", BindingFlags.NonPublic | BindingFlags.Instance);
                if (body == null) throw new HarnessException("FrostyProject.LoadTaskBody not found (editor version changed?)");
                body.Invoke(project, new object[] { reader, task });
            }
            Console.Error.WriteLine("harness: loaded project " + path + " (modified assets: " + Boot.Am.GetModifiedCount() + ")");
            return project;
        }

        const BindingFlags AnyField = BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Instance | BindingFlags.Static;

        static FieldInfo Field(Type t, string name)
        {
            var f = t.GetField(name, AnyField);
            if (f == null) throw new HarnessException("FrostyProject." + name + " not found (editor version changed?)");
            return f;
        }

        internal static void Save(Frosty.Core.FrostyProject project, string path)
        {
            EbxWriterUnblock.EnsureTypeTablesRepaired();
            var dir = Path.GetDirectoryName(Path.GetFullPath(path));
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            project.Save(path, true);
        }
    }

    // ------------------------------------------------------------------ commands

    static class Commands
    {
        const string Usage =
            "usage: MmcHarness <command> ...\n" +
            "  info\n" +
            "  export-res <asset-name-or-hex-rid> <out.bin>\n" +
            "  find <pattern> [--kind ebx|res|chunk|legacy] [--limit N]\n" +
            "  bundles [pattern] [--limit N]\n" +
            "  export-legacy <legacy/file/path> <out.bin>\n" +
            "  import-legacy <project.fbproject> <legacy/file/path> <in.bin>\n" +
            "  export-texture <asset> <out.png|out.dds|out.tga> [--project P]\n" +
            "  import-texture <project.fbproject> <asset> <in.png|in.dds|in.tga> [--raw]\n" +
            "  ebx-dump <asset> <out.json> [--project P]\n" +
            "  ebx-diag <asset> [--project P] [--out diag.json]\n" +
            "  hud-away-probe <project.fbproject> <mu/research/afc-hud> <comma-separated-afc-ids> [--rebuild]\n" +
            "  hud-conference-route <project.fbproject> <mu/presentation/afc-hud> <comma-separated-afc-ids> [--rebuild] [--wrapper-shape-check]\n" +
            "  presentation-network-route <project.fbproject> <channel> <cbs-hud> <fox-hud> <tnf-hud> <snf-hud> <mnf-hud> <cbs-watermark> <fox-watermark> <comma-separated-afc-ids>\n" +
            "  banner-route <project.fbproject> <channel> <chooser> <cbs-banner-clones-csv> <compact-pairs-csv>\n" +
            "  ebx-clone <project.fbproject> <source> <mu/presentation/dest|mu/research/dest>\n" +
            "  ebx-rewire <project.fbproject> <asset> <from-asset> <to-asset> [--allow-none]\n" +
            "  texture-clone <project.fbproject> <source-ebx> <mu/presentation/dest|mu/research/dest> [--res NAME] [--bundle B[,B]]\n" +
            "  res-clone <project.fbproject> <source-ebx> <mu/presentation/dest|mu/research/dest> [--res NAME] [--bundle B[,B]] [--zero-meta] [--register-font] [--in FILE] [--in-sha256 HEX]\n" +
            "  import-res <project.fbproject> <dest-asset-or-res-name> --in FILE --res-type 0x<code> [--bundle B[,B]] [--meta-hex HEX]\n" +
            "  import-cas <project.fbproject> <asset> --in FILE [--kind ebx|chunk|res] [--bundle B[,B]] [--chunk-guid GUID]\n" +
            "  ebx-set <project.fbproject> <asset> <field.path[0].x> <value>\n" +
            "  ebx-set-batch <project.fbproject> <ops.tsv>   (lines: asset<TAB>path<TAB>value; one boot, one save)\n" +
            "  duplicate-face <project.fbproject> <source-head-folder> <LastFirst_N>\n" +
            "  export-mesh <mesh-asset> <out.fbx> [--single-lod] [--skeleton NAME] [--version 2012] [--units centimeters]\n" +
            "  export-mod <project.fbproject> <out.fbmod> --title T --author A --version V [--category C] [--description D] [--legacy]\n" +
            "\n" +
            "  --allow-original-file PATH  (global, D35) enumerated original-identity write targets, one exact\n" +
            "                              path per line; without it every clone destination must be under\n" +
            "                              mu/presentation/ or mu/research/";

        internal static JObj Dispatch(string[] args)
        {
            if (args.Length == 0 || args[0] == "-h" || args[0] == "--help" || args[0] == "help")
                throw new HarnessException(Usage);
            var opts = new Dictionary<string, string>();
            var flags = new HashSet<string>();
            var pos = new List<string>();
            for (int i = 1; i < args.Length; i++)
            {
                var a = args[i];
                if (a == "--raw" || a == "--rebuild" || a == "--legacy" || a == "--single-lod" ||
                    a == "--register-font" || a == "--zero-meta" || a == "--allow-none" ||
                    a == "--wrapper-shape-check") { flags.Add(a); continue; }
                if (a.StartsWith("--") && a.Length > 2)
                {
                    if (i + 1 >= args.Length) throw new HarnessException("missing value for " + a);
                    opts[a.Substring(2)] = args[++i];
                    continue;
                }
                pos.Add(a);
            }
            // D35 global option: an explicit, enumerated allow-list of original EA write targets.
            var allowOriginalFile = Opt(opts, "allow-original-file", null);
            if (allowOriginalFile != null) LoadOriginalIdentityAllowList(allowOriginalFile);
            switch (args[0])
            {
                case "info": Need(pos, 0, "info"); return Info();
                case "export-res": Need(pos, 2, "export-res <asset-name-or-hex-rid> <out.bin>"); return ExportRes(pos[0], pos[1]);
                case "export-legacy": Need(pos, 2, "export-legacy <legacy/file/path> <out.bin>"); return ExportLegacy(pos[0], pos[1]);
                case "import-legacy": Need(pos, 3, "import-legacy <project> <legacy/file/path> <in.bin>"); return ImportLegacy(pos[0], pos[1], pos[2]);
                case "find": Need(pos, 1, "find <pattern>"); return Find(pos[0], Opt(opts, "kind", null), int.Parse(Opt(opts, "limit", "200")));
                case "bundles": return Bundles(pos.Count == 0 ? "" : pos[0], int.Parse(Opt(opts, "limit", "200")));
                case "export-texture": Need(pos, 2, "export-texture <asset> <out>"); return ExportTexture(pos[0], pos[1], Opt(opts, "project", null));
                case "import-texture": Need(pos, 3, "import-texture <project> <asset> <in>"); return ImportTexture(pos[0], pos[1], pos[2], flags.Contains("--raw"));
                case "ebx-dump": Need(pos, 2, "ebx-dump <asset> <out.json>"); return EbxDump(pos[0], pos[1], Opt(opts, "project", null));
                case "ebx-diag": Need(pos, 1, "ebx-diag <asset> [--project P] [--out diag.json]"); return EbxDiag(pos[0], Opt(opts, "project", null), Opt(opts, "out", null));
                case "hud-away-probe": Need(pos, 3, "hud-away-probe <project> <mu/research/afc-hud> <afc-ids>"); return HudAwayProbe(pos[0], pos[1], pos[2], flags.Contains("--rebuild"));
                case "hud-conference-route": Need(pos, 3, "hud-conference-route <project> <mu/presentation/afc-hud> <afc-ids> [--rebuild] [--wrapper-shape-check]"); return HudConferenceRoute(pos[0], pos[1], pos[2], flags.Contains("--rebuild"), flags.Contains("--wrapper-shape-check"));
                case "presentation-network-route":
                    Need(pos, 10, "presentation-network-route <project> <channel> <cbs-hud> <fox-hud> <tnf-hud> <snf-hud> <mnf-hud> <cbs-watermark> <fox-watermark> <afc-ids>");
                    return PresentationNetworkRoute(pos[0], pos[1], pos[2], pos[3], pos[4], pos[5], pos[6], pos[7], pos[8], pos[9]);
                case "banner-route":
                    Need(pos, 5, "banner-route <project> <channel> <chooser> <cbs-banner-clones-csv> <compact-pairs-csv>");
                    return BannerRoute(pos[0], pos[1], pos[2], pos[3], pos[4]);
                case "ebx-clone": Need(pos, 3, "ebx-clone <project> <source> <mu/presentation/dest|mu/research/dest>"); return EbxClone(pos[0], pos[1], pos[2]);
                case "ebx-rewire": Need(pos, 4, "ebx-rewire <project> <asset> <from-asset> <to-asset>"); return EbxRewire(pos[0], pos[1], pos[2], pos[3], flags.Contains("--allow-none"));
                case "texture-clone":
                    Need(pos, 3, "texture-clone <project> <source-ebx> <mu/presentation/dest|mu/research/dest>");
                    return CloneWithResource(pos[0], pos[1], pos[2], Opt(opts, "res", null), Opt(opts, "bundle", null), true, false, false, null, null);
                case "res-clone":
                    Need(pos, 3, "res-clone <project> <source-ebx> <mu/presentation/dest|mu/research/dest>");
                    return CloneWithResource(pos[0], pos[1], pos[2], Opt(opts, "res", null), Opt(opts, "bundle", null), false,
                        flags.Contains("--zero-meta"), flags.Contains("--register-font"),
                        Opt(opts, "in", null), Opt(opts, "in-sha256", null));
                case "import-res":
                    Need(pos, 2, "import-res <project> <dest-asset-or-res-name> --in FILE --res-type 0x<code>");
                    if (!opts.ContainsKey("in")) throw new HarnessException("import-res needs --in FILE");
                    if (!opts.ContainsKey("res-type")) throw new HarnessException("import-res needs --res-type 0x<code>");
                    return ImportRes(pos[0], pos[1], Opt(opts, "in", null), Opt(opts, "res-type", null),
                        Opt(opts, "bundle", null), Opt(opts, "meta-hex", null));
                case "import-cas":
                    Need(pos, 2, "import-cas <project> <asset> --in FILE");
                    if (!opts.ContainsKey("in")) throw new HarnessException("import-cas needs --in FILE");
                    return ImportCas(pos[0], pos[1], Opt(opts, "in", null), Opt(opts, "kind", null),
                        Opt(opts, "bundle", null), Opt(opts, "chunk-guid", null));
                case "ebx-set": Need(pos, 4, "ebx-set <project> <asset> <path> <value>"); return EbxSet(pos[0], pos[1], pos[2], pos[3]);
                case "ebx-set-batch": Need(pos, 2, "ebx-set-batch <project> <ops.tsv>"); return EbxSetBatch(pos[0], pos[1]);
                case "duplicate-face": Need(pos, 3, "duplicate-face <project> <source-head-folder> <LastFirst_N>"); return FaceDuplicate.Run(pos[0], pos[1], pos[2]);
                case "export-mesh": Need(pos, 2, "export-mesh <mesh-asset> <out.fbx>"); return MeshExport.Run(pos[0], pos[1], flags.Contains("--single-lod"), opts);
                case "export-mod":
                    Need(pos, 2, "export-mod <project> <out.fbmod> --title T --author A --version V");
                    foreach (var k in new[] { "title", "author", "version" })
                        if (!opts.ContainsKey(k)) throw new HarnessException("export-mod needs --" + k);
                    return ExportMod(pos[0], pos[1], opts, flags.Contains("--legacy"));
                default: throw new HarnessException("unknown command '" + args[0] + "'\n" + Usage);
            }
        }

        static void Need(List<string> pos, int n, string usage)
        {
            if (pos.Count != n) throw new HarnessException("expected " + n + " argument(s): " + usage);
        }

        static string Opt(Dictionary<string, string> o, string k, string def)
        {
            string v; return o.TryGetValue(k, out v) ? v : def;
        }

        static string Norm(string assetName)
        {
            return assetName.Replace('\\', '/').Trim().TrimStart('/');
        }

        static EbxAssetEntry Ebx(string name)
        {
            var e = Boot.Am.GetEbxEntry(Norm(name));
            if (e == null) throw new HarnessException("no ebx asset named " + name);
            return e;
        }

        // ---- info
        static JObj Info()
        {
            Boot.Start();
            var r = new JObj().Set("ok", true);
            var exe = Path.Combine(Program.EditorDir, "MMCEditor.exe");
            r.Set("editor_dir", Program.EditorDir);
            r.Set("editor_version", File.Exists(exe) ? FileVersionInfo.GetVersionInfo(exe).FileVersion : null);
            r.Set("profile", ProfilesLibrary.ProfileName);
            r.Set("profile_display_name", ProfilesLibrary.DisplayName);
            r.Set("data_version", ProfilesLibrary.DataVersion);
            r.Set("game_dir", Program.GameDir);
            r.Set("game_build", Boot.Fs.Head);
            r.Set("game_base", Boot.Fs.Base);
            r.Set("catalogs", Boot.Fs.CatalogCount);
            r.Set("ebx_count", Boot.Am.GetEbxCount());
            r.Set("must_add_chunks", ProfilesLibrary.MustAddChunks);
            r.Set("requires_key", ProfilesLibrary.RequiresKey);
            r.Set("key_file", Boot.KeyFile);
            r.Set("key_file_present", Boot.KeyFile != null && File.Exists(Boot.KeyFile));
            r.Set("key_source", Boot.KeySource);   // editor_builtin, key_file or none; never the key itself
            r.Set("initfs_files", Boot.Fs.EnumerateFilesInMemoryFs().Count());
            r.Set("ebx_readable", Boot.InitfsLoaded);
            // The 20-byte game-layout fingerprint (MOD_REVERSE_ENGINEERING §2.1) follows the build
            // number in the editor's cache header: magic(8) version(4) ?(4) build(4) fingerprint(20).
            var cache = Path.Combine(Program.EditorDir, "Caches", ProfilesLibrary.CacheName + ".cache");
            if (File.Exists(cache))
            {
                var head = new byte[40];
                using (var fsr = new FileStream(cache, FileMode.Open, FileAccess.Read, FileShare.ReadWrite)) fsr.Read(head, 0, 40);
                r.Set("cache_build", BitConverter.ToUInt32(head, 16));
                r.Set("fingerprint", BitConverter.ToString(head, 20, 20).Replace("-", "").ToLowerInvariant());
            }
            r.Set("harness_version", "1.0");
            return r;
        }

        // ---- find
        static JObj Find(string pattern, string kind, int limit)
        {
            if (kind != null && kind != "ebx" && kind != "res" && kind != "chunk" && kind != "legacy")
                throw new HarnessException("--kind must be ebx, res, chunk or legacy");
            if (kind == "legacy") return FindLegacy(pattern, limit);
            Boot.Start();
            Func<string, bool> match = MakeMatcher(pattern);
            var hits = new List<object>();
            int total = 0;
            if (kind == null || kind == "ebx")
                foreach (var e in Boot.Am.EnumerateEbx("", false, false, true, ""))
                    if (match(e.Name)) { total++; if (hits.Count < limit) hits.Add(new JObj().Set("name", e.Name).Set("kind", "ebx").Set("type", e.Type)); }
            if (kind == null || kind == "res")
                foreach (var e in Boot.Am.EnumerateRes(0, false, ""))
                    if (match(e.Name)) { total++; if (hits.Count < limit) hits.Add(new JObj().Set("name", e.Name).Set("kind", "res").Set("type", e.Type).Set("res_rid", e.ResRid.ToString("x16"))); }
            if (kind == null || kind == "chunk")
                foreach (var e in Boot.Am.EnumerateChunks(false))
                    if (match(e.Id.ToString())) { total++; if (hits.Count < limit) hits.Add(new JObj().Set("name", e.Id.ToString()).Set("kind", "chunk").Set("type", null)); }
            return new JObj().Set("ok", true).Set("pattern", pattern).Set("count", total).Set("truncated", total > hits.Count).Set("matches", hits);
        }

        // Legacy files only on --kind legacy: registering the legacy manager adds its own load time.
        static JObj FindLegacy(string pattern, int limit)
        {
            Boot.WantLegacy = true;
            Boot.Start();
            Func<string, bool> match = MakeMatcher(pattern);
            var hits = new List<object>();
            int total = 0;
            foreach (var e in Boot.Am.EnumerateCustomAssets("legacy", false))
                if (match(e.Name)) { total++; if (hits.Count < limit) hits.Add(new JObj().Set("name", e.Name).Set("kind", "legacy").Set("type", e.Type)); }
            return new JObj().Set("ok", true).Set("pattern", pattern).Set("count", total).Set("truncated", total > hits.Count)
                .Set("legacy_manager", Boot.LegacyManager).Set("matches", hits);
        }

        // Vanilla legacy file read only (Lua, XML, JSON, .ast, ...); no project loading or asset mutation.
        static JObj ExportLegacy(string path, string outPath)
        {
            Boot.WantLegacy = true;
            Boot.Start();
            var entry = Boot.Am.GetCustomAssetEntry("legacy", Norm(path));
            if (entry == null) throw new HarnessException("legacy file not found: " + path + " (legacy manager " + Boot.LegacyManager + ")");
            var dir = Path.GetDirectoryName(Path.GetFullPath(outPath));
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            using (var input = Boot.Am.GetCustomAsset("legacy", entry))
            using (var output = File.Create(outPath))
            {
                if (input == null) throw new HarnessException("legacy file has no data: " + entry.Name);
                input.CopyTo(output);
            }
            return new JObj().Set("ok", true).Set("path", entry.Name).Set("type", entry.Type).Set("out", outPath)
                .Set("size", new FileInfo(outPath).Length).Set("legacy_manager", Boot.LegacyManager);
        }

        // Replaces one existing vanilla legacy file in a project (loaded if it exists, new otherwise)
        // through AssetManager.ModifyCustomAsset, the call MMC Editor's legacy Import makes, then saves.
        // Only an existing legacy path can be replaced; nothing is added.
        static JObj ImportLegacy(string projectPath, string path, string inPath)
        {
            if (!File.Exists(inPath)) throw new HarnessException("input not found: " + inPath);
            Boot.WantLegacy = true;
            Boot.Start();
            // vanilla size first: once the project loads, GetCustomAsset returns the project's copy
            var entry = Boot.Am.GetCustomAssetEntry("legacy", Norm(path));
            if (entry == null) throw new HarnessException("legacy file not found: " + path + " (legacy manager " + Boot.LegacyManager + ")");
            long vanilla;
            using (var input = Boot.Am.GetCustomAsset("legacy", entry)) { vanilla = input == null ? -1 : input.Length; }
            var project = Projects.Open(projectPath);
            var data = File.ReadAllBytes(inPath);
            Boot.Am.ModifyCustomAsset("legacy", entry.Name, data);
            Projects.Save(project, projectPath);
            string sha;
            using (var h = System.Security.Cryptography.SHA256.Create())
                sha = BitConverter.ToString(h.ComputeHash(data)).Replace("-", "").ToLowerInvariant();
            return new JObj().Set("ok", true).Set("project", projectPath).Set("path", entry.Name).Set("type", entry.Type)
                .Set("in", inPath).Set("size", data.Length).Set("vanilla_size", vanilla).Set("sha256", sha)
                .Set("modified_legacy", LegacyModifiedCount()).Set("legacy_manager", Boot.LegacyManager);
        }

        static int LegacyModifiedCount()
        {
            return Boot.LegacyManager == null ? 0 : Boot.Am.EnumerateCustomAssets("legacy", true).Count();
        }

        // Bundle names and the ids GetBundleId resolves, so a placement can be named before a clone
        // (the asset manager's bundle ids are its own indices; a mod header numbers bundles itself).
        static JObj Bundles(string pattern, int limit)
        {
            Boot.Start();
            var matcher = MakeMatcher(pattern);
            var found = new List<object>();
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            bool truncated = false;
            foreach (var type in new[] { BundleType.None, BundleType.BlueprintBundle, BundleType.SharedBundle, BundleType.SubLevel })
            {
                foreach (var entry in Boot.Am.EnumerateBundles(type, false))
                {
                    if (!matcher(entry.Name) || !seen.Add(entry.Name)) continue;
                    if (found.Count >= limit) { truncated = true; break; }
                    found.Add(new JObj().Set("name", entry.Name).Set("bundle_id", Boot.Am.GetBundleId(entry.Name))
                        .Set("type", entry.Type.ToString()));
                }
                if (truncated) break;
            }
            return new JObj().Set("ok", true).Set("pattern", pattern).Set("count", found.Count)
                .Set("truncated", truncated).Set("bundles", found);
        }

        static Func<string, bool> MakeMatcher(string pattern)
        {
            var p = Norm(pattern).ToLowerInvariant();
            if (p.IndexOfAny(new[] { '*', '?' }) < 0) return s => s != null && s.ToLowerInvariant().Contains(p);
            var rx = new System.Text.RegularExpressions.Regex("^" + System.Text.RegularExpressions.Regex.Escape(p).Replace("\\*", ".*").Replace("\\?", ".") + "$");
            return s => s != null && rx.IsMatch(s.ToLowerInvariant());
        }

        // ---- textures
        static Texture LoadTexture(EbxAssetEntry ebx, out ResAssetEntry res)
        {
            res = Boot.Am.GetResEntry(ebx.Name);
            if (res == null)
            {
                // Fall back to the TextureAsset's Resource field (a ResourceRef, implicitly a ulong).
                var root = Boot.Am.GetEbx(ebx, false).RootObject;
                var prop = root.GetType().GetProperty("Resource");
                if (prop != null)
                {
                    var rr = prop.GetValue(root, null);
                    var conv = rr.GetType().GetMethods(BindingFlags.Public | BindingFlags.Static).FirstOrDefault(m => m.Name == "op_Implicit" && m.ReturnType == typeof(ulong));
                    if (conv != null) res = Boot.Am.GetResEntry((ulong)conv.Invoke(null, new[] { rr }));
                }
            }
            if (res == null) throw new HarnessException(ebx.Name + " has no texture resource (is it a TextureAsset?)");
            return Boot.Am.GetResAs<Texture>(res, null);
        }

        static JObj TexInfo(Texture t)
        {
            return new JObj().Set("width", t.Width).Set("height", t.Height).Set("depth", t.Depth)
                .Set("mips", t.MipCount).Set("first_mip", t.FirstMip).Set("format", t.PixelFormat)
                .Set("type", t.Type.ToString()).Set("flags", (int)t.Flags).Set("chunk", t.ChunkId.ToString());
        }

        static void OpenOptionalProject(string projectPath)
        {
            if (projectPath == null) return;
            if (!File.Exists(projectPath)) throw new HarnessException("project not found: " + projectPath);
            Projects.Open(projectPath);
        }

        static JObj ExportTexture(string asset, string outPath, string projectPath)
        {
            Boot.Start();
            OpenOptionalProject(projectPath);
            var ebx = Ebx(asset);
            ResAssetEntry res;
            var tex = LoadTexture(ebx, out res);
            var ext = Path.GetExtension(outPath).ToLowerInvariant();
            if (ext != ".png" && ext != ".dds" && ext != ".tga" && ext != ".hdr")
                throw new HarnessException("export-texture writes .png, .dds, .tga or .hdr, not " + ext);
            var dir = Path.GetDirectoryName(Path.GetFullPath(outPath));
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            new TexturePlugin.TextureExporter().Export(tex, outPath, "*" + ext);
            if (!File.Exists(outPath)) throw new HarnessException("TextureExporter wrote nothing to " + outPath);
            return new JObj().Set("ok", true).Set("asset", ebx.Name).Set("out", outPath)
                .Set("bytes", new FileInfo(outPath).Length).Set("texture", TexInfo(tex));
        }

        static JObj ImportTexture(string projectPath, string asset, string inPath, bool raw)
        {
            Boot.Start();
            if (!File.Exists(inPath)) throw new HarnessException("input not found: " + inPath);
            var project = Projects.Open(projectPath);
            var ebx = Ebx(asset);
            ResAssetEntry res;
            var orig = LoadTexture(ebx, out res);
            var before = TexInfo(orig);
            var note = TextureImport.Import(orig, ebx, res, inPath, raw);
            Projects.Save(project, projectPath);
            var newTex = Boot.Am.GetResAs<Texture>(res, null);
            return new JObj().Set("ok", true).Set("project", projectPath).Set("asset", ebx.Name)
                .Set("input", inPath).Set("original", before).Set("imported", TexInfo(newTex)).Set("note", note)
                .Set("modified_assets", Boot.Am.GetModifiedCount());
        }

        // Vanilla resource read only; no project loading or asset mutation.
        static JObj ExportRes(string asset, string outPath)
        {
            Boot.Start();
            var entry = Boot.Am.GetResEntry(asset);
            ulong rid;
            if (entry == null && ulong.TryParse(asset.StartsWith("0x", StringComparison.OrdinalIgnoreCase) ? asset.Substring(2) : asset,
                NumberStyles.HexNumber, CultureInfo.InvariantCulture, out rid)) entry = Boot.Am.GetResEntry(rid);
            if (entry == null) throw new HarnessException("resource not found: " + asset);
            var dir = Path.GetDirectoryName(Path.GetFullPath(outPath));
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            using (var input = Boot.Am.GetRes(entry))
            using (var output = File.Create(outPath)) input.CopyTo(output);
            return new JObj().Set("ok", true).Set("asset", entry.Name).Set("res_rid", entry.ResRid.ToString("x16"))
                .Set("out", outPath).Set("size", new FileInfo(outPath).Length);
        }

        // ---- ebx
        static JObj EbxDump(string asset, string outPath, string projectPath)
        {
            Boot.Start();
            Boot.RequireInitfs();
            OpenOptionalProject(projectPath);
            var entry = Ebx(asset);
            var ebx = Boot.Am.GetEbx(entry, false);
            var d = new EbxDumper();
            var root = d.Dump(ebx.RootObject, "");
            var doc = new JObj().Set("asset", entry.Name).Set("type", entry.Type)
                .Set("file_guid", ebx.FileGuid.ToString()).Set("object_count", ebx.Objects.Count())
                .Set("dependencies", ebx.Dependencies.Select(g => g.ToString()).ToArray())
                .Set("bundle_ids", entry.Bundles.Concat(entry.AddedBundles).Except(entry.RemBundles).Distinct().ToArray())
                .Set("color_fields", d.ColorFields).Set("root", root);
            var dir = Path.GetDirectoryName(Path.GetFullPath(outPath));
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            File.WriteAllText(outPath, Json.Write(doc, true), new UTF8Encoding(false));
            return new JObj().Set("ok", true).Set("asset", entry.Name).Set("type", entry.Type).Set("out", outPath)
                .Set("fields", d.FieldCount).Set("color_fields", d.ColorFields.Take(50).ToList())
                .Set("color_field_count", d.ColorFields.Count);
        }

        internal static bool IsAllowedOwnedPrefix(string path)
        {
            if (string.IsNullOrEmpty(path)) return false;
            var parts = path.Split('/');
            for (int i = 0; i < parts.Length; i++)
                if (parts[i].Length == 0 || parts[i] == "." || parts[i] == "..") return false;
            return path.StartsWith("mu/presentation/", StringComparison.OrdinalIgnoreCase)
                || path.StartsWith("mu/research/", StringComparison.OrdinalIgnoreCase);
        }

        /// <summary>
        /// D35: the exact original EA paths this run may write, loaded from an explicit
        /// enumerated allow-list (<c>--allow-original-file PATH</c>, one path per line). It is a
        /// set of names, never a prefix or a wildcard: D35 lets the 17 hud_selective
        /// original-identity destinations (5 font RES, 12 CBS textures) be shipped at their
        /// original paths, and every other write stays under mu/presentation/ or mu/research/.
        /// The list is generated by tools/presentation_builder from the manifest's
        /// identity_mode == "original_identity" specs and recorded in that build's qa.csv.
        /// </summary>
        static readonly HashSet<string> AllowedOriginalIdentity = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        internal static bool IsAllowedOriginalIdentity(string path)
        {
            if (string.IsNullOrEmpty(path)) return false;
            return AllowedOriginalIdentity.Contains(Norm(path).ToLowerInvariant());
        }

        /// <summary>A write target is allowed when it is under an owned prefix or is one of the
        /// exact original-identity paths this run was handed. Everything else is refused.</summary>
        internal static bool IsAllowedWriteTarget(string path)
        {
            return IsAllowedOwnedPrefix(path) || IsAllowedOriginalIdentity(path);
        }

        /// <summary>M-6187 N1 / D35 / M-6194: an in-place edit of an enumerated exact EA path is
        /// permitted only when that exact path is on this run's --allow-original-file list.</summary>
        internal static void RequireAllowedOriginalIdentity(string path, string verb)
        {
            if (!IsAllowedOriginalIdentity(path))
                throw new HarnessException("--allow-original-file: " + path + " is not on the enumerated exact-path allow-list required by " + verb + " (D35/M-6194)");
        }

        /// <summary>Load the enumerated D35 allow-list. Refuses wildcards and traversal entries so a
        /// list can never act as a prefix rule.</summary>
        static int LoadOriginalIdentityAllowList(string path)
        {
            if (string.IsNullOrEmpty(path) || !File.Exists(path))
                throw new HarnessException("--allow-original-file: no such file: " + path);
            int added = 0;
            foreach (var raw in File.ReadAllLines(path))
            {
                var line = raw.Trim();
                if (line.Length == 0 || line.StartsWith("#", StringComparison.Ordinal)) continue;
                if (line.IndexOf('*') >= 0 || line.IndexOf('?') >= 0)
                    throw new HarnessException("--allow-original-file: wildcards are not allowed (D35 names exact paths): " + line);
                var norm = Norm(line).ToLowerInvariant();
                var parts = norm.Split('/');
                for (int i = 0; i < parts.Length; i++)
                    if (parts[i].Length == 0 || parts[i] == "." || parts[i] == "..")
                        throw new HarnessException("--allow-original-file: unsafe path: " + line);
                if (AllowedOriginalIdentity.Add(norm)) added++;
            }
            return added;
        }

        /// <summary>
        /// Wave-0 3487906 EBX writer diagnostic: probes EbxWriterRiff.GetClass(Guid), TypeLibrary,
        /// SharedTypeDescriptors, every object type, and every BoxedValueRef on the target asset,
        /// plus tests the runtime writer-unblock paths without mutating any project.
        /// </summary>
        static JObj EbxDiag(string asset, string projectPath, string outPath)
        {
            Boot.Start();
            Boot.RequireInitfs();
            OpenOptionalProject(projectPath);
            var entry = Ebx(asset);
            var ebx = Boot.Am.GetEbx(entry, false);
            var report = EbxWriterUnblock.DiagnoseAsset(entry, ebx);
            report.Set("ok", true);
            if (!string.IsNullOrEmpty(projectPath)) report.Set("project", projectPath);
            if (!string.IsNullOrEmpty(outPath))
            {
                var dir = Path.GetDirectoryName(Path.GetFullPath(outPath));
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                File.WriteAllText(outPath, Json.Write(report, true), new UTF8Encoding(false));
                report.Set("out", outPath);
            }
            return report;
        }

        static void SdkSet(object obj, string name, object value)
        {
            var prop = obj.GetType().GetProperty(name);
            if (prop == null || !prop.CanWrite) throw new HarnessException("SDK field unavailable: " + name);
            prop.SetValue(obj, value, null);
        }

        static object SdkCopy(object template)
        {
            var obj = Activator.CreateInstance(template.GetType());
            foreach (var p in EbxReflect.Fields(template.GetType()).Where(p => p.CanWrite))
                p.SetValue(obj, p.GetValue(template, null), null);
            return obj;
        }

        static int Pin(string name)
        {
            uint hash = 5381;
            foreach (char c in name) hash = unchecked(hash * 33) ^ c;
            return unchecked((int)hash);
        }

        // Fixed, build-checked research graph. Only the Standard HUD input is replaced.
        static JObj HudAwayProbe(string projectPath, string variantName, string afcCsv, bool rebuild)
        {
            if (!Norm(variantName).StartsWith("mu/research/", StringComparison.OrdinalIgnoreCase))
                throw new HarnessException("AFC HUD must be an added research blueprint");
            var afc = new HashSet<int>(afcCsv.Split(',').Select(x => int.Parse(x, CultureInfo.InvariantCulture)));
            if (afc.Count != 16 || afc.Any(x => x < 1 || x > 32))
                throw new HarnessException("research AFC lookup requires 16 unique presentation IDs in 1..32");
            Boot.Start(); Boot.RequireInitfs();
            if (Boot.Fs.Head != 3468304) throw new HarnessException("away probe is verified only for game build 3468304");
            var project = Projects.Open(projectPath);
            var variantEntry = Ebx(variantName);
            if (!variantEntry.IsAdded || variantEntry.Type != "RimeWidgetBlueprint")
                throw new HarnessException("variant must be an added RimeWidgetBlueprint in this project");
            var variant = Boot.Am.GetEbx(variantEntry, false);
            var mh = Boot.Am.GetEbx(Ebx("UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_MH"), false);
            var variantIface = ((FrostySdk.Ebx.PointerRef)Boot.Member(variant.RootObject, "Interface")).Internal;
            var mhIface = ((FrostySdk.Ebx.PointerRef)Boot.Member(mh.RootObject, "Interface")).Internal;
            var variantPins = ((IList)Boot.Member(variantIface, "Fields")).Cast<object>().Select(f => (int)Boot.Member(f, "Id"));
            var mhPins = ((IList)Boot.Member(mhIface, "Fields")).Cast<object>().Select(f => (int)Boot.Member(f, "Id"));
            if (!variantPins.SequenceEqual(mhPins)) throw new HarnessException("variant must preserve the full standard HUD interface");
            var entry = Ebx("UI/Screen/InGame/ScoreHud/ScoreHudWrapper");
            // Explicitly regenerate only this command's native wrapper in an offline research project.
            if (rebuild) Boot.Am.RevertAsset(entry);
            var asset = Boot.Am.GetEbx(entry, false);
            var root = asset.RootObject;
            var widget = ((FrostySdk.Ebx.PointerRef)Boot.Member(root, "Object")).Internal;
            var components = (IList)Boot.Member(widget, "Components");
            var iface = ((FrostySdk.Ebx.PointerRef)Boot.Member(root, "Interface")).Internal;
            var fields = (IList)Boot.Member(iface, "Fields");
            var properties = (IList)Boot.Member(root, "PropertyConnections");
            var events = (IList)Boot.Member(root, "EventConnections");
            if (components.Count != 25) throw new HarnessException("unexpected native wrapper shape; research graph refused");
            var mainSelect = ((FrostySdk.Ebx.PointerRef)components[8]).Internal;
            var converter = ((FrostySdk.Ebx.PointerRef)components[3]).Internal;
            var switchTemplate = ((FrostySdk.Ebx.PointerRef)components[13]).Internal;
            if (mainSelect.GetType().Name != "SelectObjectEntityData" || switchTemplate.GetType().Name != "IntegerSwitchCaseEntityData")
                throw new HarnessException("unexpected wrapper component types");
            int standardPin = Pin("ScoreHud_MaddenHero"), afcFieldPin = Pin("MuAfcHud");
            var nativeBindings = properties.Cast<object>().Where(p =>
                ReferenceEquals(((FrostySdk.Ebx.PointerRef)Boot.Member(p, "Target")).Internal, mainSelect) &&
                (int)Boot.Member(p, "TargetFieldId") == standardPin).ToList();
            if (nativeBindings.Count != 1) throw new HarnessException("native standard binding is ambiguous");
            var binding = nativeBindings[0];
            int nativeFieldPin = (int)Boot.Member(binding, "SourceFieldId");
            var fieldTemplates = fields.Cast<object>().Where(f => (int)Boot.Member(f, "Id") == nativeFieldPin).ToList();
            if (fieldTemplates.Count != 1 || fields.Cast<object>().Any(f => (int)Boot.Member(f, "Id") == afcFieldPin))
                throw new HarnessException("unexpected wrapper field layout or probe already present");
            var nativeField = fieldTemplates[0];
            var defaultEvents = events.Cast<object>().Where(e =>
                ReferenceEquals(((FrostySdk.Ebx.PointerRef)Boot.Member(e, "Source")).Internal, switchTemplate) &&
                (int)Boot.Member(Boot.Member(e, "TargetEvent"), "Id") == Pin("Default")).ToList();
            if (defaultEvents.Count != 1) throw new HarnessException("native switch default event is ambiguous");
            int defaultCasePin = (int)Boot.Member(Boot.Member(defaultEvents[0], "SourceEvent"), "Id");
            var mhWidget = ((FrostySdk.Ebx.PointerRef)Boot.Member(mh.RootObject, "Object")).Internal;
            var splitterTemplate = ((FrostySdk.Ebx.PointerRef)((IList)Boot.Member(mhWidget, "Components"))[2]).Internal;
            var hashTemplate = ((IList)Boot.Member(splitterTemplate, "FieldHashes"))[0];
            if (Convert.ToUInt32(Boot.Member(hashTemplate, "FieldInfoHash")) != 1337071999)
                throw new HarnessException("TeamId field metadata changed");
            // FrostyBlueprintEditor EntityNode uses a GUID-derived identity mask plus realm port flags.
            // Zero flags disable the new nodes' client event/property participation (v0.5 live failure).
            var usedMasks = new HashSet<uint>(asset.Objects.Where(o => o.GetType().GetProperty("Flags") != null)
                .Select(o => Convert.ToUInt32(Boot.Member(o, "Flags")) & 0x01ffffffu));
            Func<object, object> addNode = template => {
                var node = Activator.CreateInstance(template.GetType());
                Guid guid; uint mask;
                do {
                    guid = Guid.NewGuid(); var bytes = guid.ToByteArray();
                    mask = (uint)(bytes[0] | (bytes[1] << 8) | (bytes[2] << 16));
                } while (mask == 0 || !usedMasks.Add(mask));
                node.GetType().GetMethod("SetInstanceGuid").Invoke(node, new object[] { new FrostySdk.Ebx.AssetClassGuid(guid, -1) });
                SdkSet(node, "Flags", mask | 0x0a000000u); // ClientEvent (bit25) + ClientProperty (bit27).
                asset.AddObject(node, false); components.Add(new FrostySdk.Ebx.PointerRef(node)); return node;
            };
            var select = addNode(mainSelect);
            SdkSet(select, "DynamicInputDataTypeInfoRef", Boot.Member(mainSelect, "DynamicInputDataTypeInfoRef"));
            SdkSet(select, "Realm", Boot.Member(mainSelect, "Realm"));
            var inputs = (IList)Boot.Member(select, "Inputs");
            inputs.Add(new FrostySdk.Ebx.CString("Default")); inputs.Add(new FrostySdk.Ebx.CString("Afc"));
            var splitter = addNode(splitterTemplate);
            SdkSet(splitter, "DataType", Boot.Member(splitterTemplate, "DataType"));
            SdkSet(splitter, "Realm", Boot.Member(splitterTemplate, "Realm"));
            SdkSet(splitter, "RefreshOnPropertyChanged", true); SdkSet(splitter, "RefreshOnInit", true);
            ((IList)Boot.Member(splitter, "FieldHashes")).Add(SdkCopy(hashTemplate));
            var sw = addNode(switchTemplate);
            SdkSet(sw, "Realm", Boot.Member(switchTemplate, "Realm"));
            SdkSet(sw, "TriggerOnStart", true); SdkSet(sw, "TriggerOnPropertyChange", true);
            var cases = (IList)Boot.Member(sw, "Cases");
            // Cases index == case value, avoiding ambiguity in generated case-pin naming.
            for (int i = 0; i <= 32; i++) cases.Add(i);
            var afcField = SdkCopy(nativeField);
            var nativeBox = (FrostySdk.Ebx.BoxedValueRef)Boot.Member(nativeField, "BoxedValue");
            var variantPointer = new FrostySdk.Ebx.PointerRef(new EbxImportReference { FileGuid = variant.FileGuid, ClassGuid = variant.RootInstanceGuid });
            SdkSet(afcField, "Id", afcFieldPin);
            SdkSet(afcField, "BoxedValue", new FrostySdk.Ebx.BoxedValueRef(variantPointer, nativeBox.Type, nativeBox.ArrayType, nativeBox.Category, nativeBox.OriginalTypeRef));
            fields.Add(afcField);
            Action<object, int, object, int> property = (source, sourcePin, target, targetPin) => {
                var p = SdkCopy(binding);
                SdkSet(p, "Source", new FrostySdk.Ebx.PointerRef(source)); SdkSet(p, "Target", new FrostySdk.Ebx.PointerRef(target));
                SdkSet(p, "SourceFieldId", sourcePin); SdkSet(p, "TargetFieldId", targetPin); properties.Add(p);
            };
            property(iface, nativeFieldPin, select, Pin("Default"));
            property(iface, afcFieldPin, select, Pin("Afc"));
            property(converter, unchecked((int)0x6eb96186), splitter, unchecked((int)0x7c7f80f5));
            property(splitter, unchecked((int)0xbff30255), sw, unchecked((int)0x62da2189));
            SdkSet(binding, "Source", new FrostySdk.Ebx.PointerRef(select)); SdkSet(binding, "SourceFieldId", Pin("Out"));
            // PropertyConnection is a struct on some SDKs; replace its list entry explicitly.
            for (int i = 0; i < properties.Count; i++)
                if (ReferenceEquals(properties[i], binding) || (int)Boot.Member(properties[i], "TargetFieldId") == standardPin &&
                    ReferenceEquals(((FrostySdk.Ebx.PointerRef)Boot.Member(properties[i], "Target")).Internal, mainSelect)) { properties[i] = binding; break; }
            Action<int, string> connectEvent = (casePin, choice) => {
                var e = SdkCopy(defaultEvents[0]);
                var sourceSpec = SdkCopy(Boot.Member(e, "SourceEvent")); var targetSpec = SdkCopy(Boot.Member(e, "TargetEvent"));
                SdkSet(sourceSpec, "Id", casePin); SdkSet(targetSpec, "Id", Pin(choice));
                SdkSet(e, "SourceEvent", sourceSpec); SdkSet(e, "TargetEvent", targetSpec);
                SdkSet(e, "Source", new FrostySdk.Ebx.PointerRef(sw)); SdkSet(e, "Target", new FrostySdk.Ebx.PointerRef(select)); events.Add(e);
            };
            connectEvent(defaultCasePin, "Default");
            for (int i = 0; i <= 32; i++) connectEvent(Pin("Case " + i.ToString(CultureInfo.InvariantCulture)), afc.Contains(i) ? "Afc" : "Default");
            asset.Update(); Boot.Am.ModifyEbx(entry.Name, asset); Projects.Save(project, projectPath);
            return new JObj().Set("ok", true).Set("project", projectPath).Set("wrapper", entry.Name)
                .Set("afc_variant", variantEntry.Name).Set("afc_ids", afc.OrderBy(x => x).ToArray())
                .Set("node_client_flags", "ClientEvent|ClientProperty").Set("wrapper_rebuilt", rebuild)
                .Set("components", components.Count).Set("property_connections", properties.Count).Set("event_connections", events.Count)
                .Set("new_field_pin", unchecked((uint)afcFieldPin).ToString("x8")).Set("modified_assets", Boot.Am.GetModifiedCount());
        }

        /// <summary>
        /// Generalized conference-routing graph for ScoreHudWrapper, replacing the 3468304-locked
        /// hud-away-probe. Accepts destinations under mu/presentation/ or mu/research/, validates
        /// build 3487906's native 25-component / 86-property-connection / 130-event wrapper topology
        /// (SelectObjectEntityData, IntegerSwitchCaseEntityData, FieldInfoHash == 1337071999), and
        /// preserves 0x0a000000u (ClientEvent|ClientProperty) node flags. With --wrapper-shape-check,
        /// validates topology and writer readiness without modifying or saving the project.
        /// </summary>
        static JObj HudConferenceRoute(string projectPath, string variantName, string afcCsv, bool rebuild, bool shapeCheckOnly)
        {
            variantName = Norm(variantName);
            if (!IsAllowedWriteTarget(variantName))
                throw new HarnessException("AFC HUD must be an added blueprint under mu/presentation/ or mu/research/ (or an allow-listed original-identity path)");
            RequireAllowedOriginalIdentity("UI/Screen/InGame/ScoreHud/ScoreHudWrapper", "hud-conference-route");
            var afc = new HashSet<int>();
            foreach (var rawId in afcCsv.Split(','))
            {
                int parsed;
                if (!int.TryParse(rawId.Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out parsed))
                    throw new HarnessException("invalid AFC presentation ID: " + rawId);
                afc.Add(parsed);
            }
            if (afc.Count != 16 || afc.Any(x => x < 1 || x > 32))
                throw new HarnessException("AFC conference routing requires 16 unique presentation IDs in 1..32");

            Boot.Start();
            Boot.RequireInitfs();
            Frosty.Core.FrostyProject project = null;
            if (!shapeCheckOnly || File.Exists(projectPath))
                project = Projects.Open(projectPath);

            var mhEntry = Ebx("UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_MH");
            var mh = Boot.Am.GetEbx(mhEntry, false);
            var mhIface = ((FrostySdk.Ebx.PointerRef)Boot.Member(mh.RootObject, "Interface")).Internal;
            var mhPins = ((IList)Boot.Member(mhIface, "Fields")).Cast<object>().Select(f => (int)Boot.Member(f, "Id")).ToList();

            var variantEntry = Boot.Am.GetEbxEntry(variantName);
            EbxAsset variant = null;
            bool variantPresent = variantEntry != null;
            bool variantInterfaceMatch = false;
            if (!shapeCheckOnly)
            {
                if (variantEntry == null) throw new HarnessException("no ebx asset named " + variantName);
                if (!variantEntry.IsAdded || variantEntry.Type != "RimeWidgetBlueprint")
                    throw new HarnessException("variant must be an added RimeWidgetBlueprint in this project");
            }
            if (variantEntry != null && variantEntry.Type == "RimeWidgetBlueprint")
            {
                variant = Boot.Am.GetEbx(variantEntry, false);
                var variantIface = ((FrostySdk.Ebx.PointerRef)Boot.Member(variant.RootObject, "Interface")).Internal;
                var variantPins = ((IList)Boot.Member(variantIface, "Fields")).Cast<object>().Select(f => (int)Boot.Member(f, "Id")).ToList();
                variantInterfaceMatch = variantPins.SequenceEqual(mhPins);
                if (!shapeCheckOnly && !variantInterfaceMatch)
                    throw new HarnessException("variant must preserve the full standard HUD interface");
            }

            var entry = Ebx("UI/Screen/InGame/ScoreHud/ScoreHudWrapper");
            if (rebuild && !shapeCheckOnly) Boot.Am.RevertAsset(entry);
            var asset = Boot.Am.GetEbx(entry, false);
            var root = asset.RootObject;
            var widget = ((FrostySdk.Ebx.PointerRef)Boot.Member(root, "Object")).Internal;
            var components = (IList)Boot.Member(widget, "Components");
            var iface = ((FrostySdk.Ebx.PointerRef)Boot.Member(root, "Interface")).Internal;
            var fields = (IList)Boot.Member(iface, "Fields");
            var properties = (IList)Boot.Member(root, "PropertyConnections");
            var events = (IList)Boot.Member(root, "EventConnections");

            int nativeComponents = components.Count;
            int nativeProperties = properties.Count;
            int nativeEvents = events.Count;
            if (nativeComponents != 25)
                throw new HarnessException("unexpected native ScoreHudWrapper shape: expected 25 components, got " + nativeComponents);
            if (nativeProperties != 86 || nativeEvents != 130)
                throw new HarnessException("unexpected native ScoreHudWrapper connection counts: expected 86 properties / 130 events (build 3487906 baseline), got "
                    + nativeProperties + " / " + nativeEvents);

            int standardPin = Pin("ScoreHud_MaddenHero"), afcFieldPin = Pin("MuAfcHud");
            object mainSelect = null;
            int mainSelectIndex = -1;
            var comp8 = ((FrostySdk.Ebx.PointerRef)components[8]).Internal;
            if (comp8 != null && comp8.GetType().Name == "SelectObjectEntityData")
            {
                mainSelect = comp8;
                mainSelectIndex = 8;
            }
            else
            {
                for (int i = 0; i < components.Count; i++)
                {
                    var c = ((FrostySdk.Ebx.PointerRef)components[i]).Internal;
                    if (c == null || c.GetType().Name != "SelectObjectEntityData") continue;
                    bool targeted = properties.Cast<object>().Any(p =>
                        ReferenceEquals(((FrostySdk.Ebx.PointerRef)Boot.Member(p, "Target")).Internal, c) &&
                        (int)Boot.Member(p, "TargetFieldId") == standardPin);
                    if (targeted)
                    {
                        if (mainSelect != null) throw new HarnessException("multiple SelectObjectEntityData nodes bind ScoreHud_MaddenHero");
                        mainSelect = c;
                        mainSelectIndex = i;
                    }
                }
            }
            if (mainSelect == null || mainSelect.GetType().Name != "SelectObjectEntityData")
                throw new HarnessException("unexpected wrapper component types: SelectObjectEntityData not found");

            object switchTemplate = null;
            int switchIndex = -1;
            var comp13 = ((FrostySdk.Ebx.PointerRef)components[13]).Internal;
            if (comp13 != null && comp13.GetType().Name == "IntegerSwitchCaseEntityData")
            {
                switchTemplate = comp13;
                switchIndex = 13;
            }
            else
            {
                for (int i = 0; i < components.Count; i++)
                {
                    var c = ((FrostySdk.Ebx.PointerRef)components[i]).Internal;
                    if (c == null || c.GetType().Name != "IntegerSwitchCaseEntityData") continue;
                    bool hasDefault = events.Cast<object>().Any(e =>
                        ReferenceEquals(((FrostySdk.Ebx.PointerRef)Boot.Member(e, "Source")).Internal, c) &&
                        (int)Boot.Member(Boot.Member(e, "TargetEvent"), "Id") == Pin("Default"));
                    if (hasDefault)
                    {
                        if (switchTemplate != null) throw new HarnessException("multiple IntegerSwitchCaseEntityData nodes emit Default event");
                        switchTemplate = c;
                        switchIndex = i;
                    }
                }
            }
            if (switchTemplate == null || switchTemplate.GetType().Name != "IntegerSwitchCaseEntityData")
                throw new HarnessException("unexpected wrapper component types: IntegerSwitchCaseEntityData not found");

            var converter = ((FrostySdk.Ebx.PointerRef)components[3]).Internal;
            if (converter == null) throw new HarnessException("wrapper converter component[3] is null");

            var nativeBindings = properties.Cast<object>().Where(p =>
                ReferenceEquals(((FrostySdk.Ebx.PointerRef)Boot.Member(p, "Target")).Internal, mainSelect) &&
                (int)Boot.Member(p, "TargetFieldId") == standardPin).ToList();
            if (nativeBindings.Count != 1) throw new HarnessException("native standard binding is ambiguous");
            var binding = nativeBindings[0];
            int nativeFieldPin = (int)Boot.Member(binding, "SourceFieldId");
            var fieldTemplates = fields.Cast<object>().Where(f => (int)Boot.Member(f, "Id") == nativeFieldPin).ToList();
            if (fieldTemplates.Count != 1 || fields.Cast<object>().Any(f => (int)Boot.Member(f, "Id") == afcFieldPin))
                throw new HarnessException("unexpected wrapper field layout or conference route already present");
            var nativeField = fieldTemplates[0];

            var defaultEvents = events.Cast<object>().Where(e =>
                ReferenceEquals(((FrostySdk.Ebx.PointerRef)Boot.Member(e, "Source")).Internal, switchTemplate) &&
                (int)Boot.Member(Boot.Member(e, "TargetEvent"), "Id") == Pin("Default")).ToList();
            if (defaultEvents.Count != 1) throw new HarnessException("native switch default event is ambiguous");
            int defaultCasePin = (int)Boot.Member(Boot.Member(defaultEvents[0], "SourceEvent"), "Id");

            var mhWidget = ((FrostySdk.Ebx.PointerRef)Boot.Member(mh.RootObject, "Object")).Internal;
            var mhComponents = (IList)Boot.Member(mhWidget, "Components");
            object splitterTemplate = null;
            object hashTemplate = null;
            if (mhComponents.Count > 2)
            {
                var c2 = ((FrostySdk.Ebx.PointerRef)mhComponents[2]).Internal;
                if (c2 != null && c2.GetType().GetProperty("FieldHashes") != null)
                {
                    var fh = (IList)Boot.Member(c2, "FieldHashes");
                    if (fh != null && fh.Count > 0 && Convert.ToUInt32(Boot.Member(fh[0], "FieldInfoHash")) == 1337071999u)
                    {
                        splitterTemplate = c2;
                        hashTemplate = fh[0];
                    }
                }
            }
            if (splitterTemplate == null)
            {
                for (int i = 0; i < mhComponents.Count; i++)
                {
                    var c = ((FrostySdk.Ebx.PointerRef)mhComponents[i]).Internal;
                    if (c == null || c.GetType().GetProperty("FieldHashes") == null) continue;
                    var fh = (IList)Boot.Member(c, "FieldHashes");
                    if (fh == null || fh.Count == 0) continue;
                    if (Convert.ToUInt32(Boot.Member(fh[0], "FieldInfoHash")) == 1337071999u)
                    {
                        splitterTemplate = c;
                        hashTemplate = fh[0];
                        break;
                    }
                }
            }
            if (splitterTemplate == null || hashTemplate == null || Convert.ToUInt32(Boot.Member(hashTemplate, "FieldInfoHash")) != 1337071999u)
                throw new HarnessException("TeamId field metadata changed (expected FieldInfoHash == 1337071999)");

            var shapeDoc = new JObj()
                .Set("native_components", nativeComponents)
                .Set("native_property_connections", nativeProperties)
                .Set("native_event_connections", nativeEvents)
                .Set("select_index", mainSelectIndex)
                .Set("select_type", mainSelect.GetType().Name)
                .Set("converter_index", 3)
                .Set("converter_type", converter.GetType().Name)
                .Set("switch_index", switchIndex)
                .Set("switch_type", switchTemplate.GetType().Name)
                .Set("field_info_hash", 1337071999u)
                .Set("matches_3487906_baseline", nativeComponents == 25 && nativeProperties == 86 && nativeEvents == 130);

            if (shapeCheckOnly)
            {
                string probeMode, probeErr;
                bool writable = EbxWriterUnblock.TryEnsureWritable(entry, asset, out probeMode, out probeErr);
                return new JObj().Set("ok", true)
                    .Set("game_build", Boot.Fs.Head)
                    .Set("project", projectPath)
                    .Set("wrapper", entry.Name)
                    .Set("afc_variant", variantName)
                    .Set("afc_ids", afc.OrderBy(x => x).ToArray())
                    .Set("shape_check_only", true)
                    .Set("shape_ok", true)
                    .Set("wrapper_shape", shapeDoc)
                    .Set("variant_present", variantPresent)
                    .Set("variant_interface_match", variantInterfaceMatch)
                    .Set("node_client_flags", "ClientEvent|ClientProperty")
                    .Set("node_client_flags_hex", "0x0a000000")
                    .Set("writer_writable", writable)
                    .Set("writer_mode", probeMode)
                    .Set("writer_error", probeErr);
            }

            // FrostyBlueprintEditor EntityNode uses a GUID-derived identity mask plus realm port flags.
            // Zero flags disable the new nodes' client event/property participation (v0.5 live failure).
            var usedMasks = new HashSet<uint>(asset.Objects.Where(o => o.GetType().GetProperty("Flags") != null)
                .Select(o => Convert.ToUInt32(Boot.Member(o, "Flags")) & 0x01ffffffu));
            Func<object, object> addNode = template => {
                var node = Activator.CreateInstance(template.GetType());
                Guid guid; uint mask;
                do {
                    guid = Guid.NewGuid(); var bytes = guid.ToByteArray();
                    mask = (uint)(bytes[0] | (bytes[1] << 8) | (bytes[2] << 16));
                } while (mask == 0 || !usedMasks.Add(mask));
                node.GetType().GetMethod("SetInstanceGuid").Invoke(node, new object[] { new FrostySdk.Ebx.AssetClassGuid(guid, -1) });
                SdkSet(node, "Flags", mask | 0x0a000000u); // ClientEvent (bit25) + ClientProperty (bit27).
                asset.AddObject(node, false); components.Add(new FrostySdk.Ebx.PointerRef(node)); return node;
            };
            var select = addNode(mainSelect);
            SdkSet(select, "DynamicInputDataTypeInfoRef", Boot.Member(mainSelect, "DynamicInputDataTypeInfoRef"));
            SdkSet(select, "Realm", Boot.Member(mainSelect, "Realm"));
            var inputs = (IList)Boot.Member(select, "Inputs");
            inputs.Add(new FrostySdk.Ebx.CString("Default")); inputs.Add(new FrostySdk.Ebx.CString("Afc"));
            var splitter = addNode(splitterTemplate);
            SdkSet(splitter, "DataType", Boot.Member(splitterTemplate, "DataType"));
            SdkSet(splitter, "Realm", Boot.Member(splitterTemplate, "Realm"));
            SdkSet(splitter, "RefreshOnPropertyChanged", true); SdkSet(splitter, "RefreshOnInit", true);
            ((IList)Boot.Member(splitter, "FieldHashes")).Add(SdkCopy(hashTemplate));
            var sw = addNode(switchTemplate);
            SdkSet(sw, "Realm", Boot.Member(switchTemplate, "Realm"));
            SdkSet(sw, "TriggerOnStart", true); SdkSet(sw, "TriggerOnPropertyChange", true);
            var cases = (IList)Boot.Member(sw, "Cases");
            for (int i = 0; i <= 32; i++) cases.Add(i);
            var afcField = SdkCopy(nativeField);
            var nativeBox = (FrostySdk.Ebx.BoxedValueRef)Boot.Member(nativeField, "BoxedValue");
            var variantPointer = new FrostySdk.Ebx.PointerRef(new EbxImportReference { FileGuid = variant.FileGuid, ClassGuid = variant.RootInstanceGuid });
            SdkSet(afcField, "Id", afcFieldPin);
            SdkSet(afcField, "BoxedValue", new FrostySdk.Ebx.BoxedValueRef(variantPointer, nativeBox.Type, nativeBox.ArrayType, nativeBox.Category, nativeBox.OriginalTypeRef));
            fields.Add(afcField);
            Action<object, int, object, int> property = (source, sourcePin, target, targetPin) => {
                var p = SdkCopy(binding);
                SdkSet(p, "Source", new FrostySdk.Ebx.PointerRef(source)); SdkSet(p, "Target", new FrostySdk.Ebx.PointerRef(target));
                SdkSet(p, "SourceFieldId", sourcePin); SdkSet(p, "TargetFieldId", targetPin); properties.Add(p);
            };
            property(iface, nativeFieldPin, select, Pin("Default"));
            property(iface, afcFieldPin, select, Pin("Afc"));
            property(converter, unchecked((int)0x6eb96186), splitter, unchecked((int)0x7c7f80f5));
            property(splitter, unchecked((int)0xbff30255), sw, unchecked((int)0x62da2189));
            SdkSet(binding, "Source", new FrostySdk.Ebx.PointerRef(select)); SdkSet(binding, "SourceFieldId", Pin("Out"));
            for (int i = 0; i < properties.Count; i++)
                if (ReferenceEquals(properties[i], binding) || (int)Boot.Member(properties[i], "TargetFieldId") == standardPin &&
                    ReferenceEquals(((FrostySdk.Ebx.PointerRef)Boot.Member(properties[i], "Target")).Internal, mainSelect)) { properties[i] = binding; break; }
            Action<int, string> connectEvent = (casePin, choice) => {
                var e = SdkCopy(defaultEvents[0]);
                var sourceSpec = SdkCopy(Boot.Member(e, "SourceEvent")); var targetSpec = SdkCopy(Boot.Member(e, "TargetEvent"));
                SdkSet(sourceSpec, "Id", casePin); SdkSet(targetSpec, "Id", Pin(choice));
                SdkSet(e, "SourceEvent", sourceSpec); SdkSet(e, "TargetEvent", targetSpec);
                SdkSet(e, "Source", new FrostySdk.Ebx.PointerRef(sw)); SdkSet(e, "Target", new FrostySdk.Ebx.PointerRef(select)); events.Add(e);
            };
            connectEvent(defaultCasePin, "Default");
            for (int i = 0; i <= 32; i++) connectEvent(Pin("Case " + i.ToString(CultureInfo.InvariantCulture)), afc.Contains(i) ? "Afc" : "Default");
            asset.Update();
            string writerMode;
            EbxWriterUnblock.EnsureWritableBeforeSave(entry, asset, out writerMode);
            Boot.Am.ModifyEbx(entry.Name, asset);
            Projects.Save(project, projectPath);
            return new JObj().Set("ok", true)
                .Set("game_build", Boot.Fs.Head)
                .Set("project", projectPath)
                .Set("wrapper", entry.Name)
                .Set("afc_variant", variantEntry.Name)
                .Set("afc_ids", afc.OrderBy(x => x).ToArray())
                .Set("shape_check_only", false)
                .Set("wrapper_shape", shapeDoc)
                .Set("node_client_flags", "ClientEvent|ClientProperty")
                .Set("node_client_flags_hex", "0x0a000000")
                .Set("wrapper_rebuilt", rebuild)
                .Set("components", components.Count)
                .Set("property_connections", properties.Count)
                .Set("event_connections", events.Count)
                .Set("new_field_pin", unchecked((uint)afcFieldPin).ToString("x8"))
                .Set("writer_mode", writerMode)
                .Set("original_identity_overwrite", IsAllowedOriginalIdentity(variantEntry.Name))
                .Set("modified_assets", Boot.Am.GetModifiedCount());
        }

        // ------------------------------------------------------------------ U1R routing (M-6194)

        /// <summary>Clones an existing EBX asset into the project and returns the added asset.</summary>
        static EbxAsset CloneProjectAsset(EbxAssetEntry srcEntry, EbxAsset original, string destination, int[] bundles)
        {
            var clone = SerializeClone(original);
            clone.SetFileGuid(Guid.NewGuid());
            foreach (var obj in clone.Objects)
            {
                var get = obj.GetType().GetMethod("GetInstanceGuid", Type.EmptyTypes);
                var set = obj.GetType().GetMethod("SetInstanceGuid", new[] { typeof(FrostySdk.Ebx.AssetClassGuid) });
                if (get == null || set == null) throw new HarnessException("object lacks SDK identity methods: " + obj.GetType().Name);
                var old = (FrostySdk.Ebx.AssetClassGuid)get.Invoke(obj, null);
                if (!old.IsExported) continue;
                set.Invoke(obj, new object[] { new FrostySdk.Ebx.AssetClassGuid(Guid.NewGuid(), old.InternalId) });
            }
            object oldName, newName; Type nameType;
            EbxPath.Set(clone.RootObject, "Name", destination, out oldName, out newName, out nameType);
            clone.Update();
            Boot.Am.AddEbx(destination, clone, bundles);
            return clone;
        }

        /// <summary>
        /// U1R single-step ScoreHudWrapper network router (M-6194 exact path; JR plan U1R):
        /// edits the wrapper once from the native 25-component / 86-property / 130-event shape,
        /// creates/publishes the owned SchematicChannelAsset mu/presentation/shared/network-channel
        /// (0 stock/unknown, 1 CBS, 2 FOX, 3 TNF, 4 SNF, 5 MNF) through a channelWriter
        /// (InputProperties [0], pin 225375086) fed by an Int32 networkValueSelect, routes the
        /// five scorebug clones (holiday night select + ordinary MNF/SNF/TNF mainSelect slots),
        /// and preserves vanilla ScoreHud_MH and NetworkBugWatermarkBannerWidget_MH as fallback.
        /// The v0.25 night channel cases 93/185/277 select TNF/SNF/MNF before the away-conference
        /// switch (AFC -> CBS, NFC -> FOX, unknown/0 -> stock). Watermark routing is recorded as
        /// an explicit gap: the wrapper's watermark is a static RimeWidgetReferenceElementData
        /// with no proven property binding, so no dead watermarkSelect node is added.
        /// </summary>
        static JObj PresentationNetworkRoute(string projectPath, string channelName, string cbsHud, string foxHud,
            string tnfHud, string snfHud, string mnfHud, string cbsWm, string foxWm, string afcCsv)
        {
            channelName = Norm(channelName);
            if (!IsAllowedWriteTarget(channelName))
                throw new HarnessException("network channel must be under mu/presentation/ or mu/research/");
            RequireAllowedOriginalIdentity("UI/Screen/InGame/ScoreHud/ScoreHudWrapper", "presentation-network-route");
            var scorebugNames = new[] { Norm(cbsHud), Norm(foxHud), Norm(tnfHud), Norm(snfHud), Norm(mnfHud) };
            var watermarkNames = new[] { Norm(cbsWm), Norm(foxWm) };
            foreach (var vn in scorebugNames.Concat(watermarkNames))
            {
                if (!IsAllowedWriteTarget(vn))
                    throw new HarnessException("routed wrapper clone must be under mu/presentation/ or mu/research/ (or an allow-listed original-identity path): " + vn);
            }
            var afc = new HashSet<int>();
            foreach (var rawId in afcCsv.Split(','))
            {
                int parsed;
                if (!int.TryParse(rawId.Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out parsed))
                    throw new HarnessException("invalid AFC presentation ID: " + rawId);
                afc.Add(parsed);
            }
            if (afc.Count != 16 || afc.Any(x => x < 1 || x > 32))
                throw new HarnessException("AFC conference routing requires 16 unique presentation IDs in 1..32");

            Boot.Start();
            Boot.RequireInitfs();
            Frosty.Core.FrostyProject project = Projects.Open(projectPath);
            Func<object,string,IList> list = (o, n) => (IList)Boot.Member(o, n);
            Func<object,object> inside = p => ((FrostySdk.Ebx.PointerRef)p).Internal;

            var entry = Ebx("UI/Screen/InGame/ScoreHud/ScoreHudWrapper");
            var asset = Boot.Am.GetEbx(entry, false);
            var root = asset.RootObject;
            var widget = inside(Boot.Member(root, "Object"));
            var components = list(widget, "Components");
            var iface = inside(Boot.Member(root, "Interface"));
            var fields = list(iface, "Fields");
            var properties = list(root, "PropertyConnections");
            var events = list(root, "EventConnections");
            int nativeComponents = components.Count;
            int nativeProperties = properties.Count;
            int nativeEvents = events.Count;
            if (nativeComponents != 25)
                throw new HarnessException("unexpected native ScoreHudWrapper shape: expected 25 components, got " + nativeComponents);
            if (nativeProperties != 86 || nativeEvents != 130)
                throw new HarnessException("unexpected native ScoreHudWrapper connection counts: expected 86 properties / 130 events (build 3487906 baseline), got " + nativeProperties + " / " + nativeEvents);

            int standardPin = Pin("ScoreHud_MaddenHero");
            int cbsPin = Pin("MuNetworkCbsHud"), foxPin = Pin("MuNetworkFoxHud"), tnfPin = Pin("MuNetworkTnfHud");
            int snfPin = Pin("MuNetworkSnfHud"), mnfPin = Pin("MuNetworkMnfHud");
            int tnfSlotPin = Pin("ScoreHudThursdayNightFootball");
            int snfSlotPin = Pin("ScoreHudSundayNightFootball");
            int mnfSlotPin = Pin("ScoreHudMondayNightFootball");
            if (fields.Cast<object>().Any(f => (int)Boot.Member(f, "Id") == cbsPin))
                throw new HarnessException("ScoreHudWrapper already has a U1R network route");

            object mainSelect = null;
            var comp8 = inside(components[8]);
            if (comp8 != null && comp8.GetType().Name == "SelectObjectEntityData") mainSelect = comp8;
            if (mainSelect == null) throw new HarnessException("unexpected wrapper component types: SelectObjectEntityData not found at component 8");
            object switchTemplate = null;
            var comp13 = inside(components[13]);
            if (comp13 != null && comp13.GetType().Name == "IntegerSwitchCaseEntityData") switchTemplate = comp13;
            if (switchTemplate == null) throw new HarnessException("unexpected wrapper component types: IntegerSwitchCaseEntityData not found at component 13");
            var converter = inside(components[3]);
            if (converter == null) throw new HarnessException("wrapper converter component[3] is null");

            var mainInputs = list(mainSelect, "Inputs").Cast<object>().Where(o => o != null).Select(o => o.ToString()).ToList();
            foreach (var slotName in new[] { "ScoreHudMondayNightFootball", "ScoreHudSundayNightFootball", "ScoreHudThursdayNightFootball" })
                if (!mainInputs.Contains(slotName))
                    throw new HarnessException("native ScoreHudWrapper mainSelect is missing the " + slotName + " slot");

            var nativeBindings = properties.Cast<object>().Where(p =>
                ReferenceEquals(inside(Boot.Member(p, "Target")), mainSelect) &&
                (int)Boot.Member(p, "TargetFieldId") == standardPin).ToList();
            if (nativeBindings.Count != 1) throw new HarnessException("native standard binding is ambiguous");
            var binding = nativeBindings[0];
            int nativeFieldPin = (int)Boot.Member(binding, "SourceFieldId");
            var fieldTemplates = fields.Cast<object>().Where(f => (int)Boot.Member(f, "Id") == nativeFieldPin).ToList();
            if (fieldTemplates.Count != 1) throw new HarnessException("unexpected wrapper field layout");
            var nativeField = fieldTemplates[0];
            var edgeTemplate = SdkCopy(binding);

            Func<int, object> findSlotBinding = pin => {
                var matches = properties.Cast<object>().Where(p =>
                    ReferenceEquals(inside(Boot.Member(p, "Target")), mainSelect) &&
                    (int)Boot.Member(p, "TargetFieldId") == pin).ToList();
                if (matches.Count != 1)
                    throw new HarnessException("native ScoreHudWrapper scorebug slot binding is ambiguous: " + pin);
                return matches[0];
            };
            var tnfSlotBinding = findSlotBinding(tnfSlotPin);
            var snfSlotBinding = findSlotBinding(snfSlotPin);
            var mnfSlotBinding = findSlotBinding(mnfSlotPin);

            var defaultEvents = events.Cast<object>().Where(e =>
                ReferenceEquals(inside(Boot.Member(e, "Source")), switchTemplate) &&
                (int)Boot.Member(Boot.Member(e, "TargetEvent"), "Id") == Pin("Default")).ToList();
            if (defaultEvents.Count != 1) throw new HarnessException("native switch default event is ambiguous");

            var mhEntry = Ebx("UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_MH");
            var mh = Boot.Am.GetEbx(mhEntry, false);
            var mhWidget = inside(Boot.Member(mh.RootObject, "Object"));
            var mhComponents = list(mhWidget, "Components");
            object splitterTemplate = null; object hashTemplate = null;
            if (mhComponents.Count > 2)
            {
                var c2 = inside(mhComponents[2]);
                if (c2 != null && c2.GetType().GetProperty("FieldHashes") != null)
                {
                    var fh = list(c2, "FieldHashes");
                    if (fh != null && fh.Count > 0 && Convert.ToUInt32(Boot.Member(fh[0], "FieldInfoHash")) == 1337071999u)
                    { splitterTemplate = c2; hashTemplate = fh[0]; }
                }
            }
            if (splitterTemplate == null || hashTemplate == null)
                throw new HarnessException("TeamId field metadata changed (expected FieldInfoHash == 1337071999)");

            object intTemplate = null;
            foreach (var raw in mhComponents)
            {
                var c = inside(raw);
                if (c != null && c.GetType().Name == "IntEntityData") { intTemplate = c; break; }
            }
            if (intTemplate == null)
            {
                var broadcastEntry = Boot.Am.GetEbxEntry("global/DSub/InGame/InGameMatchLife_Default/Broadcast");
                if (broadcastEntry == null)
                    throw new HarnessException("no native IntEntityData template for network channel constants");
                var broadcastAsset = Boot.Am.GetEbx(broadcastEntry, false);
                foreach (var raw in list(broadcastAsset.RootObject, "Objects"))
                {
                    var c = inside(raw);
                    if (c != null && c.GetType().Name == "IntEntityData") { intTemplate = c; break; }
                }
            }
            if (intTemplate == null)
                throw new HarnessException("no native IntEntityData template for network channel constants");

            // Channel field/template comes from the native integer channel read asset; fail closed.
            var readerEntry = Boot.Am.GetEbxEntry("Presentation/Transitions/_Logic/GlobalCameraTrackInteger_Read");
            if (readerEntry == null)
                throw new HarnessException("missing GlobalCameraTrackInteger_Read for the MuMatchChannelStartup field template");
            var channelReaderAsset = Boot.Am.GetEbx(readerEntry, false);
            var readerObjects = list(channelReaderAsset.RootObject, "Objects");
            var readerTemplate = readerObjects.Cast<object>().Select(inside).FirstOrDefault(n => n != null && n.GetType().Name == "SchematicChannelEntityData");
            if (readerTemplate == null)
                throw new HarnessException("no SchematicChannelEntityData template in GlobalCameraTrackInteger_Read");
            if (list(readerTemplate, "InputProperties").Count != 0 || list(readerTemplate, "OutputProperties").Count != 1)
                throw new HarnessException("unexpected GlobalCameraTrackInteger_Read channel reader template shape");
            var crIface = inside(Boot.Member(channelReaderAsset.RootObject, "Interface"));
            var sourceField = list(crIface, "Fields").Cast<object>().FirstOrDefault(f => (int)Boot.Member(f, "Id") == 225375086);
            if (sourceField == null)
                throw new HarnessException("GlobalCameraTrackInteger_Read is missing channel field 225375086");

            var writerEntry = Boot.Am.GetEbxEntry("Presentation/Transitions/_Logic/GlobalCameraTrackInteger_Write");
            if (writerEntry == null)
                throw new HarnessException("missing GlobalCameraTrackInteger_Write for the network channel writer template");
            var channelWriterAsset = Boot.Am.GetEbx(writerEntry, false);
            var writerObjects = list(channelWriterAsset.RootObject, "Objects");
            var writerTemplate = writerObjects.Cast<object>().Select(inside).FirstOrDefault(n => n != null && n.GetType().Name == "SchematicChannelEntityData");
            if (writerTemplate == null)
                throw new HarnessException("no SchematicChannelEntityData template in GlobalCameraTrackInteger_Write");
            if (list(writerTemplate, "InputProperties").Count != 1 || list(writerTemplate, "OutputProperties").Count != 0)
                throw new HarnessException("unexpected GlobalCameraTrackInteger_Write channel writer template shape");

            // Validate each scorebug clone's type and interface against its native source.
            var scorebugSourceNames = new[] {
                "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_MH",
                "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_MH",
                "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/ThursdayNight/ScoreHud_TN",
                "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/SundayNight/ScoreHud_SN",
                "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MondayNight/ScoreHud_MN"
            };
            var variantAssets = new List<EbxAsset>();
            for (int i = 0; i < scorebugNames.Length; i++)
            {
                var vn = scorebugNames[i];
                var ve = Boot.Am.GetEbxEntry(vn);
                if (ve == null || !ve.IsAdded)
                    throw new HarnessException("routed scorebug clone is not an added project asset: " + vn);
                if (ve.Type != "RimeWidgetBlueprint")
                    throw new HarnessException("routed scorebug clone must be a RimeWidgetBlueprint: " + vn + " (" + ve.Type + ")");
                var va = Boot.Am.GetEbx(ve, false);
                var srcAsset = Boot.Am.GetEbx(Ebx(scorebugSourceNames[i]), false);
                var srcIface = inside(Boot.Member(srcAsset.RootObject, "Interface"));
                var srcPins = list(srcIface, "Fields").Cast<object>().Select(f => (int)Boot.Member(f, "Id")).ToList();
                var vaIface = inside(Boot.Member(va.RootObject, "Interface"));
                var vaPins = list(vaIface, "Fields").Cast<object>().Select(f => (int)Boot.Member(f, "Id")).ToList();
                if (!vaPins.SequenceEqual(srcPins))
                    throw new HarnessException("routed scorebug clone does not preserve its native source interface: " + vn);
                variantAssets.Add(va);
            }
            var vanillaWmEntry = Ebx("Presentation/Banners/Screens/MaddenHero/NetworkBugWatermarkBannerWidget_MH");
            var vanillaWm = Boot.Am.GetEbx(vanillaWmEntry, false);
            var vanillaWmIface = inside(Boot.Member(vanillaWm.RootObject, "Interface"));
            var vanillaWmPins = list(vanillaWmIface, "Fields").Cast<object>().Select(f => (int)Boot.Member(f, "Id")).ToList();
            var watermarkAssets = new List<EbxAsset>();
            foreach (var vn in watermarkNames)
            {
                var ve = Boot.Am.GetEbxEntry(vn);
                if (ve == null || !ve.IsAdded)
                    throw new HarnessException("watermark clone is not an added project asset: " + vn);
                if (ve.Type != "RimeWidgetBlueprint")
                    throw new HarnessException("watermark clone must be a RimeWidgetBlueprint: " + vn + " (" + ve.Type + ")");
                var va = Boot.Am.GetEbx(ve, false);
                var vaIface = inside(Boot.Member(va.RootObject, "Interface"));
                var vaPins = list(vaIface, "Fields").Cast<object>().Select(f => (int)Boot.Member(f, "Id")).ToList();
                if (!vaPins.SequenceEqual(vanillaWmPins))
                    throw new HarnessException("watermark clone does not preserve the native watermark interface: " + vn);
                watermarkAssets.Add(va);
            }

            // Clone/publish the owned network channel from the single-property vanilla channel asset.
            var channelEntry = Boot.Am.GetEbxEntry(channelName);
            EbxAsset channelAsset;
            if (channelEntry == null)
            {
                var tplEntry = Ebx("Presentation/Transitions/_Logic/GlobalCameraTrackInteger");
                var tplAsset = Boot.Am.GetEbx(tplEntry, false);
                var bundleSet = new HashSet<int>(Membership(tplEntry));
                bundleSet.UnionWith(Membership(entry));
                foreach (var extra in new[] { "Presentation/Banners/RimeBannerWidgetChooser", "UI/Logic/InGame/ScoreHud/ScoreHudController", "content/broadcastgraphics/mograph/common/MoGraphThemeChooser" })
                {
                    var exEntry = Boot.Am.GetEbxEntry(extra);
                    if (exEntry != null) bundleSet.UnionWith(Membership(exEntry));
                }
                channelAsset = CloneProjectAsset(tplEntry, tplAsset, channelName, bundleSet.ToArray());
                channelEntry = Boot.Am.GetEbxEntry(channelName);
            }
            else
            {
                if (!channelEntry.IsAdded) throw new HarnessException("network channel destination already exists and is not an added asset: " + channelName);
                channelAsset = Boot.Am.GetEbx(channelEntry, false);
            }
            var channelRef = new FrostySdk.Ebx.PointerRef(new EbxImportReference { FileGuid = channelAsset.FileGuid, ClassGuid = channelAsset.RootInstanceGuid });

            Action<int, int> addVariantField = (assetIndex, pin) =>
            {
                var target = variantAssets[assetIndex];
                var f = SdkCopy(nativeField);
                SdkSet(f, "Id", pin);
                var nbox = (FrostySdk.Ebx.BoxedValueRef)Boot.Member(nativeField, "BoxedValue");
                var ptr = new FrostySdk.Ebx.PointerRef(new EbxImportReference { FileGuid = target.FileGuid, ClassGuid = target.RootInstanceGuid });
                SdkSet(f, "BoxedValue", new FrostySdk.Ebx.BoxedValueRef(ptr, nbox.Type, nbox.ArrayType, nbox.Category, nbox.OriginalTypeRef));
                fields.Add(f);
            };
            addVariantField(0, cbsPin);
            addVariantField(1, foxPin);
            addVariantField(2, tnfPin);
            addVariantField(3, snfPin);
            addVariantField(4, mnfPin);

            var channelPin = Pin("MuMatchChannelStartup");
            if (fields.Cast<object>().Any(f => (int)Boot.Member(f, "Id") == channelPin))
                throw new HarnessException("ScoreHudWrapper already has a MuMatchChannelStartup field");
            var cf = SdkCopy(sourceField);
            SdkSet(cf, "Id", channelPin);
            var access = Boot.Member(cf, "AccessType");
            SdkSet(cf, "AccessType", Enum.Parse(access.GetType(), "FieldAccessType_Target"));
            fields.Add(cf);
            var channelValueType = Boot.Member(sourceField, "ValueType");

            var usedMasks = new HashSet<uint>(asset.Objects.Where(o => o.GetType().GetProperty("Flags") != null)
                .Select(o => Convert.ToUInt32(Boot.Member(o, "Flags")) & 0x01ffffffu));
            Func<object,object> addNode = template =>
            {
                var node = Activator.CreateInstance(template.GetType());
                foreach (var prop in EbxReflect.Fields(template.GetType()).Where(p => p.CanWrite && !typeof(IList).IsAssignableFrom(p.PropertyType)))
                    prop.SetValue(node, prop.GetValue(template, null), null);
                Guid guid; uint mask;
                do
                {
                    guid = Guid.NewGuid(); var bytes = guid.ToByteArray();
                    mask = (uint)(bytes[0] | (bytes[1] << 8) | (bytes[2] << 16));
                } while (mask == 0 || !usedMasks.Add(mask));
                node.GetType().GetMethod("SetInstanceGuid").Invoke(node, new object[] { new FrostySdk.Ebx.AssetClassGuid(guid, -1) });
                SdkSet(node, "Flags", mask | 0x0a000000u);
                asset.AddObject(node, false); components.Add(new FrostySdk.Ebx.PointerRef(node)); return node;
            };

            var conferenceSelect = addNode(mainSelect);
            SdkSet(conferenceSelect, "DynamicInputDataTypeInfoRef", Boot.Member(mainSelect, "DynamicInputDataTypeInfoRef"));
            SdkSet(conferenceSelect, "Realm", Boot.Member(mainSelect, "Realm"));
            var confInputs = list(conferenceSelect, "Inputs");
            foreach (var n in new[] { "Default", "Cbs", "Fox" }) confInputs.Add(new FrostySdk.Ebx.CString(n));

            var networkSelect = addNode(mainSelect);
            SdkSet(networkSelect, "DynamicInputDataTypeInfoRef", Boot.Member(mainSelect, "DynamicInputDataTypeInfoRef"));
            SdkSet(networkSelect, "Realm", Boot.Member(mainSelect, "Realm"));
            var netInputs = list(networkSelect, "Inputs");
            foreach (var n in new[] { "Default", "Tnf", "Snf", "Mnf" }) netInputs.Add(new FrostySdk.Ebx.CString(n));

            var confNetworkSelect = addNode(mainSelect);
            SdkSet(confNetworkSelect, "DynamicInputDataTypeInfoRef", channelValueType);
            SdkSet(confNetworkSelect, "Realm", Boot.Member(mainSelect, "Realm"));
            foreach (var n in new[] { "Default", "Cbs", "Fox" }) list(confNetworkSelect, "Inputs").Add(new FrostySdk.Ebx.CString(n));

            var networkValueSelect = addNode(mainSelect);
            SdkSet(networkValueSelect, "DynamicInputDataTypeInfoRef", channelValueType);
            SdkSet(networkValueSelect, "Realm", Boot.Member(mainSelect, "Realm"));
            foreach (var n in new[] { "Default", "Tnf", "Snf", "Mnf" }) list(networkValueSelect, "Inputs").Add(new FrostySdk.Ebx.CString(n));

            var channelWriter = addNode(writerTemplate);
            SdkSet(channelWriter, "Channel", channelRef);
            list(channelWriter, "InputProperties").Clear();
            list(channelWriter, "InputProperties").Add(0);
            list(channelWriter, "OutputProperties").Clear();

            var confSwitch = addNode(switchTemplate);
            SdkSet(confSwitch, "Realm", Boot.Member(switchTemplate, "Realm"));
            SdkSet(confSwitch, "TriggerOnStart", true); SdkSet(confSwitch, "TriggerOnPropertyChange", true);
            var confCases = list(confSwitch, "Cases");
            for (int i = 0; i <= 32; i++) confCases.Add(i);

            var nightSwitch = addNode(switchTemplate);
            SdkSet(nightSwitch, "Realm", Boot.Member(switchTemplate, "Realm"));
            SdkSet(nightSwitch, "TriggerOnStart", true); SdkSet(nightSwitch, "TriggerOnPropertyChange", true);
            foreach (var c in new[] { 93, 185, 277 }) list(nightSwitch, "Cases").Add(c);

            var confSplitter = addNode(splitterTemplate);
            SdkSet(confSplitter, "DataType", Boot.Member(splitterTemplate, "DataType"));
            SdkSet(confSplitter, "Realm", Boot.Member(splitterTemplate, "Realm"));
            SdkSet(confSplitter, "RefreshOnPropertyChanged", true); SdkSet(confSplitter, "RefreshOnInit", true);
            list(confSplitter, "FieldHashes").Add(SdkCopy(hashTemplate));

            var intStock = addNode(intTemplate); SdkSet(intStock, "DefaultValue", 0); SdkSet(intStock, "IncDecValue", 1);
            var intCbs = addNode(intTemplate); SdkSet(intCbs, "DefaultValue", 1); SdkSet(intCbs, "IncDecValue", 1);
            var intFox = addNode(intTemplate); SdkSet(intFox, "DefaultValue", 2); SdkSet(intFox, "IncDecValue", 1);
            var intTnf = addNode(intTemplate); SdkSet(intTnf, "DefaultValue", 3); SdkSet(intTnf, "IncDecValue", 1);
            var intSnf = addNode(intTemplate); SdkSet(intSnf, "DefaultValue", 4); SdkSet(intSnf, "IncDecValue", 1);
            var intMnf = addNode(intTemplate); SdkSet(intMnf, "DefaultValue", 5); SdkSet(intMnf, "IncDecValue", 1);

            Action<object,int,object,int> property = (src, sp, dst, dp) =>
            {
                var propEdge = SdkCopy(edgeTemplate);
                SdkSet(propEdge, "Source", new FrostySdk.Ebx.PointerRef(src)); SdkSet(propEdge, "SourceFieldId", sp);
                SdkSet(propEdge, "Target", new FrostySdk.Ebx.PointerRef(dst)); SdkSet(propEdge, "TargetFieldId", dp);
                SdkSet(propEdge, "Flags", 2u);
                properties.Add(propEdge);
            };
            property(iface, nativeFieldPin, conferenceSelect, Pin("Default"));
            property(iface, cbsPin, conferenceSelect, Pin("Cbs"));
            property(iface, foxPin, conferenceSelect, Pin("Fox"));
            property(conferenceSelect, Pin("Out"), networkSelect, Pin("Default"));
            property(iface, tnfPin, networkSelect, Pin("Tnf"));
            property(iface, snfPin, networkSelect, Pin("Snf"));
            property(iface, mnfPin, networkSelect, Pin("Mnf"));
            property(intStock, 225375086, confNetworkSelect, Pin("Default"));
            property(intCbs, 225375086, confNetworkSelect, Pin("Cbs"));
            property(intFox, 225375086, confNetworkSelect, Pin("Fox"));
            property(confNetworkSelect, Pin("Out"), networkValueSelect, Pin("Default"));
            property(intTnf, 225375086, networkValueSelect, Pin("Tnf"));
            property(intSnf, 225375086, networkValueSelect, Pin("Snf"));
            property(intMnf, 225375086, networkValueSelect, Pin("Mnf"));
            property(networkValueSelect, Pin("Out"), channelWriter, 225375086);
            property(iface, channelPin, nightSwitch, unchecked((int)0x62da2189));
            property(converter, unchecked((int)0x6eb96186), confSplitter, unchecked((int)0x7c7f80f5));
            property(confSplitter, unchecked((int)0xbff30255), confSwitch, unchecked((int)0x62da2189));

            Action<object,int> retargetSlot = (edge, sourcePin) => {
                SdkSet(edge, "Source", new FrostySdk.Ebx.PointerRef(iface));
                SdkSet(edge, "SourceFieldId", sourcePin);
            };
            retargetSlot(tnfSlotBinding, tnfPin);
            retargetSlot(snfSlotBinding, snfPin);
            retargetSlot(mnfSlotBinding, mnfPin);

            SdkSet(binding, "Source", new FrostySdk.Ebx.PointerRef(networkSelect));
            SdkSet(binding, "SourceFieldId", Pin("Out"));
            for (int i = 0; i < properties.Count; i++)
                if (ReferenceEquals(properties[i], binding) || ((int)Boot.Member(properties[i], "TargetFieldId") == standardPin &&
                    ReferenceEquals(inside(Boot.Member(properties[i], "Target")), mainSelect))) { properties[i] = binding; break; }

            Action<object,object,int,string> connectEvent = (src, dst, sourcePin, choiceName) =>
            {
                var evEdge = SdkCopy(defaultEvents[0]);
                var sourceSpec = SdkCopy(Boot.Member(evEdge, "SourceEvent")); var targetSpec = SdkCopy(Boot.Member(evEdge, "TargetEvent"));
                SdkSet(sourceSpec, "Id", sourcePin); SdkSet(targetSpec, "Id", Pin(choiceName));
                SdkSet(evEdge, "SourceEvent", sourceSpec); SdkSet(evEdge, "TargetEvent", targetSpec);
                SdkSet(evEdge, "Source", new FrostySdk.Ebx.PointerRef(src)); SdkSet(evEdge, "Target", new FrostySdk.Ebx.PointerRef(dst));
                events.Add(evEdge);
            };
            connectEvent(confSwitch, conferenceSelect, Pin("Default"), "Default");
            for (int i = 0; i <= 32; i++)
                connectEvent(confSwitch, conferenceSelect, Pin("Case " + i.ToString(CultureInfo.InvariantCulture)),
                    i == 0 ? "Default" : (afc.Contains(i) ? "Cbs" : "Fox"));
            connectEvent(confSwitch, confNetworkSelect, Pin("Default"), "Default");
            for (int i = 0; i <= 32; i++)
                connectEvent(confSwitch, confNetworkSelect, Pin("Case " + i.ToString(CultureInfo.InvariantCulture)),
                    i == 0 ? "Default" : (afc.Contains(i) ? "Cbs" : "Fox"));
            connectEvent(nightSwitch, networkSelect, Pin("Default"), "Default");
            connectEvent(nightSwitch, networkSelect, Pin("Case 93"), "Tnf");
            connectEvent(nightSwitch, networkSelect, Pin("Case 185"), "Snf");
            connectEvent(nightSwitch, networkSelect, Pin("Case 277"), "Mnf");
            connectEvent(nightSwitch, networkValueSelect, Pin("Default"), "Default");
            connectEvent(nightSwitch, networkValueSelect, Pin("Case 93"), "Tnf");
            connectEvent(nightSwitch, networkValueSelect, Pin("Case 185"), "Snf");
            connectEvent(nightSwitch, networkValueSelect, Pin("Case 277"), "Mnf");

            int writerInputs = properties.Cast<object>().Count(p =>
                ReferenceEquals(inside(Boot.Member(p, "Target")), channelWriter) &&
                (int)Boot.Member(p, "TargetFieldId") == 225375086);
            if (writerInputs != 1)
                throw new HarnessException("network channel writer must have exactly one resolved-network property input, got " + writerInputs);
            var writerInputProperties = list(channelWriter, "InputProperties");
            if (writerInputProperties.Count != 1 || (int)writerInputProperties[0] != 0)
                throw new HarnessException("network channel writer InputProperties must be [0]");
            int nightDrivers = properties.Cast<object>().Count(p =>
                ReferenceEquals(inside(Boot.Member(p, "Target")), nightSwitch) &&
                (int)Boot.Member(p, "TargetFieldId") == unchecked((int)0x62da2189));
            if (nightDrivers != 1)
                throw new HarnessException("night switch must have exactly one MuMatchChannelStartup driver, got " + nightDrivers);

            asset.Update();
            string writerMode;
            EbxWriterUnblock.EnsureWritableBeforeSave(entry, asset, out writerMode);
            Boot.Am.ModifyEbx(entry.Name, asset);
            Projects.Save(project, projectPath);
            return new JObj().Set("ok", true)
                .Set("game_build", Boot.Fs.Head)
                .Set("project", projectPath)
                .Set("wrapper", entry.Name)
                .Set("channel", channelEntry.Name)
                .Set("channel_file_guid", channelAsset.FileGuid.ToString())
                .Set("channel_class_guid", channelAsset.RootInstanceGuid.ToString())
                .Set("channel_values", new JObj().Set("stock", 0).Set("cbs", 1).Set("fox", 2).Set("tnf", 3).Set("snf", 4).Set("mnf", 5))
                .Set("night_channel_raw_values", new JObj().Set("tnf", 93).Set("snf", 185).Set("mnf", 277))
                .Set("night_switch_cases", new[] { 93, 185, 277 })
                .Set("scorebug_clones", scorebugNames)
                .Set("scorebug_ordinary_slots", new[] { "ScoreHudThursdayNightFootball", "ScoreHudSundayNightFootball", "ScoreHudMondayNightFootball" })
                .Set("watermark_clones", watermarkNames)
                .Set("watermark_routing", new JObj().Set("routed", false)
                    .Set("reason", "ScoreHudWrapper watermark is a static RimeWidgetReferenceElementData with no proven property binding; recorded as an explicit gap instead of a dead watermarkSelect node")
                    .Set("gap_ids", new[] { "cbs_watermark_scorehudwrapper_unrouted", "fox_watermark_scorehudwrapper_unrouted" }))
                .Set("channel_writer", new JObj()
                    .Set("channel", channelEntry.Name)
                    .Set("channel_file_guid", channelAsset.FileGuid.ToString())
                    .Set("input_properties", new[] { 0 })
                    .Set("output_properties", new string[0])
                    .Set("incoming_property_connections", writerInputs)
                    .Set("source_node", "networkValueSelect")
                    .Set("source_field_id", Pin("Out"))
                    .Set("target_field_id", 225375086))
                .Set("vanilla_fallback", new[] { "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_MH", "Presentation/Banners/Screens/MaddenHero/NetworkBugWatermarkBannerWidget_MH" })
                .Set("afc_ids", afc.OrderBy(x => x).ToArray())
                .Set("holiday_night_precedence", "night_channel_first_then_away_conference")
                .Set("native_shape", new JObj().Set("components", nativeComponents).Set("property_connections", nativeProperties).Set("event_connections", nativeEvents))
                .Set("components", components.Count).Set("property_connections", properties.Count).Set("event_connections", events.Count)
                .Set("writer_mode", writerMode)
                .Set("exact_path_overwrites", new[] { "UI/Screen/InGame/ScoreHud/ScoreHudWrapper" })
                .Set("original_identity_overwrite", IsAllowedOriginalIdentity("UI/Screen/InGame/ScoreHud/ScoreHudWrapper"))
                .Set("modified_assets", Boot.Am.GetModifiedCount());
        }

        /// <summary>
        /// U1R banner chooser route (M-6194 exact path): adds the owned network-channel reader,
        /// routes the four CBS banner layout clones through the six banner enum cases
        /// (GenericNFLNameplate/MVP/PlayerCoachBanner/Player Record Broken) when the published
        /// channel is 1 (CBS), records the SNF/TNF compact widget clones as explicit unrouted
        /// gaps (no dead compactSelect node), and returns the actual clone offsets read back
        /// from the project. Only edits the chooser; the wrapper is owned solely by
        /// presentation-network-route.
        /// </summary>
        static JObj BannerRoute(string projectPath, string channelName, string chooserName, string cbsClonesCsv, string compactPairsCsv)
        {
            channelName = Norm(channelName);
            chooserName = Norm(chooserName);
            if (!IsAllowedWriteTarget(channelName))
                throw new HarnessException("network channel must be under mu/presentation/ or mu/research/");
            if (!string.Equals(chooserName, "Presentation/Banners/RimeBannerWidgetChooser", StringComparison.OrdinalIgnoreCase))
                throw new HarnessException("banner-route chooser must be Presentation/Banners/RimeBannerWidgetChooser, got " + chooserName);
            RequireAllowedOriginalIdentity(chooserName, "banner-route");
            Boot.Start();
            Boot.RequireInitfs();
            Frosty.Core.FrostyProject project = Projects.Open(projectPath);
            Func<object,string,IList> list = (o, n) => (IList)Boot.Member(o, n);
            Func<object,object> inside = p => ((FrostySdk.Ebx.PointerRef)p).Internal;

            var channelEntry = Boot.Am.GetEbxEntry(channelName);
            if (channelEntry == null) throw new HarnessException("network channel not found: " + channelName);
            var channel = Boot.Am.GetEbx(channelEntry, false);
            var channelRef = new FrostySdk.Ebx.PointerRef(new EbxImportReference { FileGuid = channel.FileGuid, ClassGuid = channel.RootInstanceGuid });

            var bannerEntry = Ebx(chooserName);
            var banner = Boot.Am.GetEbx(bannerEntry, false);
            var br = banner.RootObject;
            var bn = list(br, "Objects");
            var bp = list(br, "PropertyConnections");
            var be = list(br, "EventConnections");
            var bi = inside(Boot.Member(br, "Interface"));
            var fields = list(bi, "Fields");
            if (bn.Count != 23) throw new HarnessException("unexpected native RimeBannerWidgetChooser object count: expected 23, got " + bn.Count);
            if (fields.Cast<object>().Any(f => (int)Boot.Member(f, "Id") == Pin("MuCbsBannerNameplate")))
                throw new HarnessException("RimeBannerWidgetChooser already has a U1R banner route");

            string[] clonePaths = cbsClonesCsv.Length == 0 ? new string[0] : cbsClonesCsv.Split(',');
            string[] choices = { "Nameplate", "Mvp", "Player", "Record" };
            string[] bannerTypes = { "GenericNFLNameplate", "MVP", "PlayerCoachBanner", "Player Record Broken" };
            var cloneAssets = new List<EbxAsset>();
            var cloneInfo = new List<JObj>();
            for (int i = 0; i < clonePaths.Length; i++)
            {
                var cp = Norm(clonePaths[i].Trim());
                if (cp.Length == 0) continue;
                var ce = Boot.Am.GetEbxEntry(cp);
                if (ce == null || !ce.IsAdded) throw new HarnessException("CBS banner clone is not an added project asset: " + cp);
                if (ce.Type != "RimeWidgetBlueprint") throw new HarnessException("CBS banner clone must be a RimeWidgetBlueprint: " + cp + " (" + ce.Type + ")");
                var ca = Boot.Am.GetEbx(ce, false);
                cloneAssets.Add(ca);
                var cobj = inside(Boot.Member(ca.RootObject, "Object"));
                var cl = inside(list(cobj, "Layers")[0]);
                var target = inside(list(cl, "Elements")[0]);
                var layout = Boot.Member(target, "VerticalLayout");
                var offsets = new JObj().Set("offset_start", Convert.ToSingle(Boot.Member(layout, "OffsetStart"))).Set("offset_end", Convert.ToSingle(Boot.Member(layout, "OffsetEnd")));
                cloneInfo.Add(new JObj().Set("clone", cp).Set("offsets", offsets));
            }

            var usedMasks = new HashSet<uint>(banner.Objects.Where(o => o.GetType().GetProperty("Flags") != null)
                .Select(o => Convert.ToUInt32(Boot.Member(o, "Flags")) & 0x01ffffffu));
            Func<object,object> addNode = template =>
            {
                var node = Activator.CreateInstance(template.GetType());
                foreach (var prop in EbxReflect.Fields(template.GetType()).Where(p => p.CanWrite && !typeof(IList).IsAssignableFrom(p.PropertyType)))
                    prop.SetValue(node, prop.GetValue(template, null), null);
                Guid guid; uint mask;
                do
                {
                    guid = Guid.NewGuid(); var bytes = guid.ToByteArray();
                    mask = (uint)(bytes[0] | (bytes[1] << 8) | (bytes[2] << 16));
                } while (mask == 0 || !usedMasks.Add(mask));
                node.GetType().GetMethod("SetInstanceGuid").Invoke(node, new object[] { new FrostySdk.Ebx.AssetClassGuid(guid, -1) });
                SdkSet(node, "Flags", mask | 0x0a000000u);
                banner.AddObject(node, false); bn.Add(new FrostySdk.Ebx.PointerRef(node)); return node;
            };

            var readerEntry = Boot.Am.GetEbxEntry("Presentation/Transitions/_Logic/GlobalCameraTrackInteger_Read");
            if (readerEntry == null)
                throw new HarnessException("missing GlobalCameraTrackInteger_Read for the banner channel reader template");
            var channelReaderAsset = Boot.Am.GetEbx(readerEntry, false);
            var readerTemplate = list(channelReaderAsset.RootObject, "Objects").Cast<object>().Select(inside).FirstOrDefault(n => n != null && n.GetType().Name == "SchematicChannelEntityData");
            if (readerTemplate == null || list(readerTemplate, "InputProperties").Count != 0 || list(readerTemplate, "OutputProperties").Count != 1)
                throw new HarnessException("unexpected GlobalCameraTrackInteger_Read channel reader template shape");
            var reader = addNode(readerTemplate);
            SdkSet(reader, "Channel", channelRef);
            list(reader, "OutputProperties").Clear();
            list(reader, "OutputProperties").Add(0);

            var wrapperEntry = Ebx("UI/Screen/InGame/ScoreHud/ScoreHudWrapper");
            var wrapperAsset = Boot.Am.GetEbx(wrapperEntry, false);
            var wrapperWidget = inside(Boot.Member(wrapperAsset.RootObject, "Object"));
            var wrapperComps = list(wrapperWidget, "Components");
            if (wrapperComps.Count != 25)
                throw new HarnessException("unexpected native ScoreHudWrapper component count for banner switch template: " + wrapperComps.Count);
            var intSwitchTemplate = inside(wrapperComps[13]);
            if (intSwitchTemplate == null || intSwitchTemplate.GetType().Name != "IntegerSwitchCaseEntityData")
                throw new HarnessException("unexpected wrapper IntegerSwitchCaseEntityData template");
            var selectTemplate = inside(bn[0]);
            var enumSwitchTemplate = inside(bn[1]);

            var byType = addNode(selectTemplate);
            SdkSet(byType, "DynamicInputDataTypeInfoRef", Boot.Member(selectTemplate, "DynamicInputDataTypeInfoRef"));
            foreach (var n in new[] { "Native", "Nameplate", "Mvp", "Player", "Record" }) list(byType, "Inputs").Add(new FrostySdk.Ebx.CString(n));
            var finalSelect = addNode(selectTemplate);
            SdkSet(finalSelect, "DynamicInputDataTypeInfoRef", Boot.Member(selectTemplate, "DynamicInputDataTypeInfoRef"));
            foreach (var n in new[] { "Default", "Cbs" }) list(finalSelect, "Inputs").Add(new FrostySdk.Ebx.CString(n));
            var bannerSwitch = addNode(enumSwitchTemplate);
            foreach (var v in list(enumSwitchTemplate, "OutputEvents")) list(bannerSwitch, "OutputEvents").Add(SdkCopy(v));
            SdkSet(bannerSwitch, "FireOnPropertyChanged", true);
            var channelSwitch = addNode(intSwitchTemplate);
            foreach (var c in new[] { 0, 1, 2, 3, 4, 5 }) list(channelSwitch, "Cases").Add(c);
            SdkSet(channelSwitch, "TriggerOnStart", true);
            SdkSet(channelSwitch, "TriggerOnPropertyChange", true);

            var edgeTemplate = bp[0];
            Action<object,int,object,int> bind = (src, sp, dst, dp) =>
            {
                var conEdge = SdkCopy(edgeTemplate);
                SdkSet(conEdge, "Source", new FrostySdk.Ebx.PointerRef(src)); SdkSet(conEdge, "SourceFieldId", sp);
                SdkSet(conEdge, "Target", new FrostySdk.Ebx.PointerRef(dst)); SdkSet(conEdge, "TargetFieldId", dp);
                SdkSet(conEdge, "Flags", 2u); bp.Add(conEdge);
            };
            var eventTemplate = be[0];
            Action<object,int,object,int> eventBind = (src, sp, dst, dp) =>
            {
                var evEdge = SdkCopy(eventTemplate);
                var seSpec = SdkCopy(Boot.Member(evEdge, "SourceEvent")); var teSpec = SdkCopy(Boot.Member(evEdge, "TargetEvent"));
                SdkSet(seSpec, "Id", sp); SdkSet(teSpec, "Id", dp);
                SdkSet(evEdge, "SourceEvent", seSpec); SdkSet(evEdge, "TargetEvent", teSpec);
                SdkSet(evEdge, "Source", new FrostySdk.Ebx.PointerRef(src)); SdkSet(evEdge, "Target", new FrostySdk.Ebx.PointerRef(dst));
                be.Add(evEdge);
            };
            bind(reader, 225375086, channelSwitch, unchecked((int)0x62da2189));
            eventBind(channelSwitch, Pin("Default"), finalSelect, Pin("Default"));
            for (int i = 0; i <= 5; i++)
                eventBind(channelSwitch, Pin("Case " + i.ToString(CultureInfo.InvariantCulture)), finalSelect, Pin(i == 1 ? "Cbs" : "Default"));

            // Native output property from Objects[5] to the chooser interface; wrap it in the
            // CBS final select so channel 1 uses byType and every other channel keeps native.
            int nativeOutput = -1;
            for (int i = 0; i < bp.Count; i++)
            {
                var e = bp[i];
                if (ReferenceEquals(inside(Boot.Member(e, "Source")), inside(bn[5])) && ReferenceEquals(inside(Boot.Member(e, "Target")), bi)) { nativeOutput = i; break; }
            }
            if (nativeOutput < 0) throw new HarnessException("native chooser output property not found");
            var originalEdge = bp[nativeOutput];
            int sourcePinOut = (int)Boot.Member(originalEdge, "SourceFieldId");
            bind(inside(bn[5]), sourcePinOut, byType, Pin("Native"));
            bind(inside(bn[5]), sourcePinOut, finalSelect, Pin("Default"));
            bind(byType, Pin("Out"), finalSelect, Pin("Cbs"));
            SdkSet(originalEdge, "Source", new FrostySdk.Ebx.PointerRef(finalSelect));
            SdkSet(originalEdge, "SourceFieldId", Pin("Out"));
            bp[nativeOutput] = originalEdge;

            // Field template is the native RimeBannerWidgetChooser RimeWidgetBlueprint field
            // (Id -2068193729 / 0x84b9de3f), not a ScoreHudWrapper field.
            object fieldTemplate = fields.Cast<object>().FirstOrDefault(f => (int)Boot.Member(f, "Id") == -2068193729);
            if (fieldTemplate == null) throw new HarnessException("native RimeBannerWidgetChooser RimeWidgetBlueprint interface field template not found");
            var oldBox = (FrostySdk.Ebx.BoxedValueRef)Boot.Member(fieldTemplate, "BoxedValue");
            var fieldAccess = Boot.Member(fieldTemplate, "AccessType");
            var targetAccess = Enum.Parse(fieldAccess.GetType(), "FieldAccessType_Target");
            for (int i = 0; i < cloneAssets.Count && i < choices.Length; i++)
            {
                int id = Pin("MuCbsBanner" + choices[i]);
                var f = SdkCopy(fieldTemplate);
                SdkSet(f, "Id", id);
                SdkSet(f, "AccessType", targetAccess);
                var ptr = new FrostySdk.Ebx.PointerRef(new EbxImportReference { FileGuid = cloneAssets[i].FileGuid, ClassGuid = cloneAssets[i].RootInstanceGuid });
                SdkSet(f, "BoxedValue", new FrostySdk.Ebx.BoxedValueRef(ptr, oldBox.Type, oldBox.ArrayType, oldBox.Category, oldBox.OriginalTypeRef));
                fields.Add(f);
                bind(bi, id, byType, Pin(choices[i]));
            }

            // Type switch: map the six banner enum source events to the four CBS choices; every
            // other output stays Native (6 cases: GenericNFLNameplate, MVP, PlayerCoachBanner and
            // Player Record Broken, the last across three source enum aliases).
            var typeMapping = new Dictionary<int,string>();
            for (int i = 0; i < bannerTypes.Length && i < choices.Length; i++)
            {
                foreach (var e in be.Cast<object>())
                {
                    if (!ReferenceEquals(inside(Boot.Member(e, "Source")), inside(bn[1])) ||
                        !ReferenceEquals(inside(Boot.Member(e, "Target")), inside(bn[0]))) continue;
                    if ((int)Boot.Member(Boot.Member(e, "TargetEvent"), "Id") != Pin(bannerTypes[i])) continue;
                    typeMapping[(int)Boot.Member(Boot.Member(e, "SourceEvent"), "Id")] = choices[i];
                }
            }
            if (typeMapping.Count != 6) throw new HarnessException("expected 6 banner enum cases, found " + typeMapping.Count);
            var typeInputs = bp.Cast<object>().Where(e => ReferenceEquals(inside(Boot.Member(e, "Target")), inside(bn[1]))).ToList();
            if (typeInputs.Count < 1) throw new HarnessException("banner type switch input property not found");
            var typeInput = typeInputs[0];
            bind(inside(Boot.Member(typeInput, "Source")), (int)Boot.Member(typeInput, "SourceFieldId"), bannerSwitch, (int)Boot.Member(typeInput, "TargetFieldId"));
            foreach (var output in list(bn[1], "OutputEvents").Cast<object>())
            {
                int hash = unchecked((int)Convert.ToUInt32(Boot.Member(output, "Hash")));
                eventBind(bannerSwitch, hash, byType, Pin(typeMapping.ContainsKey(hash) ? typeMapping[hash] : "Native"));
            }
            eventBind(bannerSwitch, Pin("Default"), byType, Pin("Native"));

            // SNF/TNF compact and cloned consumer pairs are validated but recorded as explicit
            // unrouted gaps: the native chooser names them through FootballMetaReferenceAsset
            // boxes and theme selects, with no proven output binding on 3495249.
            var compactInfo = new List<JObj>();
            if (compactPairsCsv.Length > 0)
            {
                foreach (var pair in compactPairsCsv.Split(','))
                {
                    int eq = pair.IndexOf('=');
                    if (eq <= 0) throw new HarnessException("compact pair is not stock=clone: " + pair);
                    string stock = Norm(pair.Substring(0, eq).Trim());
                    string clone = Norm(pair.Substring(eq + 1).Trim());
                    var ce = Boot.Am.GetEbxEntry(clone);
                    if (ce == null || !ce.IsAdded) throw new HarnessException("compact/consumer clone is not an added project asset: " + clone);
                    if (ce.Type != "RimeWidgetBlueprint") throw new HarnessException("compact/consumer clone must be a RimeWidgetBlueprint: " + clone + " (" + ce.Type + ")");
                    compactInfo.Add(new JObj().Set("stock", stock).Set("clone", clone).Set("routed", false));
                }
            }

            if (!(bool)Boot.Member(channelSwitch, "TriggerOnStart") || !(bool)Boot.Member(channelSwitch, "TriggerOnPropertyChange"))
                throw new HarnessException("banner channel switch must trigger on start and property change");
            if (list(channelSwitch, "Cases").Count != 6)
                throw new HarnessException("banner channel switch must handle channel values 0..5");
            var readerOutputs = list(reader, "OutputProperties");
            if (readerOutputs.Count != 1 || (int)readerOutputs[0] != 0)
                throw new HarnessException("banner channel reader OutputProperties must be [0]");

            banner.Update();
            string writerMode;
            EbxWriterUnblock.EnsureWritableBeforeSave(bannerEntry, banner, out writerMode);
            Boot.Am.ModifyEbx(bannerEntry.Name, banner);
            Projects.Save(project, projectPath);
            return new JObj().Set("ok", true)
                .Set("game_build", Boot.Fs.Head)
                .Set("project", projectPath)
                .Set("chooser", bannerEntry.Name)
                .Set("channel", channelEntry.Name)
                .Set("cbs_banner_clones", cloneInfo.ToArray())
                .Set("banner_cases", typeMapping.Count)
                .Set("channel_cases", new[] { 0, 1, 2, 3, 4, 5 })
                .Set("channel_switch_trigger_on_start", true)
                .Set("channel_switch_trigger_on_property_change", true)
                .Set("channel_switch_selects", new JObj().Set("default", "Default").Set("cbs", "Cbs"))
                .Set("compact_pairs", compactInfo.ToArray())
                .Set("compact_routing", new JObj().Set("routed", false)
                    .Set("reason", "native chooser references compact widgets through FootballMetaReferenceAsset interface boxes and theme selects; no proven chooser output binding on 3495249, recorded as explicit gaps instead of a dead compactSelect node")
                    .Set("gap_ids", new[] { "snf_compact_gamescoresmallbanner_chooser_unrouted", "snf_compact_playerbanner_chooser_unrouted", "tnf_compact_gamescoresmallbanner_chooser_unrouted" }))
                .Set("objects", bn.Count)
                .Set("writer_mode", writerMode)
                .Set("exact_path_overwrites", new[] { chooserName })
                .Set("original_identity_overwrite", IsAllowedOriginalIdentity(chooserName))
                .Set("modified_assets", Boot.Am.GetModifiedCount());
        }


        // Owned/research EBX clone. External dependencies stay shared; RES/chunks are not copied.
        static JObj EbxClone(string projectPath, string source, string destination)
        {
            destination = Norm(destination);
            if (!IsAllowedWriteTarget(destination))
                throw new HarnessException("clone destination must be a new asset under mu/presentation/ or mu/research/ (or an allow-listed original-identity path)");
            Boot.Start();
            Boot.RequireInitfs();
            var project = Projects.Open(projectPath);
            if (Boot.Am.GetEbxEntry(destination) != null) throw new HarnessException("destination already exists: " + destination);
            var entry = Ebx(source);
            var original = Boot.Am.GetEbx(entry, false);
            var oldFileGuid = original.FileGuid;
            var bundles = entry.Bundles.Concat(entry.AddedBundles).Except(entry.RemBundles).Distinct().ToArray();
            if (bundles.Length == 0) throw new HarnessException("source has no bundle membership; clone refused");

            string writerMode;
            string blockErr;
            byte[] serialized = EbxWriterUnblock.SerializeForProject(original, out writerMode, out blockErr);
            if (serialized == null)
            {
                // Fallback: raw RIFF EBX byte-level clone (patches FileGuid, exported ClassGuids in EFIX,
                // and in-place Name in EBXD) verified by immediate EbxReader read-back.
                var rawResult = TryRawRiffClone(project, projectPath, entry, original, destination, bundles, blockErr);
                if (rawResult != null) return rawResult;
                throw new HarnessException(blockErr);
            }

            EbxAsset clone;
            using (var buffer = new MemoryStream(serialized, false))
            {
                bool riff = serialized.Length >= 4 && Encoding.ASCII.GetString(serialized, 0, 4) == "RIFF";
                Console.Error.WriteLine("harness: clone project serialization bytes=" + serialized.Length + " riff=" + riff + " mode=" + writerMode);
                using (var reader = EbxReader.CreateProjectReader(buffer, Boot.Fs, true, riff))
                    clone = reader.ReadAsset<EbxAsset>();
            }
            if (!clone.IsValid || clone.Objects.Count() != original.Objects.Count())
                throw new HarnessException("clone serialization did not preserve the object count");
            if (clone.Dependencies.Contains(oldFileGuid))
                throw new HarnessException("self-file external references require explicit remapping; clone refused");
            var newFileGuid = Guid.NewGuid();
            clone.SetFileGuid(newFileGuid);
            var identities = new List<object>();
            foreach (var obj in clone.Objects)
            {
                var get = obj.GetType().GetMethod("GetInstanceGuid", Type.EmptyTypes);
                var set = obj.GetType().GetMethod("SetInstanceGuid", new[] { typeof(FrostySdk.Ebx.AssetClassGuid) });
                if (get == null || set == null) throw new HarnessException("object lacks SDK identity methods: " + obj.GetType().Name);
                var old = (FrostySdk.Ebx.AssetClassGuid)get.Invoke(obj, null);
                if (!old.IsExported) continue;
                var next = new FrostySdk.Ebx.AssetClassGuid(Guid.NewGuid(), old.InternalId);
                set.Invoke(obj, new object[] { next });
                identities.Add(new JObj().Set("old", old.ExportedGuid.ToString()).Set("new", next.ExportedGuid.ToString()));
            }
            object oldName, newName; Type nameType;
            EbxPath.Set(clone.RootObject, "Name", destination, out oldName, out newName, out nameType);
            clone.Update();
            var added = Boot.Am.AddEbx(destination, clone, bundles);
            Projects.Save(project, projectPath);
            return new JObj().Set("ok", true).Set("project", projectPath).Set("source", entry.Name)
                .Set("destination", added.Name).Set("source_file_guid", oldFileGuid.ToString())
                .Set("file_guid", clone.FileGuid.ToString()).Set("root_guid", clone.RootInstanceGuid.ToString())
                .Set("object_count", clone.Objects.Count()).Set("exported_identity_map", identities)
                .Set("bundle_ids", bundles).Set("external_dependencies_shared", clone.Dependencies.Select(g => g.ToString()).ToArray())
                .Set("is_added", added.IsAdded).Set("writer_mode", writerMode)
                .Set("original_identity_overwrite", IsAllowedOriginalIdentity(destination))
                .Set("modified_assets", Boot.Am.GetModifiedCount());
        }

        static JObj TryRawRiffClone(Frosty.Core.FrostyProject project, string projectPath, EbxAssetEntry entry,
            EbxAsset original, string destination, int[] bundles, string writerBlockError)
        {
            byte[] raw = RawRiffEbx.ReadRawEbxBytes(entry);
            if (!RawRiffEbx.IsRiffEbx(raw)) return null;
            if (original.Dependencies.Contains(original.FileGuid))
                throw new HarnessException("self-file external references require explicit remapping; clone refused");

            var newFileGuid = Guid.NewGuid();
            var exportedMap = new Dictionary<Guid, Guid>();
            var identities = new List<object>();
            foreach (var obj in original.Objects)
            {
                var get = obj.GetType().GetMethod("GetInstanceGuid", Type.EmptyTypes);
                if (get == null) continue;
                var old = (FrostySdk.Ebx.AssetClassGuid)get.Invoke(obj, null);
                if (!old.IsExported) continue;
                var nextGuid = Guid.NewGuid();
                exportedMap[old.ExportedGuid] = nextGuid;
                identities.Add(new JObj().Set("old", old.ExportedGuid.ToString()).Set("new", nextGuid.ToString()));
            }

            string reason;
            byte[] patched = RawRiffEbx.PatchCloneIdentity(raw, original, newFileGuid, exportedMap, entry.Name, destination, out reason);
            if (patched == null)
                throw new HarnessException(writerBlockError + " | raw RIFF clone fallback unavailable: " + reason);

            EbxAsset readback = RawRiffEbx.ReadBackRiff(patched);
            Guid expectedRoot;
            bool rootMatch = original.RootInstanceGuid == Guid.Empty || !exportedMap.TryGetValue(original.RootInstanceGuid, out expectedRoot) || readback == null || readback.RootInstanceGuid == expectedRoot;
            if (readback == null || !readback.IsValid || readback.Objects.Count() != original.Objects.Count() ||
                readback.FileGuid != newFileGuid || !rootMatch)
                throw new HarnessException(writerBlockError + " | raw RIFF clone failed read-back verification");

            var added = Boot.Am.AddEbx(destination, readback, bundles);
            string storeNote;
            if (!RawRiffEbx.StoreRawModifiedEbx(added, patched, readback, out storeNote))
                throw new HarnessException(writerBlockError + " | raw RIFF clone could not store raw bytes: " + storeNote);
            Projects.Save(project, projectPath);
            return new JObj().Set("ok", true).Set("project", projectPath).Set("source", entry.Name)
                .Set("destination", added.Name).Set("source_file_guid", original.FileGuid.ToString())
                .Set("file_guid", readback.FileGuid.ToString()).Set("root_guid", readback.RootInstanceGuid.ToString())
                .Set("object_count", readback.Objects.Count()).Set("exported_identity_map", identities)
                .Set("bundle_ids", bundles).Set("external_dependencies_shared", readback.Dependencies.Select(g => g.ToString()).ToArray())
                .Set("is_added", added.IsAdded).Set("writer_mode", "raw_riff_patch")
                .Set("original_identity_overwrite", IsAllowedOriginalIdentity(destination))
                .Set("modified_assets", Boot.Am.GetModifiedCount());
        }

        /// <summary>
        /// Rewrites every external PointerRef in one project asset from one asset's root to another's.
        /// The probe consumers point at their textures (and at child widgets) through plain external
        /// pointers; a clone only helps if the consumer is moved onto it, and the path to a pointer
        /// inside a boxed interface field is not reachable with the ebx-set dotted path.
        /// Only references whose ClassGuid is the from-asset's root are rewritten; a pointer to one of
        /// its internal objects is counted as skipped (it needs an object-level map).
        /// Falls back to fixed-size 32-byte EFIX import-table patching on raw RIFF EBX bytes when
        /// EbxWriterRiff.GetClass blocks re-serialization on build 3487906.
        /// </summary>
        static JObj EbxRewire(string projectPath, string assetName, string fromAsset, string toAsset, bool allowNone)
        {
            Boot.Start();
            Boot.RequireInitfs();
            var project = Projects.Open(projectPath);
            var entry = Ebx(assetName);
            var fromEntry = Ebx(fromAsset);
            var toEntry = Ebx(toAsset);
            var fromObj = Boot.Am.GetEbx(fromEntry, false);
            var toObj = Boot.Am.GetEbx(toEntry, false);
            var ebx = Boot.Am.GetEbx(entry, false);
            int replaced = 0, skipped = 0;
            MapDeep(ebx.RootObject, delegate(object value)
            {
                var ptr = value as FrostySdk.Ebx.PointerRef?;
                if (!ptr.HasValue || ptr.Value.Type != PointerRefType.External) return null;
                var ext = ptr.Value.External;
                if (ext.FileGuid != fromObj.FileGuid) return null;
                if (ext.ClassGuid != fromObj.RootInstanceGuid) { skipped++; return null; }
                replaced++;
                return new FrostySdk.Ebx.PointerRef(new EbxImportReference { FileGuid = toObj.FileGuid, ClassGuid = toObj.RootInstanceGuid });
            }, 0);
            if (replaced == 0 && !allowNone)
                throw new HarnessException(assetName + " has no external pointer to the root of " + fromEntry.Name +
                    (skipped > 0 ? " (" + skipped + " pointer(s) target one of its internal objects)" : ""));
            ebx.Update();

            string writerMode, blockErr;
            if (EbxWriterUnblock.TryEnsureWritable(entry, ebx, out writerMode, out blockErr))
            {
                Boot.Am.ModifyEbx(entry.Name, ebx);
                Projects.Save(project, projectPath);
            }
            else
            {
                byte[] raw = RawRiffEbx.ReadRawEbxBytes(entry);
                if (!RawRiffEbx.IsRiffEbx(raw))
                    throw new HarnessException(blockErr);
                int riffReplaced;
                byte[] patched = RawRiffEbx.PatchExternalPointer(raw, fromObj.FileGuid, fromObj.RootInstanceGuid,
                    toObj.FileGuid, toObj.RootInstanceGuid, out riffReplaced);
                if (patched == null || (riffReplaced == 0 && !allowNone))
                    throw new HarnessException(blockErr + " | raw RIFF EFIX patch found 0 matching (FileGuid, ClassGuid) import pairs");
                EbxAsset readback = RawRiffEbx.ReadBackRiff(patched);
                if (readback == null || !readback.IsValid || readback.Objects.Count() != ebx.Objects.Count())
                    throw new HarnessException(blockErr + " | raw RIFF EFIX patch failed read-back verification");
                string storeNote;
                if (!RawRiffEbx.StoreRawModifiedEbx(entry, patched, readback, out storeNote))
                    throw new HarnessException(blockErr + " | raw RIFF EFIX patch could not store raw bytes: " + storeNote);
                Projects.Save(project, projectPath);
                writerMode = "raw_riff_patch";
                replaced = riffReplaced;
            }
            return new JObj().Set("ok", true).Set("project", projectPath).Set("asset", entry.Name)
                .Set("from", fromEntry.Name).Set("from_file_guid", fromObj.FileGuid.ToString())
                .Set("to", toEntry.Name).Set("to_file_guid", toObj.FileGuid.ToString())
                .Set("to_root_guid", toObj.RootInstanceGuid.ToString())
                .Set("pointers_replaced", replaced).Set("pointers_skipped_other_class", skipped)
                .Set("writer_mode", writerMode)
                .Set("modified_assets", Boot.Am.GetModifiedCount());
        }

        /// <summary>
        /// The missing half of `ebx-clone`: clone one ebx asset AND the single resource it owns, with a
        /// new resource name, a new resource ID and (for a Texture) a new anonymous chunk. Ported from
        /// the v41 research harness (verify_output/dynamic_presentation/2026-11-01/r5/V41BuildHarness.cs,
        /// CombineHudSelective): the Texture RES must carry AssetNameHash = HashString64(new name, true),
        /// its chunk H32 must be Fnv1 of the new resource name (lower-cased) and its H64 this profile's
        /// HashString64 (Frosty's LinkAsset recomputes it), or the game refuses the asset. A Font RES
        /// (0x063994C5) owns no chunk at all: its payload is the raw SFNT and its 16-byte resource meta
        /// is all zero.
        /// `texture` says which of the two shapes is expected; the res type is checked, not trusted.
        /// Bundles: `--bundle a,b` places the ebx, its resource and its chunk in those bundles; without
        /// it each keeps the source's own bundle memberships.
        /// </summary>
        static JObj CloneWithResource(string projectPath, string source, string destination, string resName,
            string bundlesCsv, bool texture, bool zeroMeta, bool registerFont, string inPath, string inSha256)
        {
            destination = Norm(destination);
            if (!IsAllowedWriteTarget(destination))
                throw new HarnessException("clone destination must be a new asset under mu/presentation/ or mu/research/ (or an allow-listed original-identity path)");
            if (registerFont)
                RequireAllowedOriginalIdentity("global/rime/rimefontconfig", "res-clone --register-font");
            if (!string.IsNullOrEmpty(inPath) && !File.Exists(inPath))
                throw new HarnessException("input not found: " + inPath);
            Boot.Start();
            Boot.RequireInitfs();
            var project = Projects.Open(projectPath);
            if (Boot.Am.GetEbxEntry(destination) != null) throw new HarnessException("destination already exists: " + destination);
            var srcEntry = Ebx(source);
            var srcAsset = Boot.Am.GetEbx(srcEntry, false);
            var srcRes = ResourceOf(srcEntry);
            if (srcRes == null) throw new HarnessException(srcEntry.Name + " owns no resource to clone");
            bool isTexture = srcRes.ResType == 0x6BDE20BA;
            if (texture && !isTexture)
                throw new HarnessException(srcEntry.Name + " owns resource type 0x" + srcRes.ResType.ToString("X8") + ", not a texture (0x6BDE20BA); use res-clone");
            if (!texture && isTexture)
                throw new HarnessException(srcEntry.Name + " owns a texture (0x6BDE20BA); use texture-clone so its chunk and name hash are carried");
            if (string.IsNullOrEmpty(resName)) resName = destination.ToLowerInvariant();
            resName = Norm(resName).ToLowerInvariant();
            if (!IsAllowedWriteTarget(resName))
                throw new HarnessException("the clone's resource must be a new name under mu/presentation/ or mu/research/ (or an allow-listed original-identity path), not " + resName);
            if (Boot.Am.GetResEntry(resName) != null) throw new HarnessException("resource name already exists: " + resName);
            int[] given = BundleIds(bundlesCsv);

            ulong newRid = Ulid("MuPackagingProbe/res/" + resName);
            if (newRid == 0 || Boot.Am.GetResEntry(newRid) != null)
                throw new HarnessException("derived resource id collides: 0x" + newRid.ToString("X16"));
            byte[] payload;
            bool payloadFromIn = false;
            if (!string.IsNullOrEmpty(inPath) || !string.IsNullOrEmpty(inSha256))
            {
                if (isTexture)
                    throw new HarnessException("--in staged payload is only supported for res-clone, not texture-clone");
                if (string.IsNullOrEmpty(inPath))
                    throw new HarnessException("--in-sha256 needs --in FILE");
                if (!File.Exists(inPath)) throw new HarnessException("input not found: " + inPath);
                payload = File.ReadAllBytes(inPath);
                if (payload.Length == 0) throw new HarnessException("input is empty: " + inPath);
                ValidateResPayload(srcRes.ResType, payload, destination);
                if (!string.IsNullOrEmpty(inSha256))
                {
                    string expected = inSha256.Trim().ToLowerInvariant();
                    if (expected.Length != 64) throw new HarnessException("--in-sha256 must be 64 hex characters");
                    for (int i = 0; i < expected.Length; i++)
                    {
                        char c = expected[i];
                        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f')))
                            throw new HarnessException("--in-sha256 must be 64 hex characters");
                    }
                    string actual = Sha256(payload).ToLowerInvariant();
                    if (actual != expected)
                        throw new HarnessException("--in-sha256 mismatch for " + destination + ": expected " + expected + ", got " + actual);
                }
                payloadFromIn = true;
            }
            else
            {
                payload = ReadRes(srcRes);
            }
            if (zeroMeta && (srcRes.ResMeta == null || srcRes.ResMeta.Length != 16))
                throw new HarnessException("--zero-meta needs 16-byte resource meta; the source has " +
                    (srcRes.ResMeta == null ? 0 : srcRes.ResMeta.Length) + " bytes");

            string kind;
            ulong oldHash = 0, newHash = 0;
            Guid srcChunkId = Guid.Empty, newChunkId = Guid.Empty;
            int chunkOffset = -1, hashOffset = -1;
            byte[] chunkBytes = null;
            ChunkAssetEntry newChunk = null;
            if (isTexture)
            {
                kind = "texture";
                var tex = Boot.Am.GetResAs<Texture>(srcRes, null);
                srcChunkId = tex.ChunkId;
                oldHash = tex.AssetNameHash;
                ulong expected = unchecked((ulong)Utils.HashString64(srcRes.Name, true));
                if (expected != 0 && oldHash != expected)
                    throw new HarnessException("the source texture's embedded name hash 0x" + oldHash.ToString("X16") +
                        " is not HashString64(" + srcRes.Name + "), so a rename cannot be verified");
                newHash = unchecked((ulong)Utils.HashString64(resName, true));
                newChunkId = StableGuid("MuPackagingProbe/chunk/" + resName);
                if (Boot.Am.GetChunkEntry(newChunkId) != null) throw new HarnessException("derived chunk id collides: " + newChunkId);
                var srcChunk = Boot.Am.GetChunkEntry(srcChunkId);
                if (srcChunk == null) throw new HarnessException("source texture's chunk " + srcChunkId + " is not in the asset manager");
                chunkBytes = ReadChunk(srcChunk);
                chunkOffset = IndexOfUnique(payload, srcChunkId.ToByteArray(), "the source chunk id in the texture RES");
                byte[] oldHashBytes = BitConverter.GetBytes(oldHash);
                hashOffset = IndexOfUnique(payload, oldHashBytes,
                    "the source name hash 0x" + oldHash.ToString("X16") + " in the texture RES");
                var added = Boot.Am.AddChunk(chunkBytes, newChunkId, null, given ?? Membership(srcChunk));
                if (added != newChunkId) throw new HarnessException("AddChunk returned " + added + ", not the derived " + newChunkId);
                newChunk = Boot.Am.GetChunkEntry(newChunkId);
                if (newChunk == null) throw new HarnessException("the added chunk is not readable back");
                newChunk.ModifiedEntry.H32 = Frosty.Hash.Fnv1.HashString(resName.ToLowerInvariant());
                // Madden's own chunk naming is the profile's Utils.HashString64(name, lowercase), which is
                // the same value as the Texture RES AssetNameHash; Frosty recomputes it in LinkAsset, so
                // setting the Fnv1 value here would only be overwritten. Verified again after LinkAsset.
                newChunk.ModifiedEntry.H64 = Utils.HashString64(resName, true);
                newChunk.ModifiedEntry.LogicalOffset = srcChunk.LogicalOffset;
                newChunk.ModifiedEntry.LogicalSize = srcChunk.LogicalSize;
                newChunk.ModifiedEntry.FirstMip = srcChunk.FirstMip;
                Patch(payload, chunkOffset, newChunkId.ToByteArray());
                Patch(payload, hashOffset, BitConverter.GetBytes(newHash));
            }
            else
            {
                kind = "resource";
                // A Font RES carries the raw SFNT and no chunk at all. Keep the payload byte for byte;
                // the only thing that changes is the resource name, its id and (with --zero-meta) the meta.
                if (payload.Length < 4 || payload[0] != 0 || payload[1] != 1 || payload[2] != 0 || payload[3] != 0)
                    throw new HarnessException("the source resource is not an SFNT (no 0x00010000 header): " + srcRes.Name);
            }

            var res = new ResAssetEntry();
            ((AssetEntry)res).Name = resName;
            res.ResRid = newRid;
            res.ResType = srcRes.ResType;
            res.ResMeta = zeroMeta ? new byte[16] : srcRes.ResMeta;
            res.IsAdded = true;
            res.IsDirty = true;
            res.AddedBundles.AddRange(given ?? Membership(srcRes));
            Boot.Am.AddRes(res);
            Boot.Am.ModifyRes(newRid, payload, res.ResMeta);
            if (newChunk != null) res.LinkAsset(newChunk);

            // Read the new payload back: the game reads the resource, not the file this verb wrote.
            var readback = Boot.Am.GetResEntry(newRid);
            if (readback == null) throw new HarnessException("the cloned resource is not readable back by id");
            if (texture)
            {
                using (var tex = Boot.Am.GetResAs<Texture>(readback, null))
                {
                    if (tex.ChunkId != newChunkId) throw new HarnessException("read-back chunk id is " + tex.ChunkId);
                    if (tex.AssetNameHash != newHash)
                        throw new HarnessException("read-back AssetNameHash is 0x" + tex.AssetNameHash.ToString("X16"));
                }
                if (newChunk.ModifiedEntry.H32 != Frosty.Hash.Fnv1.HashString(resName.ToLowerInvariant()) ||
                    newChunk.ModifiedEntry.H64 != Utils.HashString64(resName, true))
                    throw new HarnessException("the new chunk's name hashes did not stick: h32=" + newChunk.ModifiedEntry.H32 +
                        " h64=" + newChunk.ModifiedEntry.H64 + " (Frosty recomputes H64 in LinkAsset as HashString64(name, true))");
            }
            else
            {
                VerifyResReadback(newRid, resName, srcRes.ResType, payload, res.ResMeta, Sha256(payload));
            }

            var newFileGuid = StableGuid("MuPackagingProbe/ebx/" + destination);
            if (Boot.Am.GetEbxEntry(newFileGuid) != null) throw new HarnessException("derived file guid collides: " + newFileGuid);
            var clone = SerializeClone(srcAsset);
            clone.SetFileGuid(newFileGuid);
            var identityMap = new List<object>();
            foreach (var obj in clone.Objects)
            {
                var get = obj.GetType().GetMethod("GetInstanceGuid", Type.EmptyTypes);
                var set = obj.GetType().GetMethod("SetInstanceGuid", new[] { typeof(FrostySdk.Ebx.AssetClassGuid) });
                if (get == null || set == null) throw new HarnessException("object lacks SDK identity methods: " + obj.GetType().Name);
                var old = (FrostySdk.Ebx.AssetClassGuid)get.Invoke(obj, null);
                if (!old.IsExported) continue;
                var next = new FrostySdk.Ebx.AssetClassGuid(
                    StableGuid("MuPackagingProbe/class/" + srcAsset.FileGuid + "/" + old.ExportedGuid), old.InternalId);
                set.Invoke(obj, new object[] { next });
                identityMap.Add(new JObj().Set("old", old.ExportedGuid.ToString()).Set("new", next.ExportedGuid.ToString()));
            }
            object oldName, newName; Type nameType;
            EbxPath.Set(clone.RootObject, "Name", destination, out oldName, out newName, out nameType);
            int resRefs = 0;
            MapDeep(clone.RootObject, delegate(object value)
            {
                var rr = value as FrostySdk.Ebx.ResourceRef?;
                if (!rr.HasValue) return null;
                ulong rid = rr.Value;
                if (rid != srcRes.ResRid) return null;
                resRefs++;
                return new FrostySdk.Ebx.ResourceRef(newRid);
            }, 0);
            if (resRefs == 0)
                throw new HarnessException("the clone would not reference its new resource: no ResourceRef to 0x" +
                    srcRes.ResRid.ToString("X16") + " on " + srcEntry.Name);
            int selfRefs = 0;
            MapDeep(clone.RootObject, delegate(object value)
            {
                var ptr = value as FrostySdk.Ebx.PointerRef?;
                if (!ptr.HasValue || ptr.Value.Type != PointerRefType.External) return null;
                if (ptr.Value.External.FileGuid != srcAsset.FileGuid) return null;
                selfRefs++;
                return new FrostySdk.Ebx.PointerRef(new EbxImportReference
                {
                    FileGuid = newFileGuid,
                    ClassGuid = MapIdentity(clone, srcAsset, ptr.Value.External.ClassGuid)
                });
            }, 0);
            clone.Update();
            var ebxBundles = given ?? Membership(srcEntry);
            if (ebxBundles.Length == 0) throw new HarnessException("the source asset has no bundle membership; pass --bundle");
            var addedEbx = Boot.Am.AddEbx(destination, clone, ebxBundles);
            addedEbx.LinkAsset(res);

            int fontsRegistered = 0;
            if (registerFont)
            {
                if (clone.RootObject.GetType().Name != "RimeTtfAsset")
                    throw new HarnessException("--register-font needs a RimeTtfAsset, not " + clone.RootObject.GetType().Name);
                var configEntry = Ebx("global/rime/rimefontconfig");
                var config = Boot.Am.GetEbx(configEntry, false);
                var bundles = (IList)Boot.Member(config.RootObject, "FontBundles");
                if (bundles.Count != 1) throw new HarnessException("unexpected rimefontconfig layout: " + bundles.Count + " font bundles");
                var fonts = (IList)Boot.Member(bundles[0], "Fonts");
                foreach (var existing in fonts)
                {
                    var ptr = (FrostySdk.Ebx.PointerRef)existing;
                    if (ptr.Type == PointerRefType.External && ptr.External.FileGuid == clone.FileGuid)
                        throw new HarnessException("the clone is already registered in rimefontconfig");
                }
                fonts.Add(new FrostySdk.Ebx.PointerRef(new EbxImportReference { FileGuid = clone.FileGuid, ClassGuid = clone.RootInstanceGuid }));
                config.Update();
                Boot.Am.ModifyEbx(configEntry.Name, config);
                fontsRegistered = 1;
            }

            Projects.Save(project, projectPath);
            return new JObj().Set("ok", true).Set("project", projectPath).Set("kind", kind)
                .Set("source", srcEntry.Name).Set("source_file_guid", srcAsset.FileGuid.ToString())
                .Set("source_res", srcRes.Name).Set("source_res_rid", srcRes.ResRid.ToString("X16"))
                .Set("source_res_type", "0x" + srcRes.ResType.ToString("X8"))
                .Set("source_chunk", isTexture ? srcChunkId.ToString() : "")
                .Set("destination", addedEbx.Name).Set("file_guid", clone.FileGuid.ToString())
                .Set("root_guid", clone.RootInstanceGuid.ToString())
                .Set("dest_res", resName).Set("dest_res_rid", newRid.ToString("X16"))
                .Set("dest_chunk", isTexture ? newChunkId.ToString() : "")
                .Set("chunk_h32", isTexture ? (object)newChunk.ModifiedEntry.H32 : "")
                .Set("chunk_h64", isTexture ? (object)newChunk.ModifiedEntry.H64 : "")
                .Set("chunk_h64_rule", "Utils.HashString64(dest_res, lowercase) — Frosty's LinkAsset recomputes it; it equals the Texture RES AssetNameHash")
                .Set("asset_name_hash_old", isTexture ? (object)("0x" + oldHash.ToString("X16")) : "")
                .Set("asset_name_hash_new", isTexture ? (object)("0x" + newHash.ToString("X16")) : "")
                .Set("texture_res_offset_chunk", isTexture ? (object)chunkOffset : "")
                .Set("texture_res_offset_name_hash", isTexture ? (object)hashOffset : "")
                .Set("res_meta_hex", Hex(res.ResMeta))
                .Set("res_bytes", payload.Length).Set("res_sha256", Sha256(payload))
                .Set("payload_from_in", payloadFromIn)
                .Set("in_path", payloadFromIn ? inPath : null)
                .Set("in_sha256", payloadFromIn && !string.IsNullOrEmpty(inSha256) ? inSha256.Trim().ToLowerInvariant() : null)
                .Set("chunk_bytes", isTexture ? (object)chunkBytes.Length : "")
                .Set("chunk_sha256", isTexture ? Sha256(chunkBytes) : "")
                .Set("bundle_ids", ebxBundles).Set("bundle_names", BundleNames(ebxBundles))
                .Set("resource_bundle_ids", given ?? Membership(res))
                .Set("resource_refs_rewritten", resRefs)
                .Set("self_pointers_rewritten", selfRefs)
                .Set("font_registered", fontsRegistered > 0)
                .Set("original_identity_overwrite", IsAllowedOriginalIdentity(destination) || IsAllowedOriginalIdentity(resName) || (registerFont && IsAllowedOriginalIdentity("global/rime/rimefontconfig")))
                .Set("exact_path_overwrites", registerFont ? new[] { "global/rime/rimefontconfig" } : new string[0])
                .Set("exported_identity_map", identityMap)
                .Set("modified_assets", Boot.Am.GetModifiedCount());
        }

        static Guid MapIdentity(EbxAsset clone, EbxAsset source, Guid oldExported)
        {
            // The clone keeps the source's object order (SerializeClone checks the count), so the object
            // that used to carry `oldExported` is at the same index with its new exported GUID.
            var src = source.Objects.ToList();
            var dst = clone.Objects.ToList();
            if (src.Count != dst.Count) throw new HarnessException("clone object count changed under the identity map");
            for (int i = 0; i < src.Count; i++)
            {
                var gm = src[i].GetType().GetMethod("GetInstanceGuid", Type.EmptyTypes);
                if (gm == null) continue;
                var id = (FrostySdk.Ebx.AssetClassGuid)gm.Invoke(src[i], null);
                if (!id.IsExported || id.ExportedGuid != oldExported) continue;
                var next = (FrostySdk.Ebx.AssetClassGuid)dst[i].GetType().GetMethod("GetInstanceGuid", Type.EmptyTypes).Invoke(dst[i], null);
                return next.ExportedGuid;
            }
            throw new HarnessException("self-pointer targets exported object " + oldExported + ", which the clone does not carry");
        }

        static EbxAsset SerializeClone(EbxAsset original)
        {
            string writerMode, blockErr;
            byte[] bytes = EbxWriterUnblock.SerializeForProject(original, out writerMode, out blockErr);
            if (bytes == null) throw new HarnessException(blockErr);
            EbxAsset clone;
            using (var buffer = new MemoryStream(bytes, false))
            {
                bool riff = bytes.Length >= 4 && Encoding.ASCII.GetString(bytes, 0, 4) == "RIFF";
                using (var reader = EbxReader.CreateProjectReader(buffer, Boot.Fs, true, riff))
                    clone = reader.ReadAsset<EbxAsset>();
            }
            if (!clone.IsValid || clone.Objects.Count() != original.Objects.Count())
                throw new HarnessException("clone serialization did not preserve the object count");
            return clone;
        }

        /// <summary>
        /// Walks an ebx graph in place, replacing what `map` returns non-null for. Internal pointers are
        /// followed (widget elements are reachable only through them) with a visited set so a cycle
        /// cannot recurse forever; an external pointer is replaced if `map` says so and never followed.
        /// </summary>
        static object MapDeep(object value, Func<object, object> map, int depth)
        {
            return MapDeep(value, map, depth, new HashSet<object>(new RefEq()));
        }

        sealed class RefEq : IEqualityComparer<object>
        {
            public new bool Equals(object a, object b) { return ReferenceEquals(a, b); }
            public int GetHashCode(object o) { return RuntimeHelpers.GetHashCode(o); }
        }

        static object MapDeep(object value, Func<object, object> map, int depth, HashSet<object> seen)
        {
            if (value == null) return null;
            if (depth > 128) throw new HarnessException("ebx graph traversal exceeded depth 128");
            var replaced = map(value);
            if (replaced != null) return replaced;
            var t = value.GetType();
            if (EbxReflect.IsLeaf(t) || value is byte[]) return value;
            if (t.Name == "TypeRef" || t.Name == "TypeInfoRef" || t.Name == "AssetClassGuid" || t.Name == "CString") return value;
            if (value is FrostySdk.Ebx.PointerRef)
            {
                var ptr = (FrostySdk.Ebx.PointerRef)value;
                // Do NOT pre-add the target to `seen`: the recursive call's own check marks it, and
                // pre-adding would make that check skip the object's fields entirely.
                if (ptr.Type == PointerRefType.Internal && ptr.Internal != null)
                {
                    MapDeep(ptr.Internal, map, depth + 1, seen);
                }
                return value;
            }
            if (!t.IsValueType && !seen.Add(value)) return value;
            if (value is FrostySdk.Ebx.BoxedValueRef)
            {
                var box = (FrostySdk.Ebx.BoxedValueRef)value;
                var inner = MapDeep(box.Value, map, depth + 1, seen);
                if (!ReferenceEquals(inner, box.Value)) box.SetValue(inner);
                return box;
            }
            var list = value as IList;
            if (list != null)
            {
                for (int i = 0; i < list.Count; i++)
                {
                    var next = MapDeep(list[i], map, depth + 1, seen);
                    if (!ReferenceEquals(next, list[i])) list[i] = next;
                }
                return value;
            }
            foreach (var p in EbxReflect.Fields(t))
            {
                object current;
                try { current = p.GetValue(value, null); }
                catch { continue; }
                var next = MapDeep(current, map, depth + 1, seen);
                if (!ReferenceEquals(next, current) && p.CanWrite) p.SetValue(value, next, null);
            }
            return value;
        }

        static ResAssetEntry ResourceOf(EbxAssetEntry ebx)
        {
            var byName = Boot.Am.GetResEntry(ebx.Name);
            if (byName != null) return byName;
            var root = Boot.Am.GetEbx(ebx, false).RootObject;
            foreach (var p in EbxReflect.Fields(root.GetType()).Where(x => x.PropertyType == typeof(FrostySdk.Ebx.ResourceRef)))
            {
                ulong rid = (FrostySdk.Ebx.ResourceRef)p.GetValue(root, null);
                var entry = rid == 0 ? null : Boot.Am.GetResEntry(rid);
                if (entry != null) return entry;
            }
            return null;
        }

        static int[] BundleIds(string csv)
        {
            if (string.IsNullOrEmpty(csv)) return null;
            var ids = new List<int>();
            foreach (var raw in csv.Split(','))
            {
                var name = raw.Trim();
                if (name.Length == 0) continue;
                int id = Boot.Am.GetBundleId(Norm(name));
                if (id < 0) throw new HarnessException("bundle not found: " + name);
                if (!ids.Contains(id)) ids.Add(id);
            }
            if (ids.Count == 0) throw new HarnessException("--bundle names no bundle");
            return ids.ToArray();
        }

        static int[] Membership(AssetEntry entry)
        {
            return entry.Bundles.Concat(entry.AddedBundles).Except(entry.RemBundles).Distinct().ToArray();
        }

        static string[] BundleNames(int[] ids)
        {
            return ids.Select(id =>
            {
                var b = Boot.Am.GetBundleEntry(id);
                return b == null ? id.ToString() : b.Name;
            }).ToArray();
        }

        static byte[] ReadRes(ResAssetEntry entry)
        {
            using (var input = Boot.Am.GetRes(entry))
            using (var mem = new MemoryStream())
            {
                input.CopyTo(mem);
                return mem.ToArray();
            }
        }

        static byte[] ReadChunk(ChunkAssetEntry entry)
        {
            using (var input = Boot.Am.GetChunk(entry))
            using (var mem = new MemoryStream())
            {
                input.CopyTo(mem);
                return mem.ToArray();
            }
        }

        static int IndexOfUnique(byte[] haystack, byte[] needle, string what)
        {
            int found = -1, count = 0;
            for (int i = 0; i + needle.Length <= haystack.Length; i++)
            {
                bool match = true;
                for (int j = 0; j < needle.Length; j++)
                    if (haystack[i + j] != needle[j]) { match = false; break; }
                if (!match) continue;
                count++;
                if (found < 0) found = i;
            }
            if (count == 0) throw new HarnessException("cannot find " + what + " (the clone would not be identifiable)");
            if (count > 1) throw new HarnessException("found " + what + " " + count + " times (ambiguous to patch)");
            return found;
        }

        static void Patch(byte[] data, int offset, byte[] bytes)
        {
            if (offset < 0 || offset + bytes.Length > data.Length) throw new HarnessException("patch offset " + offset + " is outside the payload");
            Array.Copy(bytes, 0, data, offset, bytes.Length);
        }

        static Guid StableGuid(string seed)
        {
            using (var md5 = System.Security.Cryptography.MD5.Create())
                return new Guid(md5.ComputeHash(Encoding.UTF8.GetBytes("MuPackagingProbe/" + seed)));
        }

        static ulong Ulid(string seed)
        {
            var bytes = StableGuid(seed).ToByteArray();
            ulong value = BitConverter.ToUInt64(bytes, 0);
            return value == 0 ? BitConverter.ToUInt64(bytes, 8) : value;
        }

        static string Hex(byte[] bytes)
        {
            if (bytes == null) return "";
            var sb = new StringBuilder(bytes.Length * 2);
            foreach (var b in bytes) sb.Append(b.ToString("x2"));
            return sb.ToString();
        }

        static string Sha256(byte[] bytes)
        {
            using (var sha = System.Security.Cryptography.SHA256.Create())
                return Hex(sha.ComputeHash(bytes));
        }

        // ------------------------------------------------------------------ raw RES/CAS imports (dynamic presentation plan §2.4)

        static bool BytesEqual(byte[] a, byte[] b)
        {
            if (a == null || b == null || a.Length != b.Length) return false;
            for (int i = 0; i < a.Length; i++) if (a[i] != b[i]) return false;
            return true;
        }

        static byte[] RawModifiedData(object entry)
        {
            try
            {
                var modProp = entry.GetType().GetProperty("ModifiedEntry",
                    BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
                var mod = modProp == null ? null : modProp.GetValue(entry, null);
                if (mod == null) return null;
                var dataProp = mod.GetType().GetProperty("Data",
                    BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
                return dataProp == null ? null : dataProp.GetValue(mod, null) as byte[];
            }
            catch { return null; }
        }

        /// <summary>Normalizes and D35-gates a write destination for import-res/import-cas.
        /// Refuses wildcards, leading slashes, empty segments and traversal before checking the
        /// owned prefixes or the enumerated original-identity allow-list.</summary>
        internal static string RequireWriteTarget(string rawPath, string what)
        {
            if (string.IsNullOrEmpty(rawPath) || rawPath.Trim().Length == 0)
                throw new HarnessException(what + " is empty");
            string trimmed = rawPath.Trim();
            if (trimmed.IndexOf('*') >= 0 || trimmed.IndexOf('?') >= 0)
                throw new HarnessException(what + ": wildcards are not allowed in a write target (D35 names exact paths): " + rawPath);
            if (trimmed.StartsWith("/", StringComparison.Ordinal) || trimmed.StartsWith("\\", StringComparison.Ordinal))
                throw new HarnessException(what + ": write target must be a relative asset path, not " + rawPath);
            string path = Norm(trimmed);
            var parts = path.Split('/');
            for (int i = 0; i < parts.Length; i++)
                if (parts[i].Length == 0 || parts[i] == "." || parts[i] == "..")
                    throw new HarnessException(what + ": unsafe write target path (empty, '.' or '..' segment): " + rawPath);
            if (!IsAllowedWriteTarget(path))
                throw new HarnessException(what + " must be under mu/presentation/ or mu/research/, or an allow-listed original-identity path (D35): " + path);
            return path;
        }

        static uint ParseResType(string text)
        {
            if (text == null) throw new HarnessException("--res-type is required (0x<code>)");
            string s = text.Trim();
            if (s.StartsWith("0x", StringComparison.OrdinalIgnoreCase)) s = s.Substring(2);
            if (s.Length == 0 || s.Length > 8)
                throw new HarnessException("--res-type must be a 32-bit hex code like 0xE113D4B1, not '" + text + "'");
            uint value;
            if (!uint.TryParse(s, NumberStyles.HexNumber, CultureInfo.InvariantCulture, out value))
                throw new HarnessException("--res-type must be a 32-bit hex code like 0xE113D4B1, not '" + text + "'");
            if (value == 0) throw new HarnessException("--res-type must be a non-zero resource type code");
            return value;
        }

        static byte[] ParseHexBytes(string hex, string what)
        {
            if (hex == null) throw new HarnessException(what + " needs hex bytes");
            string s = hex.Trim();
            if (s.StartsWith("0x", StringComparison.OrdinalIgnoreCase)) s = s.Substring(2);
            if (s.Length == 0 || (s.Length % 2) != 0)
                throw new HarnessException(what + " must be an even-length hex string");
            var bytes = new byte[s.Length / 2];
            for (int i = 0; i < bytes.Length; i++)
            {
                byte b;
                if (!byte.TryParse(s.Substring(i * 2, 2), NumberStyles.HexNumber, CultureInfo.InvariantCulture, out b))
                    throw new HarnessException(what + " has a non-hex byte: " + s.Substring(i * 2, 2));
                bytes[i] = b;
            }
            return bytes;
        }

        static void ValidateResPayload(uint resType, byte[] payload, string name)
        {
            if (payload == null || payload.Length == 0)
                throw new HarnessException("resource payload is empty for " + name);
            if (resType == 0x063994C5)
            {
                bool sfnt = payload.Length >= 12 &&
                    ((payload[0] == 0 && payload[1] == 1 && payload[2] == 0 && payload[3] == 0) ||
                     (payload[0] == (byte)'O' && payload[1] == (byte)'T' && payload[2] == (byte)'T' && payload[3] == (byte)'O') ||
                     (payload[0] == (byte)'t' && payload[1] == (byte)'r' && payload[2] == (byte)'u' && payload[3] == (byte)'e'));
                if (!sfnt)
                    throw new HarnessException("the Font RES payload must start with an SFNT header (00010000, OTTO or true): " + name);
            }
            else if (resType == 0xE113D4B1)
            {
                if (payload.Length < 4 || payload[0] != (byte)'I' || payload[1] != (byte)'B' || payload[2] != (byte)'X' || payload[3] != (byte)'1')
                    throw new HarnessException("the PresentationFlow RES payload must start with IBX1: " + name);
            }
        }

        static ResAssetEntry VerifyResReadback(ulong rid, string destination, uint resType, byte[] payload, byte[] meta, string payloadSha)
        {
            var readback = Boot.Am.GetResEntry(rid);
            if (readback == null)
                throw new HarnessException("written RES is not readable back by id: 0x" + rid.ToString("X16"));
            if (readback.ResType != resType)
                throw new HarnessException("read-back RES type is 0x" + readback.ResType.ToString("X8") +
                    ", expected 0x" + resType.ToString("X8"));
            if (meta != null)
            {
                byte[] rbMeta = readback.ResMeta ?? new byte[0];
                if (Hex(rbMeta) != Hex(meta))
                    throw new HarnessException("read-back RES metadata mismatch: expected " + Hex(meta) + ", got " + Hex(rbMeta));
            }
            byte[] rbPayload = null;
            try { rbPayload = ReadRes(readback); } catch { }
            if (!BytesEqual(rbPayload, payload))
            {
                byte[] modData = RawModifiedData(readback);
                if (!BytesEqual(modData, payload))
                    throw new HarnessException("read-back RES payload mismatch for " + destination +
                        " (expected " + payload.Length + " B sha256 " + payloadSha + ")");
            }
            var byName = Boot.Am.GetResEntry(destination);
            if (byName == null)
                throw new HarnessException("written RES is not readable back by name: " + destination);
            return readback;
        }

        /// <summary>
        /// Writes a new or overlaid raw RES record from staged bytes. The destination is gated by
        /// D35/owned-prefix; metadata defaults to 16 zero bytes unless --meta-hex gives explicit
        /// bytes. Existing RES records keep their resource id, require the requested --res-type
        /// to match, and are overlaid; a new RES is added with --bundle memberships when given.
        /// The written record is read back
        /// (id, name, type, metadata, payload length and SHA-256) before the project is saved.
        /// Never decrypts anything; for CAS-compressed inputs use import-cas.
        /// </summary>
        static JObj ImportRes(string projectPath, string destRaw, string inPath, string resTypeText, string bundlesCsv, string metaHex)
        {
            string destination = RequireWriteTarget(destRaw, "import-res destination");
            uint resType = ParseResType(resTypeText);
            if (string.IsNullOrEmpty(inPath)) throw new HarnessException("import-res needs --in FILE");
            if (!File.Exists(inPath)) throw new HarnessException("input not found: " + inPath);
            byte[] payload = File.ReadAllBytes(inPath);
            if (payload.Length == 0) throw new HarnessException("input is empty: " + inPath);
            byte[] metaOverride = metaHex == null ? null : ParseHexBytes(metaHex, "--meta-hex");
            ValidateResPayload(resType, payload, destination);
            string payloadSha = Sha256(payload);

            Boot.Start();
            Boot.RequireInitfs();
            var project = Projects.Open(projectPath);
            var existing = Boot.Am.GetResEntry(destination);
            int[] given = BundleIds(bundlesCsv);
            bool overlaid;
            ulong rid;
            byte[] meta;
            if (existing != null)
            {
                if (existing.ResType != resType)
                    throw new HarnessException("existing RES " + destination + " has type 0x" + existing.ResType.ToString("X8") +
                        ", not requested 0x" + resType.ToString("X8"));
                rid = existing.ResRid;
                if (given != null)
                    foreach (var id in given)
                        if (!existing.AddedBundles.Contains(id)) existing.AddedBundles.Add(id);
                // Preserve an existing RES's metadata on overlay unless --meta-hex explicitly replaces it
                // (F7: previously an overlay defaulted to 16 zero bytes and changed the original record).
                meta = metaOverride ?? (existing.ResMeta != null && existing.ResMeta.Length > 0 ? existing.ResMeta : new byte[16]);
                existing.ResMeta = meta;
                existing.IsDirty = true;
                Boot.Am.ModifyRes(rid, payload, meta);
                overlaid = true;
            }
            else
            {
                meta = metaOverride ?? new byte[16];
                rid = Ulid("MuPackagingProbe/res/" + destination);
                if (rid == 0 || Boot.Am.GetResEntry(rid) != null)
                    throw new HarnessException("derived resource id collides: 0x" + rid.ToString("X16"));
                var res = new ResAssetEntry();
                ((AssetEntry)res).Name = destination;
                res.ResRid = rid;
                res.ResType = resType;
                res.ResMeta = meta;
                res.IsAdded = true;
                res.IsDirty = true;
                if (given != null) res.AddedBundles.AddRange(given);
                Boot.Am.AddRes(res);
                Boot.Am.ModifyRes(rid, payload, meta);
                overlaid = false;
            }
            var readback = VerifyResReadback(rid, destination, resType, payload, meta, payloadSha);
            Projects.Save(project, projectPath);
            int[] finalIds = Membership(readback);
            return new JObj().Set("ok", true).Set("project", projectPath)
                .Set("destination", destination).Set("res_name", readback.Name)
                .Set("res_type", "0x" + resType.ToString("X8")).Set("res_type_code", resType)
                .Set("res_rid", rid.ToString("x16"))
                .Set("bytes", payload.Length).Set("sha256", payloadSha)
                .Set("res_meta_hex", Hex(meta))
                .Set("overlaid", overlaid).Set("created", !overlaid)
                .Set("bundle_ids", finalIds).Set("bundle_names", BundleNames(finalIds))
                .Set("original_identity_overwrite", IsAllowedOriginalIdentity(destination))
                .Set("modified_assets", Boot.Am.GetModifiedCount());
        }

        /// <summary>
        /// True when the owner EBX object graph references a GUID field (or a 16-byte GUID payload)
        /// equal to <paramref name="target"/>. Used by import-cas --kind chunk so a chunk can only be
        /// overlaid when its owner actually references that chunk GUID (audit-cp F5).
        /// </summary>
        static bool EbxGraphContainsGuid(object root, Guid target)
        {
            if (root == null) return false;
            bool found = false;
            MapDeep(root, delegate(object value)
            {
                if (found) return null;
                if (value is Guid)
                {
                    if ((Guid)value == target) { found = true; return value; }
                    return null;
                }
                byte[] bytes = value as byte[];
                if (bytes != null && bytes.Length == 16)
                {
                    if (new Guid(bytes) == target) { found = true; return value; }
                    return null;
                }
                string text = value as string;
                if (text != null)
                {
                    Guid parsed;
                    if (Guid.TryParse(text, out parsed) && parsed == target) { found = true; return value; }
                }
                return null;
            }, 0);
            return found;
        }

        /// <summary>
        /// Imports a staged ``.casrecord`` payload as the named asset's EBX record (--kind ebx,
        /// the default for movie ebx_edit specs), existing RES record (--kind res), or existing
        /// chunk (--kind chunk, with `<owner>#chunk:<guid>` or --chunk-guid; the owner EBX graph
        /// must reference that chunk GUID). The destination (chunk owner path for --kind chunk)
        /// obeys the same D35/owned-prefix allow-list as every other write verb. The CAS record's block codecs are decoded without decrypting
        /// anything (stored blocks, zlib, Oodle via the game's oo2core_9_win64.dll); unknown
        /// codecs are refused. The written record is read back before the project is saved.
        /// </summary>
        static JObj ImportCas(string projectPath, string assetRaw, string inPath, string kindOpt, string bundlesCsv, string chunkGuidOpt)
        {
            string kind = (kindOpt ?? "").Trim().ToLowerInvariant();
            string rawAsset = assetRaw ?? "";
            if (kind.Length == 0)
                kind = (!string.IsNullOrEmpty(chunkGuidOpt) || rawAsset.IndexOf("#chunk:", StringComparison.OrdinalIgnoreCase) >= 0) ? "chunk" : "ebx";
            if (kind != "ebx" && kind != "res" && kind != "chunk")
                throw new HarnessException("--kind must be ebx, res or chunk, not '" + kindOpt + "'");

            string destination;
            string owner = null;
            Guid chunkGuid = Guid.Empty;
            if (kind == "chunk")
            {
                int marker = rawAsset.IndexOf("#chunk:", StringComparison.OrdinalIgnoreCase);
                string ownerRaw;
                if (marker >= 0)
                {
                    ownerRaw = rawAsset.Substring(0, marker);
                    string suffix = rawAsset.Substring(marker + "#chunk:".Length).Trim();
                    if (!Guid.TryParse(suffix, out chunkGuid))
                        throw new HarnessException("asset chunk suffix is not a GUID: " + rawAsset);
                    if (!string.IsNullOrEmpty(chunkGuidOpt))
                    {
                        Guid explicitGuid;
                        if (!Guid.TryParse(chunkGuidOpt.Trim(), out explicitGuid))
                            throw new HarnessException("--chunk-guid is not a GUID: " + chunkGuidOpt);
                        if (explicitGuid != chunkGuid)
                            throw new HarnessException("--chunk-guid " + explicitGuid.ToString() + " does not match asset suffix " + chunkGuid.ToString());
                    }
                }
                else
                {
                    if (string.IsNullOrEmpty(chunkGuidOpt))
                        throw new HarnessException("import-cas --kind chunk needs <asset>#chunk:<guid> or --chunk-guid GUID");
                    if (!Guid.TryParse(chunkGuidOpt.Trim(), out chunkGuid))
                        throw new HarnessException("--chunk-guid is not a GUID: " + chunkGuidOpt);
                    ownerRaw = rawAsset;
                }
                if (string.IsNullOrEmpty(ownerRaw) || ownerRaw.Trim().Length == 0)
                    throw new HarnessException("import-cas --kind chunk needs the owner asset path before #chunk:");
                owner = RequireWriteTarget(ownerRaw, "import-cas chunk owner");
                destination = owner;
            }
            else
            {
                if (!string.IsNullOrEmpty(chunkGuidOpt))
                    throw new HarnessException("--chunk-guid is only valid with --kind chunk");
                destination = RequireWriteTarget(assetRaw, "import-cas destination");
            }

            if (string.IsNullOrEmpty(inPath)) throw new HarnessException("import-cas needs --in FILE");
            if (!File.Exists(inPath)) throw new HarnessException("input not found: " + inPath);
            byte[] recordBytes = File.ReadAllBytes(inPath);
            if (recordBytes.Length == 0) throw new HarnessException("input is empty: " + inPath);
            string recordSha = Sha256(recordBytes);
            JObj casInfo;
            byte[] payload = CasRecord.Decode(recordBytes, out casInfo);
            if (payload.Length == 0) throw new HarnessException("CAS record decoded to 0 bytes: " + inPath);
            string payloadSha = Sha256(payload);
            if (kind == "ebx" && !RawRiffEbx.IsRiffEbx(payload))
                throw new HarnessException("decoded CAS payload is not RIFF EBX: " + inPath);

            Boot.Start();
            Boot.RequireInitfs();
            var project = Projects.Open(projectPath);
            int[] given = BundleIds(bundlesCsv);
            var common = new JObj()
                .Set("ok", true).Set("project", projectPath)
                .Set("asset", destination).Set("destination", destination).Set("kind", kind)
                .Set("in", inPath).Set("bytes", payload.Length).Set("sha256", payloadSha)
                .Set("cas_record_bytes", recordBytes.Length).Set("cas_record_sha256", recordSha)
                .Set("cas_info", casInfo)
                .Set("original_identity_overwrite", IsAllowedOriginalIdentity(destination));

            if (kind == "ebx")
            {
                var entry = Boot.Am.GetEbxEntry(destination);
                if (entry == null) throw new HarnessException("no ebx asset named " + destination);
                if (given != null)
                    foreach (var id in given)
                        if (!entry.AddedBundles.Contains(id)) entry.AddedBundles.Add(id);
                var asset = RawRiffEbx.ReadBackRiff(payload);
                if (asset == null || !asset.IsValid || asset.Objects.Count() == 0)
                    throw new HarnessException("decoded RIFF EBX could not be parsed by EbxReader: " + inPath);
                string writerMode;
                EbxWriterUnblock.EnsureWritableBeforeSave(entry, asset, out writerMode);
                Boot.Am.ModifyEbx(entry.Name, asset);
                var rbEntry = Boot.Am.GetEbxEntry(destination);
                if (rbEntry == null)
                    throw new HarnessException("modified EBX " + destination + " is not readable back by name before save");
                var rbAsset = Boot.Am.GetEbx(rbEntry, false);
                if (rbAsset == null || !rbAsset.IsValid || rbAsset.FileGuid != asset.FileGuid ||
                    rbAsset.Objects.Count() != asset.Objects.Count())
                    throw new HarnessException("read-back of modified EBX " + destination + " failed before save");
                Projects.Save(project, projectPath);
                return common
                    .Set("file_guid", asset.FileGuid.ToString())
                    .Set("root_guid", asset.RootInstanceGuid.ToString())
                    .Set("object_count", asset.Objects.Count())
                    .Set("dependencies", asset.Dependencies.Select(g => g.ToString()).ToArray())
                    .Set("writer_mode", writerMode)
                    .Set("modified_assets", Boot.Am.GetModifiedCount());
            }

            if (kind == "chunk")
            {
                var chunkEntry = Boot.Am.GetChunkEntry(chunkGuid);
                if (chunkEntry == null)
                    throw new HarnessException("no chunk " + chunkGuid.ToString() + " in the asset manager (import-cas overlays an existing chunk; it does not create one)");
                var ownerEntry = Boot.Am.GetEbxEntry(owner);
                if (ownerEntry == null) throw new HarnessException("chunk owner asset not found: " + owner);
                var ownerAsset = Boot.Am.GetEbx(ownerEntry, false);
                if (ownerAsset == null || !EbxGraphContainsGuid(ownerAsset.RootObject, chunkGuid))
                    throw new HarnessException("chunk " + chunkGuid.ToString() + " is not referenced by owner " + owner +
                        " (import-cas --kind chunk only overlays a chunk the owner EBX graph references)");
                if (given != null)
                    foreach (var id in given)
                        if (!chunkEntry.AddedBundles.Contains(id)) chunkEntry.AddedBundles.Add(id);
                bool modified = Boot.Am.ModifyChunk(chunkGuid, payload, null);
                if (!modified)
                    throw new HarnessException("AssetManager.ModifyChunk refused chunk " + chunkGuid.ToString());
                var rbEntry = Boot.Am.GetChunkEntry(chunkGuid);
                if (rbEntry == null)
                    throw new HarnessException("chunk " + chunkGuid.ToString() + " is not readable back after ModifyChunk");
                byte[] rbBytes = null;
                try { rbBytes = ReadChunk(rbEntry); } catch { }
                if (!BytesEqual(rbBytes, payload))
                {
                    byte[] modData = RawModifiedData(rbEntry);
                    if (!BytesEqual(modData, payload))
                        throw new HarnessException("read-back chunk payload mismatch for " + chunkGuid.ToString());
                }
                Projects.Save(project, projectPath);
                return common
                    .Set("chunk_guid", chunkGuid.ToString())
                    .Set("owner", owner)
                    .Set("modified_assets", Boot.Am.GetModifiedCount());
            }

            // kind == "res": overlay an existing RES, keeping its resource id, type and metadata.
            var resEntry = Boot.Am.GetResEntry(destination);
            if (resEntry == null)
                throw new HarnessException("no RES named " + destination + " (import-cas --kind res overlays an existing RES; use import-res --res-type for a new RES)");
            ValidateResPayload(resEntry.ResType, payload, destination);
            if (given != null)
                foreach (var id in given)
                    if (!resEntry.AddedBundles.Contains(id)) resEntry.AddedBundles.Add(id);
            ulong resRid = resEntry.ResRid;
            uint resType = resEntry.ResType;
            byte[] resMeta = resEntry.ResMeta;
            Boot.Am.ModifyRes(resRid, payload, resMeta);
            var readback = VerifyResReadback(resRid, destination, resType, payload, resMeta, payloadSha);
            Projects.Save(project, projectPath);
            int[] finalIds = Membership(readback);
            return common
                .Set("res_name", readback.Name)
                .Set("res_type", "0x" + resType.ToString("X8")).Set("res_type_code", resType)
                .Set("res_rid", resRid.ToString("x16"))
                .Set("res_meta_hex", resMeta == null ? "" : Hex(resMeta))
                .Set("bundle_ids", finalIds).Set("bundle_names", BundleNames(finalIds))
                .Set("modified_assets", Boot.Am.GetModifiedCount());
        }

        static JObj EbxSet(string projectPath, string asset, string path, string value)
        {
            Boot.Start();
            Boot.RequireInitfs();
            var project = Projects.Open(projectPath);
            var entry = Ebx(asset);
            var ebx = Boot.Am.GetEbx(entry, false);
            object oldVal, newVal; Type fieldType;
            EbxPath.Set(ebx.RootObject, path, value, out oldVal, out newVal, out fieldType);
            if (fieldType == typeof(FrostySdk.Ebx.PointerRef)) ebx.Update();
            string writerMode;
            EbxWriterUnblock.EnsureWritableBeforeSave(entry, ebx, out writerMode);
            Boot.Am.ModifyEbx(entry.Name, ebx);
            Projects.Save(project, projectPath);
            var d = new EbxDumper();
            return new JObj().Set("ok", true).Set("project", projectPath).Set("asset", entry.Name).Set("path", path)
                .Set("field_type", fieldType.Name).Set("old", d.Dump(oldVal, path)).Set("new", d.Dump(newVal, path))
                .Set("writer_mode", writerMode)
                .Set("modified_assets", Boot.Am.GetModifiedCount());
        }

        /// <summary>
        /// Applies many ebx edits in one boot and one project save. A single ebx-set costs ~20 s because
        /// every call boots the editor and loads the project again, so a 89-op recipe took 31 min; the batch
        /// is the same work in the same order in one process. The ops file is tab-separated, one op per line:
        /// <c>asset&lt;TAB&gt;field.path&lt;TAB&gt;value</c>; blank lines and lines starting with # are skipped.
        /// </summary>
        static JObj EbxSetBatch(string projectPath, string opsPath)
        {
            Boot.Start();
            Boot.RequireInitfs();
            var project = Projects.Open(projectPath);
            if (!File.Exists(opsPath)) throw new HarnessException("no ops file: " + opsPath);
            var lines = File.ReadAllLines(opsPath, new UTF8Encoding(false));
            var d = new EbxDumper();
            var edits = new List<object>();
            var assets = new Dictionary<string, EbxAsset>(StringComparer.OrdinalIgnoreCase);
            var entries = new Dictionary<string, EbxAssetEntry>(StringComparer.OrdinalIgnoreCase);
            int n = 0;
            foreach (var raw in lines)
            {
                var line = raw.TrimEnd('\r');
                if (line.Length == 0 || line.StartsWith("#")) continue;
                var parts = line.Split('\t');
                if (parts.Length != 3)
                    throw new HarnessException("ops line " + (n + 1) + " is not <asset>TAB<path>TAB<value>: " + line);
                n++;
                var entry = Ebx(parts[0]);
                EbxAsset ebx;
                if (!assets.TryGetValue(entry.Name, out ebx))
                {
                    ebx = Boot.Am.GetEbx(entry, false);
                    assets[entry.Name] = ebx;
                    entries[entry.Name] = entry;
                }
                object oldVal, newVal; Type fieldType;
                EbxPath.Set(ebx.RootObject, parts[1], parts[2], out oldVal, out newVal, out fieldType);
                if (fieldType == typeof(FrostySdk.Ebx.PointerRef)) ebx.Update();
                Boot.Am.ModifyEbx(entry.Name, ebx);
                if (edits.Count < 500)
                    edits.Add(new JObj().Set("asset", entry.Name).Set("path", parts[1]).Set("field_type", fieldType.Name)
                        .Set("old", d.Dump(oldVal, parts[1])).Set("new", d.Dump(newVal, parts[1])));
            }
            string lastWriterMode = "stock";
            foreach (var kv in assets)
            {
                string mode;
                EbxWriterUnblock.EnsureWritableBeforeSave(entries[kv.Key], kv.Value, out mode);
                if (mode != "stock") lastWriterMode = mode;
            }
            Projects.Save(project, projectPath);
            return new JObj().Set("ok", true).Set("project", projectPath).Set("ops", n)
                .Set("writer_mode", lastWriterMode)
                .Set("modified_assets", Boot.Am.GetModifiedCount()).Set("edits", edits);
        }

        // ---- export
        // --legacy registers the legacy file manager before the project loads, so a project holding
        // import-legacy edits keeps them (without it the legacy entries would not be read back).
        static JObj ExportMod(string projectPath, string outPath, Dictionary<string, string> opts, bool legacy)
        {
            if (legacy) Boot.WantLegacy = true;
            Boot.Start();
            if (!File.Exists(projectPath)) throw new HarnessException("project not found: " + projectPath);
            var project = Projects.Open(projectPath);
            EbxWriterUnblock.EnsureTypeTablesRepaired();
            int legacyModified = LegacyModifiedCount();
            if (Boot.Am.GetModifiedCount() == 0 && legacyModified == 0) throw new HarnessException("project has no modified assets: " + projectPath);
            var ms = project.GetModSettings();
            var set = new[] {
                new[] { "Title", Opt(opts, "title", null) }, new[] { "Author", Opt(opts, "author", null) },
                new[] { "Version", Opt(opts, "version", null) }, new[] { "Category", Opt(opts, "category", "") },
                new[] { "Description", Opt(opts, "description", "") } };
            foreach (var kv in set)
            {
                var pi = ms.GetType().GetProperty(kv[0]);
                if (pi == null) throw new HarnessException("ModSettings has no " + kv[0]);
                pi.SetValue(ms, kv[1], null);
            }
            var dir = Path.GetDirectoryName(Path.GetFullPath(outPath));
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            project.WriteToMod(outPath, ms);
            if (!File.Exists(outPath)) throw new HarnessException("WriteToMod wrote nothing to " + outPath);
            return new JObj().Set("ok", true).Set("project", projectPath).Set("out", outPath)
                .Set("bytes", new FileInfo(outPath).Length).Set("title", ms.Title).Set("author", ms.Author)
                .Set("version", ms.Version).Set("category", ms.Category).Set("modified_assets", Boot.Am.GetModifiedCount())
                .Set("modified_legacy", legacyModified);
        }
    }

    // ------------------------------------------------------------------ texture import

    /// <summary>
    /// The body of TexturePlugin.TextureImporter's task callback, without the FrostyTaskWindow.
    /// Mirrors MMC's TextureImporter (read from its IL) and Frosty Toolsuite's import path:
    /// make a DDS in the texture's own pixel format, read its header, build a new Texture,
    /// CalculateMipData, ModifyChunk (or AddChunk when the profile must add chunks), SetData,
    /// AssetNameHash, ModifyRes, LinkAsset.
    /// </summary>
    static class TextureImport
    {
        class Dds
        {
            public int Width, Height, Depth, Mips;
            public string Format;  // Frosty pixel format name, or null if unknown
            public string Label;   // human-readable source format
            public bool Srgb;
            public int HeaderSize;
        }

        internal static string Import(Texture orig, EbxAssetEntry ebx, ResAssetEntry res, string inPath, bool raw)
        {
            if (orig.Type != TextureType.TT_2d)
                throw new HarnessException("only 2D textures are supported headless (this one is " + orig.Type + ")");
            byte[] input = File.ReadAllBytes(inPath);
            string note;
            byte[] dds;
            var ext = Path.GetExtension(inPath).ToLowerInvariant();
            if (ext == ".dds")
            {
                var h = ReadHeader(input);
                if (h.Format == orig.PixelFormat || (raw && h.Format != null))
                {
                    dds = input;
                    note = "DDS imported as is (" + h.Format + ")";
                }
                else if (raw)
                {
                    throw new HarnessException("--raw: DDS pixel format is not one Frosty knows");
                }
                else
                {
                    // Re-encode into the texture's own format: DDS -> PNG -> DDS(orig format), both
                    // through the editor's native dxtex.dll (no window involved).
                    var png = Convert(input, TexturePlugin.ImageFormat.DDS, null);
                    dds = Convert(png, TexturePlugin.ImageFormat.PNG, orig);
                    note = "DDS " + h.Label + " re-encoded to " + orig.PixelFormat + " via dxtex";
                }
            }
            else
            {
                TexturePlugin.ImageFormat fmt;
                if (!TexturePlugin.FrostyTextureEditor.TryGetImageFormat(inPath, out fmt))
                    throw new HarnessException("unsupported input type " + ext + " (use .png, .tga, .hdr or .dds)");
                dds = Convert(input, fmt, orig);
                note = ext.TrimStart('.').ToUpperInvariant() + " encoded to " + orig.PixelFormat + " via dxtex";
            }

            var hdr = ReadHeader(dds);
            string pixelFormat;
            TextureFlags flags;
            if (!ReferenceEquals(dds, input))
            {
                // Encoded by dxtex into the texture's own format (TextureImporter does the same).
                pixelFormat = orig.PixelFormat;
                flags = (TextureFlags)((int)orig.Flags & 2);
            }
            else
            {
                pixelFormat = hdr.Format;
                flags = hdr.Srgb ? (TextureFlags)2 : (TextureFlags)0;
                bool origSrgb = orig.PixelFormat.Contains("SRGB") || ((int)orig.Flags & 2) != 0;
                if (origSrgb && !hdr.Srgb) throw new HarnessException("this texture is SRGB: the DDS must use an SRGB format");
            }
            if (pixelFormat == null) throw new HarnessException("unsupported DDS pixel format in " + inPath);
            if (hdr.Width <= 0 || hdr.Height <= 0 || hdr.Width > 16384 || hdr.Height > 16384)
                throw new HarnessException("texture dimensions " + hdr.Width + "x" + hdr.Height + " are invalid for Direct3D 11");
            int mipCount = Math.Max(1, hdr.Mips);
            if (mipCount > 1 + (int)Math.Floor(Math.Log(Math.Max(hdr.Width, hdr.Height), 2)) || mipCount > 15)
                throw new HarnessException("invalid mip count " + mipCount + " for " + hdr.Width + "x" + hdr.Height);
            if (Frosty.Core.Viewport.TextureUtils.IsCompressedFormat(pixelFormat) && orig.MipCount > 1 && (hdr.Width % 4 != 0 || hdr.Height % 4 != 0))
                throw new HarnessException("width/height must be divisible by 4 for compressed formats with mips");

            var am = Boot.Am;
            var chunkEntry = am.GetChunkEntry(orig.ChunkId);
            byte[] data = new byte[dds.Length - hdr.HeaderSize];
            Buffer.BlockCopy(dds, hdr.HeaderSize, data, 0, data.Length);

            var newTex = new Texture(orig.Type, pixelFormat, (ushort)hdr.Width, (ushort)hdr.Height, 1, orig.Version, orig.ResourceMeta);
            newTex.FirstMip = orig.FirstMip;
            if (mipCount <= orig.FirstMip) newTex.FirstMip = 0;
            newTex.TextureGroup = orig.TextureGroup;
            newTex.CalculateMipData((byte)mipCount, Frosty.Core.Viewport.TextureUtils.GetFormatBlockSize(pixelFormat),
                Frosty.Core.Viewport.TextureUtils.IsCompressedFormat(pixelFormat), (uint)data.Length);
            newTex.Flags = flags;
            newTex.Flags = newTex.Flags | (TextureFlags)((int)orig.Flags & 0xFD);

            bool streamed = ((int)newTex.Flags & 8) != 0;
            if (ProfilesLibrary.MustAddChunks && chunkEntry != null && chunkEntry.Bundles.Count == 0 && !chunkEntry.IsAdded)
            {
                var superBundles = chunkEntry.SuperBundles;
                orig.ChunkId = am.AddChunk(data, null, streamed ? null : newTex, new int[0]);
                chunkEntry = am.GetChunkEntry(orig.ChunkId);
                chunkEntry.AddedSuperBundles.AddRange(superBundles);
            }
            else
            {
                am.ModifyChunk(orig.ChunkId, data, (!streamed && newTex.Type == TextureType.TT_2d) ? newTex : null);
            }
            for (int i = 0; i < 4; i++) newTex.Unknown3[i] = orig.Unknown3[i];
            newTex.SetData(orig.ChunkId, am);
            if (ProfilesLibrary.IsLoaded(new[] { (ProfileVersion)20260605, (ProfileVersion)20260612 }))
                newTex.AssetNameHash = unchecked((ulong)Utils.HashString64(res.Name, true));
            else
                newTex.AssetNameHash = (ulong)(uint)Frosty.Hash.Fnv1.HashString(res.Name);
            ulong resRid = orig.ResourceId;
            orig.Dispose();
            am.ModifyRes(resRid, newTex);
            res.LinkAsset(chunkEntry);
            ebx.LinkAsset(res);
            Console.Error.WriteLine("harness: imported " + ebx.Name + " " + pixelFormat + " " + hdr.Width + "x" + hdr.Height + " mips=" + mipCount);
            return note;
        }

        /// <summary>Image bytes -> DDS bytes in the texture's own format (dest != null), or DDS -> PNG (dest == null).</summary>
        static byte[] Convert(byte[] src, TexturePlugin.ImageFormat srcFormat, Texture dest)
        {
            var blob = new TexturePlugin.BlobData();
            try
            {
                if (dest == null)
                    TexturePlugin.FrostyTextureEditor.ConvertDDSToImage(src, src.LongLength, TexturePlugin.ImageFormat.PNG, ref blob);
                else
                {
                    var options = TexturePlugin.FrostyTextureEditor.ResolveImportOptions(dest, srcFormat);
                    TexturePlugin.FrostyTextureEditor.ConvertImageToDDS(src, src.LongLength, srcFormat, options, ref blob);
                }
                var outBytes = blob.Data;
                if (outBytes == null || outBytes.Length == 0) throw new HarnessException("dxtex conversion produced no data");
                return outBytes;
            }
            finally
            {
                try { TexturePlugin.FrostyTextureEditor.ReleaseBlob(blob); } catch { }
            }
        }

        static Dds ReadHeader(byte[] b)
        {
            if (b.Length < 128 || BitConverter.ToUInt32(b, 0) != 0x20534444) throw new HarnessException("not a DDS file");
            var h = new Dds();
            h.Height = BitConverter.ToInt32(b, 12);
            h.Width = BitConverter.ToInt32(b, 16);
            h.Depth = BitConverter.ToInt32(b, 24);
            h.Mips = BitConverter.ToInt32(b, 28);
            uint pfFlags = BitConverter.ToUInt32(b, 80);
            string fourCC = Encoding.ASCII.GetString(b, 84, 4);
            uint bits = BitConverter.ToUInt32(b, 88);
            uint rMask = BitConverter.ToUInt32(b, 92), gMask = BitConverter.ToUInt32(b, 96), bMask = BitConverter.ToUInt32(b, 100), aMask = BitConverter.ToUInt32(b, 104);
            h.HeaderSize = 128;
            if ((pfFlags & 0x4) != 0 && fourCC == "DX10")
            {
                if (b.Length < 148) throw new HarnessException("truncated DX10 DDS header");
                h.HeaderSize = 148;
                int dxgi = BitConverter.ToInt32(b, 128);
                switch (dxgi)
                {
                    case 28: h.Format = "R8G8B8A8_UNORM"; break;
                    case 29: h.Format = "R8G8B8A8_SRGB"; h.Srgb = true; break;
                    case 61: h.Format = "R8_UNORM"; break;
                    case 10: h.Format = "R16G16B16A16_FLOAT"; break;
                    case 71: h.Format = "BC1_UNORM"; break;
                    case 72: h.Format = "BC1_SRGB"; h.Srgb = true; break;
                    case 77: h.Format = "BC3_UNORM"; break;
                    case 78: h.Format = "BC3_SRGB"; h.Srgb = true; break;
                    case 80: h.Format = "BC4_UNORM"; break;
                    case 83: h.Format = "BC5_UNORM"; break;
                    case 95: h.Format = "BC6U_FLOAT"; break;
                    case 98: h.Format = "BC7_UNORM"; break;
                    case 99: h.Format = "BC7_SRGB"; h.Srgb = true; break;
                }
            }
            else if ((pfFlags & 0x4) != 0)
            {
                switch (fourCC)
                {
                    case "DXT1": h.Format = "BC1_UNORM"; break;
                    case "DXT5": h.Format = "BC3_UNORM"; break;
                    case "ATI1": case "BC4U": h.Format = "BC4_UNORM"; break;
                    case "ATI2": case "BC5U": h.Format = "BC5_UNORM"; break;
                }
            }
            else if (bits == 32 && rMask == 0x000000FF && gMask == 0x0000FF00 && bMask == 0x00FF0000 && aMask == 0xFF000000)
            {
                h.Format = "R8G8B8A8_UNORM";
            }
            else if (bits == 32 && rMask == 0x00FF0000 && gMask == 0x0000FF00 && bMask == 0x000000FF)
            {
                h.Label = "B8G8R8A8 (no Frosty format)";
            }
            if (h.Label == null) h.Label = h.Format ?? ("unknown (fourCC " + fourCC.TrimEnd('\0') + ", " + bits + " bpp)");
            return h;
        }
    }

    // ------------------------------------------------------------------ ebx reflection

    static class EbxReflect
    {
        internal static bool IsLeaf(Type t)
        {
            return t.IsPrimitive || t.IsEnum || t == typeof(string) || t == typeof(Guid) || t == typeof(decimal);
        }

        internal static IEnumerable<PropertyInfo> Fields(Type t)
        {
            return t.GetProperties(BindingFlags.Public | BindingFlags.Instance)
                .Where(p => p.CanRead && p.GetIndexParameters().Length == 0 && p.GetGetMethod() != null)
                .Where(p => p.DeclaringType != typeof(object));
        }

        internal static bool IsVecLike(Type t)
        {
            var names = Fields(t).Where(p => p.PropertyType == typeof(float)).Select(p => p.Name.ToLowerInvariant()).ToList();
            return names.Contains("x") && names.Contains("y") && names.Contains("z") && names.Count <= 4;
        }

        internal static object Instance(Type t)
        {
            return t.IsValueType ? Activator.CreateInstance(t) : Activator.CreateInstance(t);
        }
    }

    class EbxDumper
    {
        readonly Dictionary<object, string> seen = new Dictionary<object, string>(new RefEq());
        public readonly List<object> ColorFields = new List<object>();
        public int FieldCount;
        const int MaxDepth = 64;

        class RefEq : IEqualityComparer<object>
        {
            public new bool Equals(object a, object b) { return ReferenceEquals(a, b); }
            public int GetHashCode(object o) { return RuntimeHelpers.GetHashCode(o); }
        }

        public object Dump(object v, string path) { return Dump(v, path, 0); }

        object Dump(object v, string path, int depth)
        {
            if (v == null) return null;
            var t = v.GetType();
            if (t.IsEnum) return v.ToString();
            if (t == typeof(Guid)) return v.ToString();
            if (EbxReflect.IsLeaf(t)) return v;
            if (depth > MaxDepth) return "<depth limit>";
            if (t.Name == "CString") return v.ToString();
            if (t.Name == "PointerRef") return DumpPointer(v, path, depth);
            if (t.Name == "BoxedValueRef")
            {
                // Preserve the old display field while exposing typed values and pointers.
                var boxed = new JObj().Set("$BoxedValueRef", v.ToString());
                var value = t.GetProperty("Value");
                if (value != null) boxed.Set("value", Dump(value.GetValue(v, null), path + ".value", depth + 1));
                boxed.Set("resolved", ResolveBoxed(v));
                return boxed;
            }
            if (t.Name == "ResourceRef" || t.Name == "FileRef" || t.Name == "TypeRef" || t.Name == "EbxImportReference")
                return new JObj().Set("$" + t.Name, v.ToString());
            var list = v as IList;
            if (list != null)
            {
                var arr = new List<object>(list.Count);
                for (int i = 0; i < list.Count; i++) arr.Add(Dump(list[i], path + "[" + i + "]", depth + 1));
                return arr;
            }
            if (!t.IsValueType)
            {
                string prev;
                if (seen.TryGetValue(v, out prev)) return new JObj().Set("$ref", prev);
                seen[v] = path;
            }
            var o = new JObj().Set("$type", t.Name);
            var gm = t.GetMethod("GetInstanceGuid", Type.EmptyTypes);
            if (gm != null) { try { o.Set("$guid", gm.Invoke(v, null).ToString()); } catch { } }
            if (EbxReflect.IsVecLike(t)) NoteColor(path, t, v);
            foreach (var p in EbxReflect.Fields(t))
            {
                object fv;
                try { fv = p.GetValue(v, null); } catch (Exception ex) { fv = "<error: " + ex.GetBaseException().Message + ">"; }
                var fp = path.Length == 0 ? p.Name : path + "." + p.Name;
                FieldCount++;
                var lname = p.Name.ToLowerInvariant();
                if ((lname.Contains("color") || lname.Contains("colour") || lname.Contains("tint")) && !EbxReflect.IsVecLike(p.PropertyType))
                    NoteColor(fp, p.PropertyType, fv);
                o.Set(p.Name, Dump(fv, fp, depth + 1));
            }
            return o;
        }

        void NoteColor(string path, Type t, object v)
        {
            if (ColorFields.Count >= 2000) return;
            object shown = null;
            if (v != null && EbxReflect.IsLeaf(v.GetType())) shown = v.GetType().IsEnum ? v.ToString() : v;
            else if (v != null && EbxReflect.IsVecLike(v.GetType()))
            {
                var vals = EbxReflect.Fields(v.GetType()).Where(p => p.PropertyType == typeof(float)).Select(p => (object)(float)p.GetValue(v, null)).ToList();
                shown = vals;
            }
            ColorFields.Add(new JObj().Set("path", path).Set("type", t.Name).Set("value", shown));
        }

        /// <summary>
        /// Resolve a BoxedValueRef to the name a reader needs. The box's own ToString() is only its
        /// category ("BoxedValueRef 'Pointer'"), so the chooser's four score-widget interface defaults
        /// all read as "Pointer" and the name had to be fished out of the nested value node. Emit
        /// kind/name/asset_type/value_guid beside the old display field instead. The kinds are the
        /// contract `tools/mmc_harness/boxed_values.py` reads, and both sides must agree on what
        /// `Dump` actually writes: "null" (no value, or a Null PointerRef, which `DumpPointer`
        /// serialises as null), "string" (CString, Enum, and a raw CLR string or Guid, which `Dump`
        /// serialises as a JSON string; name = the text), "meta_reference" (name = AssetName),
        /// "pointer" (an external PointerRef: name = the target asset, value_guid = its file GUID),
        /// "value" (a leaf number/bool, no name) and "struct" (anything else). Bundle membership is
        /// NOT resolved here: it lives in the BundleRefTable's res payload, which this dumper does
        /// not decode (see DYNAMIC_PRESENTATION_RESEARCH.md, "Boxed / meta-reference values").
        /// </summary>
        static JObj ResolveBoxed(object boxed)
        {
            var t = boxed.GetType();
            var display = boxed.ToString() ?? "";
            const string prefix = "BoxedValueRef '";
            var category = display;
            if (category.StartsWith(prefix) && category.EndsWith("'"))
                category = category.Substring(prefix.Length, category.Length - prefix.Length - 1);
            var o = new JObj().Set("category", category);
            var vp = t.GetProperty("Value");
            object raw = null;
            if (vp != null) { try { raw = vp.GetValue(boxed, null); } catch (Exception) { } }
            if (raw == null) return o.Set("kind", "null");
            var rt = raw.GetType();
            if (rt.Name == "CString") return o.Set("kind", "string").Set("name", raw.ToString());
            var name = rt.GetProperty("AssetName");
            if (name != null)
            {
                o.Set("kind", "meta_reference").Set("asset_type", rt.Name);
                try
                {
                    var named = name.GetValue(raw, null);
                    o.Set("name", named == null ? null : named.ToString());
                }
                catch (Exception) { }
                var guid = rt.GetMethod("GetInstanceGuid", Type.EmptyTypes);
                if (guid != null) { try { o.Set("value_guid", guid.Invoke(raw, null).ToString()); } catch (Exception) { } }
                return o;
            }
            if (rt.Name == "PointerRef")
            {
                // A PointerRef box is the box's own asset reference (ScoreHud_Standard in the scoreHud
                // widgets). External carries the target's file GUID, resolved to its name the same way
                // DumpPointer does; internal has no asset name and stays unnamed rather than invented.
                // A Null pointer is what `DumpPointer` writes as a null value, so it is the empty box
                // and not a reference: `resolve_node` answers `null` for it too.
                string pointerType = null;
                try { pointerType = Boot.Member(raw, "Type").ToString(); } catch (Exception) { }
                if (pointerType == "Null") return o.Set("kind", "null");
                o.Set("kind", "pointer");
                if (pointerType == "External")
                {
                    try
                    {
                        var ext = Boot.Member(raw, "External");
                        var fileGuid = (Guid)Boot.Member(ext, "FileGuid");
                        try { var e = Boot.Am.GetEbxEntry(fileGuid); if (e != null) o.Set("name", e.Name); } catch { }
                        o.Set("value_guid", fileGuid.ToString());
                    }
                    catch (Exception) { }
                }
                return o;
            }
            if (rt.IsEnum) return o.Set("kind", "string").Set("name", raw.ToString());
            // `Dump` serialises a CLR string and a Guid as JSON strings, so the reader answers
            // `string` + the text for both; classifying them as `value` would disagree with the
            // export the reader actually sees.
            if (rt == typeof(string) || rt == typeof(Guid))
                return o.Set("kind", "string").Set("name", raw.ToString());
            if (EbxReflect.IsLeaf(rt)) return o.Set("kind", "value").Set("name", null);
            return o.Set("kind", "struct");
        }

        object DumpPointer(object pr, string path, int depth)
        {
            var type = Boot.Member(pr, "Type").ToString();
            if (type == "Null") return null;
            if (type == "Internal") return Dump(Boot.Member(pr, "Internal"), path, depth + 1);
            var ext = Boot.Member(pr, "External");
            var fileGuid = (Guid)Boot.Member(ext, "FileGuid");
            var classGuid = (Guid)Boot.Member(ext, "ClassGuid");
            string name = null;
            try { var e = Boot.Am.GetEbxEntry(fileGuid); if (e != null) name = e.Name; } catch { }
            return new JObj().Set("$external", name).Set("file_guid", fileGuid.ToString()).Set("class_guid", classGuid.ToString());
        }
    }

    /// <summary>Field paths: Name.Sub[2].x ; internal PointerRefs are followed transparently.</summary>
    static class EbxPath
    {
        class Seg { public string Name; public int Index = -1; }

        static List<Seg> Parse(string path)
        {
            var segs = new List<Seg>();
            foreach (var part in path.Split('.'))
            {
                if (part.Length == 0) throw new HarnessException("bad field path: " + path);
                int b = part.IndexOf('[');
                string name = b < 0 ? part : part.Substring(0, b);
                if (name.Length > 0) segs.Add(new Seg { Name = name });
                while (b >= 0)
                {
                    int e = part.IndexOf(']', b);
                    if (e < 0) throw new HarnessException("bad field path: " + path);
                    segs.Add(new Seg { Index = int.Parse(part.Substring(b + 1, e - b - 1), CultureInfo.InvariantCulture) });
                    b = part.IndexOf('[', e);
                }
            }
            if (segs.Count == 0) throw new HarnessException("empty field path");
            return segs;
        }

        static object Deref(object v)
        {
            if (v != null && v.GetType().Name == "PointerRef")
            {
                var type = Boot.Member(v, "Type").ToString();
                if (type == "Internal") return Boot.Member(v, "Internal");
                throw new HarnessException("path goes through a " + type + " pointer; only internal objects can be edited");
            }
            return v;
        }

        static PropertyInfo Prop(object cur, string name)
        {
            var p = EbxReflect.Fields(cur.GetType()).FirstOrDefault(x => x.Name == name)
                ?? EbxReflect.Fields(cur.GetType()).FirstOrDefault(x => string.Equals(x.Name, name, StringComparison.OrdinalIgnoreCase));
            if (p == null) throw new HarnessException(cur.GetType().Name + " has no field " + name);
            return p;
        }

        static object Get(object cur, Seg s, out Type t)
        {
            if (s.Index >= 0)
            {
                var list = cur as IList;
                if (list == null) throw new HarnessException("[" + s.Index + "] on a non-list " + cur.GetType().Name);
                if (s.Index >= list.Count) throw new HarnessException("index " + s.Index + " out of range (" + list.Count + ")");
                var gen = cur.GetType().IsGenericType ? cur.GetType().GetGenericArguments()[0] : typeof(object);
                t = gen;
                return list[s.Index];
            }
            var p = Prop(cur, s.Name);
            t = p.PropertyType;
            return p.GetValue(cur, null);
        }

        static void Put(object cur, Seg s, object v)
        {
            if (s.Index >= 0) { ((IList)cur)[s.Index] = v; return; }
            var p = Prop(cur, s.Name);
            if (!p.CanWrite) throw new HarnessException("field " + s.Name + " is read-only");
            p.SetValue(cur, v, null);
        }

        internal static void Set(object root, string path, string value, out object oldVal, out object newVal, out Type fieldType)
        {
            var segs = Parse(path);
            object o, n; Type ft;
            SetIn(root, segs, 0, value, out o, out n, out ft);
            oldVal = o; newVal = n; fieldType = ft;
        }

        // Returns the (possibly boxed value-type) object after the change, so callers can write structs back.
        static object SetIn(object cur, List<Seg> segs, int i, string value, out object oldVal, out object newVal, out Type fieldType)
        {
            cur = Deref(cur);
            if (cur == null) throw new HarnessException("null object on the path");
            Type t;
            var child = Get(cur, segs[i], out t);
            if (i == segs.Count - 1)
            {
                // Explicit owned/research pointer replacement; normal field editing keeps its old semantics.
                if (t == typeof(FrostySdk.Ebx.PointerRef) && value.StartsWith("asset:", StringComparison.Ordinal))
                {
                    var targetName = value.Substring(6);
                    if (!Commands.IsAllowedWriteTarget(targetName))
                        throw new HarnessException("pointer replacement target must be under mu/presentation/ or mu/research/ (or an allow-listed original-identity path)");
                    var previous = (FrostySdk.Ebx.PointerRef)child;
                    if (previous.Type.ToString() != "External")
                        throw new HarnessException("pointer replacement requires an existing external pointer");
                    var target = Boot.Am.GetEbxEntry(targetName);
                    if (target == null) throw new HarnessException("pointer target not found: " + targetName);
                    var source = Boot.Am.GetEbxEntry(previous.External.FileGuid);
                    if (source == null || source.Type != target.Type)
                        throw new HarnessException("pointer target type must match the original external asset");
                    if (Boot.Am.GetEbx(source, false).RootInstanceGuid != previous.External.ClassGuid)
                        throw new HarnessException("pointer replacement supports asset roots only, not exported subobjects");
                    var asset = Boot.Am.GetEbx(target, false);
                    var replacement = new FrostySdk.Ebx.PointerRef(new EbxImportReference {
                        FileGuid = asset.FileGuid, ClassGuid = asset.RootInstanceGuid });
                    fieldType = t; oldVal = previous; newVal = replacement;
                    Put(cur, segs[i], replacement);
                    return cur;
                }
                var deref = Deref(child);
                fieldType = deref != null ? deref.GetType() : t;
                oldVal = Snapshot(deref);
                var nv = Values.Convert(fieldType, deref, value);
                newVal = nv;
                if (child != null && child.GetType().Name == "PointerRef")
                {
                    if (!ReferenceEquals(nv, deref)) throw new HarnessException("cannot replace an object behind a pointer");
                }
                else Put(cur, segs[i], nv);
                return cur;
            }
            bool isPointer = child != null && child.GetType().Name == "PointerRef";
            var updated = SetIn(child, segs, i + 1, value, out oldVal, out newVal, out fieldType);
            if (!isPointer && updated != null && updated.GetType().IsValueType) Put(cur, segs[i], updated);
            return cur;
        }

        static object Snapshot(object v)
        {
            if (v == null || EbxReflect.IsLeaf(v.GetType()) || v.GetType().Name == "CString") return v;
            if (EbxReflect.IsVecLike(v.GetType()))
            {
                var o = new JObj();
                foreach (var p in EbxReflect.Fields(v.GetType())) o.Set(p.Name, p.GetValue(v, null));
                return o;
            }
            return v.ToString();
        }
    }

    static class Values
    {
        static ulong Bits(object o)
        {
            if (o is uint) return (uint)o;
            if (o is int) return unchecked((uint)(int)o);
            if (o is ulong) return (ulong)o;
            if (o is long) return unchecked((ulong)(long)o);
            return 0;
        }

        internal static object Convert(Type t, object old, string s)
        {
            var inv = CultureInfo.InvariantCulture;
            if (s.StartsWith("#"))
            {
                var hex = s.Substring(1);
                if ((hex.Length != 6 && hex.Length != 8) || !hex.All(Uri.IsHexDigit))
                    throw new HarnessException("colour must be #RRGGBB or #RRGGBBAA, not " + s);
                uint rgb = uint.Parse(hex.Substring(0, 6), NumberStyles.HexNumber, inv);
                int alpha = hex.Length == 8 ? int.Parse(hex.Substring(6, 2), NumberStyles.HexNumber, inv) : -1;
                float r = ((rgb >> 16) & 0xFF) / 255f, g = ((rgb >> 8) & 0xFF) / 255f, b = (rgb & 0xFF) / 255f;
                if (EbxReflect.IsVecLike(t))
                {
                    var target = old ?? EbxReflect.Instance(t);
                    foreach (var p in EbxReflect.Fields(t).Where(p => p.PropertyType == typeof(float)))
                    {
                        var n = p.Name.ToLowerInvariant();
                        if (n == "x") p.SetValue(target, r, null);
                        else if (n == "y") p.SetValue(target, g, null);
                        else if (n == "z") p.SetValue(target, b, null);
                        else if (n == "w" && alpha >= 0) p.SetValue(target, alpha / 255f, null);
                    }
                    return target;
                }
                if (t == typeof(uint) || t == typeof(int) || t == typeof(ulong) || t == typeof(long))
                {
                    ulong oldBits = Bits(old);
                    ulong a = alpha >= 0 ? (ulong)alpha << 24 : (oldBits & 0xFF000000UL);
                    ulong packed = a | rgb;
                    if (t == typeof(uint)) return (uint)packed;
                    if (t == typeof(int)) return unchecked((int)(uint)packed);
                    if (t == typeof(ulong)) return packed;
                    return (long)packed;
                }
                throw new HarnessException("a colour can't be written to a " + t.Name + " field");
            }
            if (t == typeof(string)) return s;
            if (t.Name == "CString") return Activator.CreateInstance(t, s);
            if (t == typeof(bool)) return bool.Parse(s);
            if (t.IsEnum) return Enum.Parse(t, s, true);
            if (t == typeof(Guid)) return Guid.Parse(s);
            if (t.IsPrimitive) return System.Convert.ChangeType(s.StartsWith("0x") ? (object)System.Convert.ToUInt64(s.Substring(2), 16) : s, t, inv);
            throw new HarnessException("can't set a " + t.Name + " field from a string (point the path at one of its members)");
        }
    }

    // ------------------------------------------------------------------ MMC plugin reflection

    /// <summary>
    /// MMC's plugin DLLs are not compile-time references (build.sh's reference list is fixed), so
    /// DuplicationPlugin and MeshSetPlugin are loaded by name through Program's AssemblyResolve and
    /// their members are reached by reflection. Types are matched on the simple name because the
    /// plugin nests them inside its main class (DuplicationPlugin.DuplicationTool+MeshExtension).
    /// </summary>
    static class Plugins
    {
        static readonly Dictionary<string, Assembly> assemblies = new Dictionary<string, Assembly>(StringComparer.OrdinalIgnoreCase);
        static readonly Dictionary<string, Type> types = new Dictionary<string, Type>(StringComparer.OrdinalIgnoreCase);

        internal static Assembly Load(string name)
        {
            Assembly a;
            if (assemblies.TryGetValue(name, out a)) return a;
            foreach (var la in AppDomain.CurrentDomain.GetAssemblies())
                if (string.Equals(la.GetName().Name, name, StringComparison.OrdinalIgnoreCase)) { assemblies[name] = la; return la; }
            try { a = Assembly.Load(new AssemblyName(name)); }
            catch (Exception) { a = null; }
            if (a == null)
            {
                var p = Path.Combine(Program.EditorDir, "Plugins", name + ".dll");
                if (!File.Exists(p)) throw new HarnessException("MMC plugin not found: " + p + " (check MU_MMC_EDITOR_DIR)");
                a = Assembly.LoadFrom(p);
            }
            assemblies[name] = a;
            return a;
        }

        internal static Type FindType(string dll, string simpleName)
        {
            var key = dll + "!" + simpleName;
            Type t;
            if (types.TryGetValue(key, out t)) return t;
            Type[] all;
            try { all = Load(dll).GetTypes(); }
            catch (ReflectionTypeLoadException ex) { all = ex.Types.Where(x => x != null).ToArray(); }
            t = all.FirstOrDefault(x => x.Name == simpleName);
            if (t == null) throw new HarnessException(dll + " has no type " + simpleName + " (the MMC editor version changed)");
            types[key] = t;
            return t;
        }

        internal static MethodInfo Method(Type t, string name, int paramCount)
        {
            var m = t.GetMethods(BindingFlags.Public | BindingFlags.Static | BindingFlags.Instance)
                .FirstOrDefault(x => x.Name == name && x.GetParameters().Length == paramCount);
            if (m == null)
                throw new HarnessException(t.FullName + " has no " + name + " with " + paramCount + " parameter(s) (the MMC editor version changed)");
            return m;
        }

        /// <summary>A receiver for an instance member: a constructor when the type has one an
        /// uninitialized object when it does not (it is only a receiver, its fields are not read).</summary>
        internal static object Make(Type t)
        {
            try { return Activator.CreateInstance(t, true); }
            catch (Exception) { return FormatterServices.GetUninitializedObject(t); }
        }

        internal static object Invoke(MethodInfo m, object target, params object[] args)
        {
            try { return m.Invoke(target, args); }
            catch (TargetInvocationException ex)
            {
                var inner = ex.InnerException == null ? ex : ex.InnerException;
                throw new HarnessException(
                    m.DeclaringType.Name + "." + m.Name + " failed: " + inner.GetType().Name + ": " + inner.Message,
                    inner);
            }
        }
    }

    // ------------------------------------------------------------------ duplicate-face

    /// <summary>
    /// Duplicates one shipped player-head folder into a new asset, aligned 1-to-1 with MMC Editor's
    /// DuplicationPlugin.DuplicatePlayerFaceMenuExtension (MOD_REVERSE_ENGINEERING §5,
    /// CYBERFACE_TIER_T_PLAN §2.5, FACESCAN_IN_GAME_DIAGNOSIS.md):
    /// 1. Skip the plugin's 9 unwanted EBX types (BundleRefTableBlueprint*, StrandHair*,
    ///    *Shader*Preset, GpuDeformBaseMeshAsset) and any asset whose DisplayName/leaf contains
    ///    "rootcolor" or "tipcolor" (case-insensitive).
    /// 2. Ensure MeshVariationDb is loaded before duplicating.
    /// 3. Dispatch each remaining EBX directly to its matching DuplicateAssetExtension subclass
    ///    (via TypeLibrary.IsSubClassOf, falling back to the base "null" extension) calling
    ///    extension.DuplicateAsset(entry, target, false, null) — never DuplicationTool.DuplicateAsset
    ///    or a fallback DuplicateRes loop.
    /// 4. Add ONLY ObjectBlueprint and TextureAsset duplicates to playerhead_brt via
    ///    BundleRefTableResourceV2/BundleRefTableResource.DupeAsset(newLower, oldLower) and commit
    ///    with a single AssetManager.ModifyRes(brtEntry.ResRid, headBrt) after the loop; track
    ///    brt_head_added for the head ObjectBlueprint itself.
    /// 5. Rewrite external PointerRefs strictly on the plugin's ObjectBlueprint (Object.Internal.Mesh)
    ///    and MeshVariationDatabase (Entries[0].Mesh, Entries[0].Materials[].Material,
    ///    Entries[0].Materials[].MaterialVariation.Internal.Shader.TextureParameters[].Value) fields, with
    ///    zero substring string rewrites (preserving OldRootGuid, exported subobjects, EbxWriterUnblock,
    ///    and raw-RIFF guards).
    /// 6. Run DuplicatePlayerFaceMenuExtension.UpdateSBDTextures on duplicated SkinnedMeshAsset
    ///    entries only with the old-to-new asset Guid map (behaviourally identical to the plugin, N1).
    /// </summary>
    static class FaceDuplicate
    {
        static readonly System.Text.RegularExpressions.Regex NameShape =
            new System.Text.RegularExpressions.Regex("^[A-Za-z]+_[0-9]+$", System.Text.RegularExpressions.RegexOptions.CultureInvariant);
        // The head's letters (`abanikandaIsrael_22741` -> `abanikandaIsrael`) and a folder resource
        // leaf as letters, an optional _<digits> (the head's own, or an accessory's other number) and
        // an optional _… suffix. Mirrored by headshots/facescan/base_heads.py `head_leaf_parts`.
        static readonly System.Text.RegularExpressions.Regex HeadLetters =
            new System.Text.RegularExpressions.Regex("^([A-Za-z]+)", System.Text.RegularExpressions.RegexOptions.CultureInvariant);
        static readonly System.Text.RegularExpressions.Regex HeadLeaf =
            new System.Text.RegularExpressions.Regex("^([A-Za-z]+)(_[0-9]+)?(_[A-Za-z_][A-Za-z0-9_]*)?$", System.Text.RegularExpressions.RegexOptions.CultureInvariant);

        const string PlayerHeadBrtPath = "content/common/logic/bundlereftables/playerhead_brt";

        static readonly HashSet<string> UnwantedTypes = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "BundleRefTableBlueprint",
            "BundleRefTableBlueprintBundle",
            "StrandHairBindAsset",
            "StrandHairAsset",
            "AppearanceShaderPreset",
            "AppearanceShaderExpressionPreset",
            "ShaderExpressionPreset",
            "StrandHairColliderSetAsset",
            "GpuDeformBaseMeshAsset",
        };

        static readonly HashSet<string> BrtTypes = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "ObjectBlueprint",
            "TextureAsset",
        };

        static readonly HashSet<string> RewriteTypes = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "ObjectBlueprint",
            "MeshVariationDatabase",
        };

        static Dictionary<string, object> extensionMap;
        static MethodInfo extensionDuplicateMethod;

        static bool IsUnwanted(EbxAssetEntry entry)
        {
            if (entry == null) return true;
            if (!string.IsNullOrEmpty(entry.Type) && UnwantedTypes.Contains(entry.Type)) return true;
            var display = string.IsNullOrEmpty(entry.DisplayName) ? Leaf(entry.Name) : entry.DisplayName;
            if (display != null)
            {
                if (display.IndexOf("rootcolor", StringComparison.OrdinalIgnoreCase) >= 0) return true;
                if (display.IndexOf("tipcolor", StringComparison.OrdinalIgnoreCase) >= 0) return true;
            }
            return false;
        }

        internal static JObj Run(string projectPath, string source, string newName)
        {
            if (string.IsNullOrEmpty(newName) || !NameShape.IsMatch(newName))
                throw new HarnessException("new name must be letters, an underscore and digits (the LastFirst_<n> shape, e.g. ManningArch_12001), not '" + newName + "'");
            var newBase = newName.ToLowerInvariant();

            Boot.Start();
            Boot.RequireInitfs();
            var project = Projects.Open(projectPath);

            string baseName;
            var folder = ResolveFolder(source, out baseName);
            var dest = DestinationFolder(folder, baseName, newBase);
            if (string.Equals(dest, folder, StringComparison.OrdinalIgnoreCase))
                throw new HarnessException("the new name resolves to the source folder itself: " + folder);

            List<EbxAssetEntry> srcEbx, dstEbx;
            List<ResAssetEntry> dstRes;
            Scan(folder, dest, out srcEbx, out dstEbx, out dstRes);
            if (dstEbx.Count + dstRes.Count > 0)
                throw new HarnessException("destination already exists: " + dest + " (" + (dstEbx.Count + dstRes.Count) + " entries)");
            if (srcEbx.Count == 0) throw new HarnessException("source face has no ebx assets: " + folder);

            EnsureMeshVariationDbLoaded();

            var brtEntry = Boot.Am.GetResEntry(PlayerHeadBrtPath);
            object headBrt = null;
            MethodInfo dupeAssetMethod = null;
            if (brtEntry != null)
            {
                headBrt = LoadBundleRefTable(brtEntry);
                dupeAssetMethod = Plugins.Method(headBrt.GetType(), "DupeAsset", 2);
            }

            var map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            var duplicated = new List<EbxAssetEntry>();
            var oldToNew = new Dictionary<Guid, Guid>();
            var fileMap = new Dictionary<Guid, DuplicateTarget>();
            int skippedUnwanted = 0;
            int brtAddedCount = 0;
            bool brtHeadAdded = false;
            var headBlueprintTarget = dest + "/" + newBase;
            foreach (var entry in srcEbx)
            {
                if (IsUnwanted(entry))
                {
                    skippedUnwanted++;
                    continue;
                }
                string prefix;
                var target = dest + "/" + newBase + Suffix(entry.Name, folder, baseName, newBase, out prefix);
                var oldAsset = Boot.Am.GetEbx(entry, false);
                var oldFileGuid = oldAsset.FileGuid;
                var oldRootGuid = oldAsset.RootInstanceGuid;
                var oldExported = SnapshotExportedGuids(oldAsset);
                var added = DuplicateEbx(entry, target);
                var newAsset = Boot.Am.GetEbx(added, false);
                var exportedSubobjects = BuildExportedSubobjectMap(oldAsset, oldExported, newAsset, oldRootGuid);
                map[entry.Name] = added.Name ?? target;
                duplicated.Add(added);
                oldToNew[entry.Guid] = added.Guid;
                fileMap[oldFileGuid] = new DuplicateTarget
                {
                    Entry = added,
                    OldFileGuid = oldFileGuid,
                    OldRootGuid = oldRootGuid,
                    ExportedSubobjects = exportedSubobjects,
                };
                if (headBrt != null && dupeAssetMethod != null && !string.IsNullOrEmpty(added.Type) && BrtTypes.Contains(added.Type))
                {
                    var addedToBrt = Plugins.Invoke(dupeAssetMethod, headBrt, added.Name.ToLowerInvariant(), entry.Name.ToLowerInvariant());
                    if (addedToBrt is bool && (bool)addedToBrt)
                    {
                        brtAddedCount++;
                        if (added.Type == "ObjectBlueprint" && string.Equals(added.Name, headBlueprintTarget, StringComparison.OrdinalIgnoreCase))
                            brtHeadAdded = true;
                    }
                    else
                        Console.Error.WriteLine("harness: duplicate-face DupeAsset returned false for " + added.Name + " in " + PlayerHeadBrtPath);
                }
            }

            if (duplicated.Count == 0)
                throw new HarnessException("source face has no duplicable ebx assets after filtering unwanted types: " + folder);

            if (brtEntry != null && headBrt != null && brtAddedCount > 0)
            {
                Boot.Am.ModifyRes(brtEntry.ResRid, (Resource)headBrt);
            }
            var brtUpdated = brtEntry != null && brtEntry.IsModified && brtAddedCount > 0;

            // Field-scoped external PointerRef rewrites matching DuplicatePlayerFaceMenuExtension
            // (ObjectBlueprint.Object.Internal.Mesh and MeshVariationDatabase Entries/Materials/
            // TextureParameters.Value), with zero substring string rewrites.
            var rewriter = new FacePointerRewriter(fileMap);
            var modifyEbxAssets = new List<string>();
            var rawRiffAssets = new List<string>();
            var rewrittenAssets = new List<object>();
            foreach (var added in duplicated)
            {
                if (string.IsNullOrEmpty(added.Type) || !RewriteTypes.Contains(added.Type)) continue;
                var asset = Boot.Am.GetEbx(added, false);
                var ptrBefore = rewriter.PointersRewritten;
                var strBefore = rewriter.StringsRewritten;
                var assetPointerRewrites = new List<PointerRewrite>();
                rewriter.Rewrite(added, asset, assetPointerRewrites);
                int ptrDelta = rewriter.PointersRewritten - ptrBefore;
                int strDelta = rewriter.StringsRewritten - strBefore;
                if (ptrDelta == 0 && strDelta == 0) continue;
                asset.Update();

                string writerMode, blockErr;
                byte[] serialized = EbxWriterUnblock.SerializeForProject(asset, out writerMode, out blockErr);
                if (serialized != null && writerMode != "create_writer_fallback")
                {
                    Boot.Am.ModifyEbx(added.Name, asset);
                    modifyEbxAssets.Add(added.Name);
                }
                else if (serialized != null)
                {
                    string storeNote;
                    if (!RawRiffEbx.StoreRawModifiedEbx(added, serialized, asset, out storeNote))
                        throw new HarnessException(added.Name + ": failed to store create_writer_fallback bytes: " + storeNote);
                    modifyEbxAssets.Add(added.Name);
                }
                else
                {
                    if (strDelta > 0)
                        throw new HarnessException(blockErr + " | raw RIFF EFIX fallback patches external GUID pairs only and cannot store " + strDelta + " string rewrite(s) for " + added.Name);
                    if (ptrDelta <= 0 || assetPointerRewrites.Count == 0)
                        throw new HarnessException(blockErr + " | raw RIFF EFIX fallback has no external pointer rewrites to apply for " + added.Name);
                    byte[] raw = RawRiffEbx.ReadRawEbxBytes(added);
                    if (!RawRiffEbx.IsRiffEbx(raw))
                        throw new HarnessException(blockErr);
                    byte[] patched = raw;
                    int riffTotal = 0;
                    int patchedPairs = 0;
                    var appliedPairs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    foreach (var pp in assetPointerRewrites)
                    {
                        var pairKey = pp.FromFile.ToString() + ":" + pp.FromClass.ToString() + "->" + pp.ToFile.ToString() + ":" + pp.ToClass.ToString();
                        if (!appliedPairs.Add(pairKey)) continue;
                        int riffReplaced;
                        byte[] next = RawRiffEbx.PatchExternalPointer(patched, pp.FromFile, pp.FromClass, pp.ToFile, pp.ToClass, out riffReplaced);
                        if (next == null || riffReplaced <= 0)
                            throw new HarnessException(blockErr + " | raw RIFF EFIX patch found 0 matching (FileGuid, ClassGuid) imports for pair " + pairKey + " in " + added.Name);
                        patched = next;
                        riffTotal += riffReplaced;
                        patchedPairs++;
                    }
                    if (patchedPairs != appliedPairs.Count || riffTotal == 0)
                        throw new HarnessException(blockErr + " | raw RIFF EFIX patch matched only " + patchedPairs + "/" + appliedPairs.Count + " distinct external pointer pairs for " + added.Name);
                    EbxAsset readback = RawRiffEbx.ReadBackRiff(patched);
                    if (readback == null || !readback.IsValid || readback.Objects.Count() != asset.Objects.Count())
                        throw new HarnessException(blockErr + " | raw RIFF EFIX patch failed read-back verification for " + added.Name);
                    string storeNote;
                    if (!RawRiffEbx.StoreRawModifiedEbx(added, patched, readback, out storeNote))
                        throw new HarnessException(blockErr + " | raw RIFF EFIX patch could not store raw bytes: " + storeNote);
                    writerMode = "raw_riff_patch";
                    rawRiffAssets.Add(added.Name);
                }
                rewrittenAssets.Add(new JObj()
                    .Set("asset", added.Name)
                    .Set("pointers_rewritten", ptrDelta)
                    .Set("strings_rewritten", strDelta)
                    .Set("writer_mode", writerMode));
            }

            var oldMesh = Boot.Am.GetEbxEntry(folder + "/" + baseName + "_mesh");
            var newMesh = Boot.Am.GetEbxEntry(dest + "/" + newBase + "_mesh");
            if (oldMesh == null || newMesh == null)
                throw new HarnessException("no mesh asset after duplication (" + dest + "/" + newBase + "_mesh); a player head's mesh must be <name>_mesh");

            // Behaviourally identical to DuplicatePlayerFaceMenuExtension (N1, audit-c1 M-2881): the
            // plugin reaches UpdateSBDTextures once per MeshVariationDatabase in the folder, and every
            // shipped head has at least one, so it always runs there too; calling it once here instead
            // of once per MVDB changes nothing, because a repeat call rewrites the same bindings.
            var skinnedMeshes = duplicated
                .Where(e => !string.IsNullOrEmpty(e.Type) && string.Equals(e.Type, "SkinnedMeshAsset", StringComparison.OrdinalIgnoreCase))
                .ToList();
            string sbdNote = null;
            bool sbd = false;
            try { sbd = UpdateSbd(skinnedMeshes, oldToNew, out sbdNote); }
            catch (Exception ex) { sbdNote = "UpdateSBDTextures not run: " + ex.GetBaseException().Message; }

            Projects.Save(project, projectPath);

            var resources = new List<object>();
            foreach (var e in EbxChildren(dest)) resources.Add(new JObj().Set("type", e.Type).Set("name", e.Name));
            foreach (var e in ResChildren(dest)) resources.Add(new JObj().Set("type", e.Type).Set("name", e.Name));

            var r = new JObj().Set("ok", true)
                .Set("source", folder).Set("new_asset", newBase).Set("folder", dest)
                .Set("resources", resources).Set("resource_count", resources.Count)
                .Set("brt_updated", brtUpdated).Set("brt_head_added", brtHeadAdded).Set("brt_added_count", brtAddedCount)
                .Set("sbd_updated", sbd)
                .Set("references_rewritten", rewriter.Count)
                .Set("pointers_rewritten", rewriter.PointersRewritten)
                .Set("strings_rewritten", rewriter.StringsRewritten)
                .Set("pointers_rewritten_non_root", rewriter.NonRootPointersRewritten)
                .Set("pointers_skipped_non_root", rewriter.PointersSkippedNonRoot)
                .Set("modify_ebx_count", modifyEbxAssets.Count)
                .Set("raw_riff_count", rawRiffAssets.Count)
                .Set("rewritten_assets", rewrittenAssets)
                .Set("resources_copied", 0)
                .Set("skipped_unwanted_count", skippedUnwanted)
                .Set("project", projectPath).Set("modified_assets", Boot.Am.GetModifiedCount());
            if (sbdNote != null) r.Set("sbd_note", sbdNote);
            return r;
        }

        static void EnsureMeshVariationDbLoaded()
        {
            if (!Frosty.Core.Viewport.MeshVariationDb.IsLoaded)
            {
                var task = (Frosty.Core.Windows.FrostyTaskWindow)FormatterServices.GetUninitializedObject(typeof(Frosty.Core.Windows.FrostyTaskWindow));
                Frosty.Core.Viewport.MeshVariationDb.LoadVariations(task);
            }
        }

        static object LoadBundleRefTable(ResAssetEntry brtEntry)
        {
            var gm = typeof(AssetManager).GetMethods(BindingFlags.Public | BindingFlags.Instance)
                .FirstOrDefault(m => m.Name == "GetResAs" && m.IsGenericMethodDefinition && m.GetParameters().Length == 2);
            if (gm == null)
                throw new HarnessException("AssetManager.GetResAs<T>(ResAssetEntry, ModifiedResource) not found (the MMC editor version changed)");

            bool useV2 = ProfilesLibrary.IsLoaded(new[] { (ProfileVersion)20260605, (ProfileVersion)20260612 });
            var typeNames = useV2
                ? new[] { "BundleRefTableResourceV2", "BundleRefTableResource" }
                : new[] { "BundleRefTableResource", "BundleRefTableResourceV2" };

            Exception lastErr = null;
            foreach (var typeName in typeNames)
            {
                try
                {
                    var brtType = Plugins.FindType("BundleRefTablePlugin", typeName);
                    var res = gm.MakeGenericMethod(brtType).Invoke(Boot.Am, new object[] { brtEntry, null });
                    if (res != null) return res;
                }
                catch (Exception ex)
                {
                    lastErr = ex is TargetInvocationException && ex.InnerException != null ? ex.InnerException : ex;
                }
            }
            throw new HarnessException("failed to load " + brtEntry.Name + " as BundleRefTableResourceV2/BundleRefTableResource"
                + (lastErr != null ? ": " + lastErr.GetType().Name + ": " + lastErr.Message : ""));
        }

        static Dictionary<string, object> GetDuplicateExtensions()
        {
            if (extensionMap != null) return extensionMap;
            var asm = Plugins.Load("DuplicationPlugin");
            var baseType = Plugins.FindType("DuplicationPlugin", "DuplicateAssetExtension");
            var assetTypeProp = baseType.GetProperty("AssetType", BindingFlags.Public | BindingFlags.Instance);
            if (assetTypeProp == null)
                throw new HarnessException("DuplicateAssetExtension has no AssetType property (the MMC editor version changed)");
            extensionDuplicateMethod = Plugins.Method(baseType, "DuplicateAsset", 4);

            Type[] all;
            try { all = asm.GetTypes(); }
            catch (ReflectionTypeLoadException ex) { all = ex.Types.Where(x => x != null).ToArray(); }

            var map = new Dictionary<string, object>();
            foreach (var t in all)
            {
                if (t == null || t.IsAbstract || !t.IsSubclassOf(baseType)) continue;
                var ext = Activator.CreateInstance(t);
                var assetType = (string)assetTypeProp.GetValue(ext, null);
                if (!string.IsNullOrEmpty(assetType)) map[assetType] = ext;
            }
            map["null"] = Activator.CreateInstance(baseType);
            extensionMap = map;
            return extensionMap;
        }

        static List<KeyValuePair<int, Guid>> SnapshotExportedGuids(EbxAsset asset)
        {
            var result = new List<KeyValuePair<int, Guid>>();
            if (asset == null) return result;
            int idx = 0;
            foreach (var obj in asset.Objects)
            {
                if (obj != null)
                {
                    var get = obj.GetType().GetMethod("GetInstanceGuid", Type.EmptyTypes);
                    if (get != null)
                    {
                        var g = (FrostySdk.Ebx.AssetClassGuid)get.Invoke(obj, null);
                        if (g.IsExported) result.Add(new KeyValuePair<int, Guid>(idx, g.ExportedGuid));
                    }
                }
                idx++;
            }
            return result;
        }

        static Dictionary<Guid, Guid> BuildExportedSubobjectMap(EbxAsset oldAsset, List<KeyValuePair<int, Guid>> oldExported,
            EbxAsset newAsset, Guid oldRootGuid)
        {
            var map = new Dictionary<Guid, Guid>();
            if (oldAsset == null || newAsset == null || oldExported == null || oldExported.Count == 0) return map;
            var oldObjs = oldAsset.Objects.ToList();
            var newObjs = newAsset.Objects.ToList();
            if (oldObjs.Count != newObjs.Count) return map;
            foreach (var kv in oldExported)
            {
                if (kv.Value == oldRootGuid) continue;
                int idx = kv.Key;
                if (idx < 0 || idx >= newObjs.Count) continue;
                var oldObj = oldObjs[idx];
                var newObj = newObjs[idx];
                if (oldObj == null || newObj == null || oldObj.GetType() != newObj.GetType()) continue;
                var get = newObj.GetType().GetMethod("GetInstanceGuid", Type.EmptyTypes);
                if (get == null) continue;
                var ng = (FrostySdk.Ebx.AssetClassGuid)get.Invoke(newObj, null);
                if (ng.IsExported && ng.ExportedGuid != newAsset.RootInstanceGuid)
                    map[kv.Value] = ng.ExportedGuid;
            }
            return map;
        }

        // ---- duplication

        /// <summary>
        /// Direct per-type DuplicateAssetExtension dispatch, matching DuplicatePlayerFaceMenuExtension
        /// (IL verified 2026-11-28): finds the extension whose AssetType is a superclass of
        /// entry.Type via TypeLibrary.IsSubClassOf (falling back to the base "null" extension) and
        /// calls extension.DuplicateAsset(entry, target, false, null). Unlike DuplicationTool.DuplicateAsset,
        /// this does NOT blindly call AddToBRT on every asset or bundle.
        /// </summary>
        static EbxAssetEntry DuplicateEbx(EbxAssetEntry entry, string target)
        {
            Console.Error.WriteLine("harness: duplicate-face " + entry.Name + " -> " + target);
            var extensions = GetDuplicateExtensions();
            string key = "null";
            foreach (var extKey in extensions.Keys)
            {
                if (extKey == "null") continue;
                if (TypeLibrary.IsSubClassOf(entry.Type, extKey))
                {
                    key = extKey;
                    break;
                }
            }
            var ext = extensions[key];
            var result = Plugins.Invoke(extensionDuplicateMethod, ext, entry, target, false, null) as EbxAssetEntry;
            var added = result ?? Boot.Am.GetEbxEntry(target);
            if (added == null)
                throw new HarnessException("duplicating " + entry.Name + " failed (" + ext.GetType().Name + ".DuplicateAsset returned null)");
            return added;
        }

        /// <summary>
        /// DuplicatePlayerFaceMenuExtension.UpdateSBDTextures, the plugin's own post-duplicate fix-up
        /// (read from its IL): for each duplicated SkinnedMeshAsset it walks the linked ShaderBlockDepot
        /// and repoints every parameter's partitionGuid/instanceGuid from the old asset to the new one,
        /// through the old-to-new asset Guid map.
        /// </summary>
        static bool UpdateSbd(List<EbxAssetEntry> duplicatedMeshes, Dictionary<Guid, Guid> oldToNew, out string note)
        {
            note = null;
            Type ext;
            try { ext = Plugins.FindType("DuplicationPlugin", "DuplicatePlayerFaceMenuExtension"); }
            catch (HarnessException ex) { note = ex.Message; return false; }
            var m = ext.GetMethods(BindingFlags.Public | BindingFlags.Instance)
                .FirstOrDefault(x => x.Name == "UpdateSBDTextures" && x.GetParameters().Length == 2);
            if (m == null) { note = "UpdateSBDTextures not found on DuplicatePlayerFaceMenuExtension"; return false; }
            var ps = m.GetParameters();
            if (!ps[0].ParameterType.IsGenericType || !ps[1].ParameterType.IsGenericType)
            {
                note = "UpdateSBDTextures signature changed: " + ps[0].ParameterType.Name + ", " + ps[1].ParameterType.Name;
                return false;
            }
            var meshType = ps[0].ParameterType.GetGenericArguments()[0];
            var meshes = (IList)Activator.CreateInstance(ps[0].ParameterType);
            foreach (var e in duplicatedMeshes)
                if (meshType.IsInstanceOfType(e) && !string.IsNullOrEmpty(e.Type) && string.Equals(e.Type, "SkinnedMeshAsset", StringComparison.OrdinalIgnoreCase))
                    meshes.Add(e);
            if (meshes.Count == 0)
            {
                note = "no duplicated SkinnedMeshAsset entries for UpdateSBDTextures; the duplicated resources were kept as they are";
                return false;
            }
            var pairs = (IDictionary)Activator.CreateInstance(ps[1].ParameterType);
            foreach (var kv in oldToNew) pairs.Add(kv.Key, kv.Value);
            Plugins.Invoke(m, Plugins.Make(ext), meshes, pairs);
            return true;
        }

        // ---- names and folders

        static string Norm(string assetName) { return assetName.Replace('\\', '/').Trim().TrimStart('/'); }

        static string Leaf(string path) { return path.Substring(path.LastIndexOf('/') + 1); }

        static string Parent(string path) { return path.Substring(0, path.Length - Leaf(path).Length - 1); }

        static bool IsUnder(string name, string folder)
        {
            if (name == null) return false;
            return name.StartsWith(folder + "/", StringComparison.OrdinalIgnoreCase);
        }

        static List<EbxAssetEntry> EbxChildren(string folder)
        {
            var list = new List<EbxAssetEntry>();
            foreach (var e in Boot.Am.EnumerateEbx("", false, false, true, ""))
                if (IsUnder(e.Name, folder)) list.Add(e);
            return list;
        }

        static List<ResAssetEntry> ResChildren(string folder)
        {
            var list = new List<ResAssetEntry>();
            foreach (var e in Boot.Am.EnumerateRes(0, false, ""))
                if (IsUnder(e.Name, folder)) list.Add(e);
            return list;
        }

        /// <summary>One ebx pass and one res pass collect the source subtree and check the destination.</summary>
        static void Scan(string folder, string dest, out List<EbxAssetEntry> srcEbx, out List<EbxAssetEntry> dstEbx,
            out List<ResAssetEntry> dstRes)
        {
            srcEbx = new List<EbxAssetEntry>(); dstEbx = new List<EbxAssetEntry>();
            dstRes = new List<ResAssetEntry>();
            foreach (var e in Boot.Am.EnumerateEbx("", false, false, true, ""))
            {
                if (IsUnder(e.Name, folder)) srcEbx.Add(e);
                else if (IsUnder(e.Name, dest)) dstEbx.Add(e);
            }
            foreach (var e in Boot.Am.EnumerateRes(0, false, ""))
            {
                // Only the destination side is needed (a non-empty dstRes refuses the duplicate); the
                // source folder's res entries are read back through ResChildren after duplication.
                if (!IsUnder(e.Name, folder) && IsUnder(e.Name, dest)) dstRes.Add(e);
            }
        }

        /// <summary>
        /// The source may be the head folder (.../players/f/folesnick_11214), one of its assets, or
        /// the bare head name (folesnick_11214); the folder is the directory whose leaf name is the
        /// head name and which holds &lt;name&gt;_mesh. Only player-head folders are accepted: the
        /// plugin's own IsValidForPath refuses anything outside content/characters/player/players
        /// whose leaf is not LastFirst_&lt;digits&gt; (read from its IL, 2026-11-13).
        /// </summary>
        static string ResolveFolder(string source, out string baseName)
        {
            var s = Norm(source).TrimEnd('/');
            baseName = null;
            if (s.Length == 0) throw new HarnessException("source face is empty");
            if (s.IndexOf('/') >= 0)
            {
                var entry = Boot.Am.GetEbxEntry(s);
                if (entry != null && entry.Name.IndexOf('/') >= 0)
                {
                    var folder = Parent(entry.Name);
                    baseName = Leaf(folder);
                    return PlayerHeadFolder(folder);
                }
                var leaf = Leaf(s);
                if (Boot.Am.GetEbxEntry(s + "/" + leaf + "_mesh") != null) { baseName = leaf; return PlayerHeadFolder(s); }
            }
            var token = Leaf(s);
            foreach (var e in Boot.Am.EnumerateEbx("", false, false, true, ""))
            {
                if (e.Name == null || e.Name.IndexOf('/') < 0) continue;
                var folder = Parent(e.Name);
                var head = Leaf(folder);
                if (!string.Equals(head, token, StringComparison.OrdinalIgnoreCase)) continue;
                if (!string.Equals(Leaf(e.Name), head + "_mesh", StringComparison.OrdinalIgnoreCase)) continue;
                baseName = head;
                return PlayerHeadFolder(folder);
            }
            throw new HarnessException("source face not found: " + source
                + " (pass the head folder, e.g. content/characters/player/players/f/folesnick_11214, or its <name>_mesh asset)");
        }

        static string DestinationFolder(string folder, string baseName, string newBase)
        {
            var headParent = Parent(folder);   // .../players/<letter>
            if (string.Equals(Leaf(headParent), baseName.Substring(0, 1), StringComparison.OrdinalIgnoreCase))
                headParent = Parent(headParent);   // .../players
            return headParent + "/" + newBase.Substring(0, 1) + "/" + newBase;
        }

        /// <summary>The game's player-head layout, the shape the plugin's IsValidForPath accepts.</summary>
        static string PlayerHeadFolder(string folder)
        {
            if (!folder.StartsWith("content/characters/player/players/", StringComparison.OrdinalIgnoreCase))
                throw new HarnessException("source is not a player head: " + folder
                    + " (a cyberface lives under content/characters/player/players/<letter>/<LastFirst_<n>>)");
            if (!NameShape.IsMatch(Leaf(folder)))
                throw new HarnessException("source folder is not a LastFirst_<digits> player head: " + Leaf(folder));
            return folder;
        }

        /// <summary>
        /// A folder resource's leaf after the head's letters and number, or a refusal.
        /// A head folder's resources are named for the head — abanikandaIsrael_22741_color — but
        /// some heads also hold an accessory whose own name carries a DIFFERENT number:
        /// abanikandaIsrael_22742_earrings_normal sits in abanikandaIsrael_22741/ and the live build
        /// refused the whole head for it (tier-t-live-3, M-1838). The rule is therefore the head's
        /// LETTERS plus an optional _&lt;digits&gt; and an optional _… suffix, never the exact head
        /// name; a resource named for other letters is still foreign and refused. `prefix` is the
        /// name the leaf really starts with, so the caller can rewrite that string too.
        /// </summary>
        static string Suffix(string name, string folder, string baseName, string newBase, out string prefix)
        {
            var rel = name.Substring(folder.Length + 1);
            int slash = rel.IndexOf('/');
            var firstSeg = slash >= 0 ? rel.Substring(0, slash) : rel;
            var restSubpath = slash >= 0 ? rel.Substring(slash + 1) : null;
            var head = HeadLetters.Match(baseName);
            var parts = HeadLeaf.Match(firstSeg);
            if (!head.Success
                || !parts.Success
                || !string.Equals(parts.Groups[1].Value, head.Groups[1].Value, StringComparison.OrdinalIgnoreCase))
                throw new HarnessException("asset " + name + " does not start with the head's name " + baseName
                    + " or its letters with an adjacent number; this head layout is not supported");
            prefix = parts.Groups[1].Value + parts.Groups[2].Value;
            var firstSuffix = parts.Groups[3].Value;
            if (string.IsNullOrEmpty(restSubpath))
                return firstSuffix;
            var normalizedRest = restSubpath;
            var tokens = new List<string>();
            if (!string.IsNullOrEmpty(prefix)) tokens.Add(prefix);
            if (!string.IsNullOrEmpty(baseName) && !string.Equals(prefix, baseName, StringComparison.OrdinalIgnoreCase))
                tokens.Add(baseName);
            tokens.Sort((a, b) => b.Length.CompareTo(a.Length));
            foreach (var token in tokens)
                normalizedRest = ReplaceIgnoreCase(normalizedRest, token, newBase);
            normalizedRest = normalizedRest.ToLowerInvariant();
            return firstSuffix + "/" + normalizedRest;
        }

        static string ReplaceIgnoreCase(string text, string oldValue, string newValue)
        {
            if (string.IsNullOrEmpty(text) || string.IsNullOrEmpty(oldValue)) return text;
            int at = text.IndexOf(oldValue, StringComparison.OrdinalIgnoreCase);
            if (at < 0) return text;
            var sb = new StringBuilder(text.Length + 16);
            int from = 0;
            while (at >= 0)
            {
                sb.Append(text, from, at - from).Append(newValue);
                from = at + oldValue.Length;
                at = text.IndexOf(oldValue, from, StringComparison.OrdinalIgnoreCase);
            }
            sb.Append(text, from, text.Length - from);
            return sb.ToString();
        }
    }

    sealed class DuplicateTarget
    {
        public EbxAssetEntry Entry;
        public Guid OldFileGuid;
        public Guid OldRootGuid;
        public Dictionary<Guid, Guid> ExportedSubobjects;
    }

    struct PointerRewrite
    {
        public Guid FromFile;
        public Guid FromClass;
        public Guid ToFile;
        public Guid ToClass;
    }

    /// <summary>
    /// Field-scoped external PointerRef rewriter matching DuplicatePlayerFaceMenuExtension IL:
    /// - ObjectBlueprint: RootObject.Object.Internal.Mesh
    /// - MeshVariationDatabase: RootObject.Entries[i].Mesh, Materials[j].Material (preserving
    ///   unmapped ClassGuid or mapping OldRootGuid/ExportedSubobjects), and
    ///   Materials[j].MaterialVariation.Internal.Shader.TextureParameters[k].Value
    /// Performs zero substring string rewrites.
    /// </summary>
    class FacePointerRewriter
    {
        readonly Dictionary<Guid, DuplicateTarget> fileMap;
        int pointersRewritten;
        int nonRootPointersRewritten;
        List<PointerRewrite> currentPointerRewrites;

        internal FacePointerRewriter(Dictionary<Guid, DuplicateTarget> fileMap)
        {
            this.fileMap = fileMap;
        }

        internal int Count { get { return pointersRewritten; } }
        internal int PointersRewritten { get { return pointersRewritten; } }
        internal int StringsRewritten { get { return 0; } }
        internal int NonRootPointersRewritten { get { return nonRootPointersRewritten; } }
        internal int PointersSkippedNonRoot { get { return 0; } }

        internal int Rewrite(EbxAssetEntry entry, EbxAsset asset, List<PointerRewrite> pointerRewrites)
        {
            if (entry == null || asset == null || asset.RootObject == null) return 0;
            currentPointerRewrites = pointerRewrites;
            try
            {
                if (string.Equals(entry.Type, "ObjectBlueprint", StringComparison.OrdinalIgnoreCase))
                    RewriteObjectBlueprint(asset.RootObject);
                else if (string.Equals(entry.Type, "MeshVariationDatabase", StringComparison.OrdinalIgnoreCase))
                    RewriteMeshVariationDatabase(asset.RootObject);
            }
            finally
            {
                currentPointerRewrites = null;
            }
            return Count;
        }

        void RewriteObjectBlueprint(object root)
        {
            PropertyInfo objProp;
            object objVal;
            if (!TryGetProp(root, "Object", out objProp, out objVal) || !(objVal is FrostySdk.Ebx.PointerRef))
                return;
            var objPr = (FrostySdk.Ebx.PointerRef)objVal;
            if (objPr.Type != PointerRefType.Internal || objPr.Internal == null)
                return;
            RewritePointerProperty(objPr.Internal, "Mesh", false);
        }

        void RewriteMeshVariationDatabase(object root)
        {
            PropertyInfo entriesProp;
            object entriesObj;
            if (!TryGetProp(root, "Entries", out entriesProp, out entriesObj) || entriesObj == null)
                throw new HarnessException("MeshVariationDatabase has no Entries, so Entries[0].Mesh cannot be rewritten");
            // The plugin (IL_075a-112d) reads and rewrites Entries[0] only; it never walks the list.
            var entriesList = entriesObj as IList;
            if (entriesList == null || entriesList.Count == 0)
                throw new HarnessException("MeshVariationDatabase has no Entries[0], so its Mesh cannot be rewritten");
            object mvEntry = entriesList[0];
            if (mvEntry == null)
                throw new HarnessException("MeshVariationDatabase Entries[0] is null, so its Mesh cannot be rewritten");
            if (RewriteMvEntry(mvEntry) && mvEntry.GetType().IsValueType)
                entriesList[0] = mvEntry;
        }

        bool RewriteMvEntry(object mvEntry)
        {
            bool changed = false;
            // The plugin indexes its old-to-new map with Entries[0].Mesh.External.FileGuid, so an
            // unmapped (or non-external) mesh throws there; match that literally instead of skipping.
            if (!RewritePointerProperty(mvEntry, "Mesh", false))
                throw new HarnessException(
                    "MeshVariationDatabase Entries[0].Mesh is not an external pointer to a duplicated asset (unmapped mesh); "
                    + "DuplicatePlayerFaceMenuExtension throws here rather than skipping the entry");
            changed = true;

            PropertyInfo matsProp;
            object matsObj;
            if (!TryGetProp(mvEntry, "Materials", out matsProp, out matsObj) || matsObj == null)
                return changed;

            var matsList = matsObj as IList;
            if (matsList != null)
            {
                for (int i = 0; i < matsList.Count; i++)
                {
                    object mat = matsList[i];
                    if (mat == null) continue;
                    if (RewriteMvMaterial(mat))
                    {
                        changed = true;
                        if (mat.GetType().IsValueType) matsList[i] = mat;
                    }
                }
            }
            else if (matsObj is IEnumerable)
            {
                foreach (var mat in (IEnumerable)matsObj)
                {
                    if (mat != null && RewriteMvMaterial(mat))
                        changed = true;
                }
            }
            return changed;
        }

        bool RewriteMvMaterial(object mat)
        {
            bool changed = false;
            if (RewritePointerProperty(mat, "Material", true))
                changed = true;

            PropertyInfo varProp;
            object varObj;
            if (!TryGetProp(mat, "MaterialVariation", out varProp, out varObj) || !(varObj is FrostySdk.Ebx.PointerRef))
                return changed;

            var varPr = (FrostySdk.Ebx.PointerRef)varObj;
            if (varPr.Type != PointerRefType.Internal || varPr.Internal == null)
                return changed;

            PropertyInfo shaderProp;
            object shaderObj;
            if (!TryGetProp(varPr.Internal, "Shader", out shaderProp, out shaderObj) || shaderObj == null)
                return changed;

            PropertyInfo tpProp;
            object tpObj;
            if (!TryGetProp(shaderObj, "TextureParameters", out tpProp, out tpObj) || tpObj == null)
                return changed;

            bool shaderChanged = false;
            var tpList = tpObj as IList;
            if (tpList != null)
            {
                for (int i = 0; i < tpList.Count; i++)
                {
                    object texParam = tpList[i];
                    if (texParam == null) continue;
                    if (RewritePointerProperty(texParam, "Value", false))
                    {
                        shaderChanged = true;
                        if (texParam.GetType().IsValueType) tpList[i] = texParam;
                    }
                }
            }
            else if (tpObj is IEnumerable)
            {
                foreach (var texParam in (IEnumerable)tpObj)
                {
                    if (texParam != null && RewritePointerProperty(texParam, "Value", false))
                        shaderChanged = true;
                }
            }
            if (shaderChanged && shaderObj.GetType().IsValueType && shaderProp.CanWrite)
                shaderProp.SetValue(varPr.Internal, shaderObj, null);
            return changed || shaderChanged;
        }

        bool RewritePointerProperty(object owner, string propName, bool preserveUnmappedClassGuid)
        {
            PropertyInfo prop;
            object val;
            if (!TryGetProp(owner, propName, out prop, out val) || !prop.CanWrite || !(val is FrostySdk.Ebx.PointerRef))
                return false;
            var pr = (FrostySdk.Ebx.PointerRef)val;
            FrostySdk.Ebx.PointerRef rewritten;
            if (!TryRewriteExternalPointer(pr, preserveUnmappedClassGuid, out rewritten))
                return false;
            prop.SetValue(owner, rewritten, null);
            return true;
        }

        bool TryRewriteExternalPointer(FrostySdk.Ebx.PointerRef pr, bool preserveUnmappedClassGuid, out FrostySdk.Ebx.PointerRef replacement)
        {
            replacement = default(FrostySdk.Ebx.PointerRef);
            if (pr.Type != PointerRefType.External) return false;
            DuplicateTarget target;
            if (!fileMap.TryGetValue(pr.External.FileGuid, out target)) return false;
            var asset = Boot.Am.GetEbx(target.Entry, false);
            Guid oldClass = pr.External.ClassGuid;
            Guid newClassGuid;
            if (oldClass == target.OldRootGuid)
            {
                newClassGuid = asset.RootInstanceGuid;
            }
            else if (target.ExportedSubobjects != null && target.ExportedSubobjects.TryGetValue(oldClass, out newClassGuid))
            {
                nonRootPointersRewritten++;
            }
            else if (preserveUnmappedClassGuid)
            {
                newClassGuid = oldClass;
                nonRootPointersRewritten++;
            }
            else
            {
                newClassGuid = asset.RootInstanceGuid;
            }
            pointersRewritten++;
            if (currentPointerRewrites != null)
            {
                currentPointerRewrites.Add(new PointerRewrite
                {
                    FromFile = pr.External.FileGuid,
                    FromClass = oldClass,
                    ToFile = asset.FileGuid,
                    ToClass = newClassGuid,
                });
            }
            replacement = new FrostySdk.Ebx.PointerRef(new EbxImportReference { FileGuid = asset.FileGuid, ClassGuid = newClassGuid });
            return true;
        }

        static bool TryGetProp(object obj, string name, out PropertyInfo prop, out object value)
        {
            prop = null;
            value = null;
            if (obj == null) return false;
            var t = obj.GetType();
            prop = EbxReflect.Fields(t).FirstOrDefault(p => string.Equals(p.Name, name, StringComparison.OrdinalIgnoreCase));
            if (prop == null) return false;
            try { value = prop.GetValue(obj, null); return true; }
            catch { return false; }
        }
    }

    // ------------------------------------------------------------------ export-mesh

    /// <summary>
    /// MeshSetPlugin.FBXExporter.ExportFBX (the editor's Mesh Export), headless: the base head's own
    /// mesh, for the preview renders in CYBERFACE_TIER_T_PLAN §2.8. The exporter takes a
    /// FrostyTaskWindow for progress; the harness has a WPF Application but no window, so it is given
    /// null first and an uninitialized FrostyTaskWindow (whose Update only sets two fields) when that
    /// fails. A missing or empty output file is an error: the command never reports ok for a file
    /// that was not written.
    /// </summary>
    static class MeshExport
    {
        internal static JObj Run(string asset, string outPath, bool singleLod, Dictionary<string, string> opts)
        {
            var name = asset.Replace('\\', '/').Trim().TrimStart('/');
            var version = FbxVersion(opts.ContainsKey("version") ? opts["version"] : "2012");
            var units = FbxUnits(opts.ContainsKey("units") ? opts["units"] : "centimeters");
            var skeleton = opts.ContainsKey("skeleton") ? opts["skeleton"] : "";
            const string fileType = "binary";
            var ext = Path.GetExtension(outPath).ToLowerInvariant();
            if (ext != ".fbx") throw new HarnessException("export-mesh writes .fbx, not " + ext);

            Boot.Start();
            Boot.RequireInitfs();
            var entry = Boot.Am.GetEbxEntry(name);
            if (entry == null) throw new HarnessException("no ebx asset named " + asset);
            if (entry.Type == null || entry.Type.IndexOf("Mesh", StringComparison.OrdinalIgnoreCase) < 0)
                throw new HarnessException(entry.Name + " is a " + entry.Type + ", not a mesh");
            // ExportFBX reads meshAsset.Lods / .Type / .Lods[0].PartTransforms (its IL): the argument
            // is the MeshSet *resource*, not the ebx asset object.
            var meshSet = LoadMeshSet(entry);

            var dir = Path.GetDirectoryName(Path.GetFullPath(outPath));
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            if (File.Exists(outPath)) File.Delete(outPath);

            var exporterType = Plugins.FindType("MeshSetPlugin", "FBXExporter");
            var export = Plugins.Method(exporterType, "ExportFBX", 9);
            var errors = new List<string>();
            foreach (var task in new object[] { null, FormatterServices.GetUninitializedObject(typeof(Frosty.Core.Windows.FrostyTaskWindow)) })
            {
                object exporter;
                try { exporter = Activator.CreateInstance(exporterType, new[] { task }); }
                catch (Exception ex) { errors.Add("construct: " + Msg(ex)); continue; }
                try
                {
                    // ExportFBX loops over meshSets (it derives per-LOD exports from the list the
                    // editor's Mesh Export builds); a null array NREs on the first Length read, and
                    // an empty one IndexOutOfRanges on meshSets[0]. Pass the set we loaded.
                    var meshSetType = Plugins.FindType("MeshSetPlugin", "MeshSet");
                    var loadedSets = Array.CreateInstance(meshSetType, 1);
                    loadedSets.SetValue(meshSet, 0);
                    Plugins.Invoke(export, exporter, meshSet, outPath, version, units, true, singleLod, skeleton, fileType, loadedSets);
                    if (!File.Exists(outPath)) throw new HarnessException("FBXExporter wrote nothing to " + outPath);
                    var bytes = new FileInfo(outPath).Length;
                    if (bytes == 0) throw new HarnessException("FBXExporter wrote an empty file: " + outPath);
                    return new JObj().Set("ok", true).Set("asset", entry.Name).Set("out", outPath).Set("bytes", bytes)
                        .Set("single_lod", singleLod).Set("version", version).Set("units", units)
                        .Set("skeleton", skeleton).Set("file_type", fileType).Set("flatten_hierarchy", true);
                }
                catch (Exception ex)
                {
                    errors.Add((task == null ? "null task: " : "task window: ") + Deep(ex));
                    try { if (File.Exists(outPath)) File.Delete(outPath); } catch { }
                }
            }
            throw new HarnessException("FBXExporter failed headless (" + string.Join(" | ", errors.ToArray()) + "); the editor's Mesh Export window is the fallback");
        }

        /// <summary>The ebx's MeshSet resource through AssetManager.GetResAs&lt;MeshSet&gt;.</summary>
        static object LoadMeshSet(EbxAssetEntry entry)
        {
            var res = Boot.Am.GetResEntry(entry.Name);
            if (res == null)
            {
                // Same fallback as LoadTexture: the asset's Resource field (a ResourceRef).
                var root = Boot.Am.GetEbx(entry, false).RootObject;
                var prop = root.GetType().GetProperty("Resource");
                if (prop != null)
                {
                    var rr = prop.GetValue(root, null);
                    var conv = rr == null ? null : rr.GetType().GetMethods(BindingFlags.Public | BindingFlags.Static)
                        .FirstOrDefault(m => m.Name == "op_Implicit" && m.ReturnType == typeof(ulong));
                    if (conv != null) res = Boot.Am.GetResEntry((ulong)conv.Invoke(null, new[] { rr }));
                }
            }
            if (res == null) throw new HarnessException(entry.Name + " has no MeshSet resource");
            var meshSetType = Plugins.FindType("MeshSetPlugin", "MeshSet");
            var gm = typeof(AssetManager).GetMethods(BindingFlags.Public | BindingFlags.Instance)
                .FirstOrDefault(m => m.Name == "GetResAs" && m.IsGenericMethodDefinition && m.GetParameters().Length == 2);
            if (gm == null) throw new HarnessException("AssetManager.GetResAs<T>(ResAssetEntry, ModifiedResource) not found (the MMC editor version changed)");
            object meshSet;
            try { meshSet = gm.MakeGenericMethod(meshSetType).Invoke(Boot.Am, new object[] { res, null }); }
            catch (TargetInvocationException ex) { throw new HarnessException("reading " + res.Name + " as a MeshSet failed: " + Msg(ex)); }
            if (meshSet == null) throw new HarnessException("the MeshSet resource of " + entry.Name + " could not be read");
            return meshSet;
        }

        /// <summary>
        /// ExportFBX compares the units string against "Millimeters"/"Centimeters"/"Meters"/
        /// "Kilometers" (its IL). The version string is the plugin's own MeshExportVersion name,
        /// "FBX_2012".."FBX_2017".
        /// </summary>
        static string FbxVersion(string v)
        {
            var s = (v ?? "").Trim();
            if (s.StartsWith("FBX", StringComparison.OrdinalIgnoreCase)) s = s.Substring(3).TrimStart('_', ' ');
            int n;
            if (!int.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out n) || n < 2012 || n > 2017)
                throw new HarnessException("--version must be 2012..2017 (the plugin's FBX_2012..FBX_2017), not '" + v + "'");
            return "FBX_" + n.ToString(CultureInfo.InvariantCulture);
        }

        static string FbxUnits(string v)
        {
            var s = (v ?? "").Trim().ToLowerInvariant();
            if (s == "millimeters" || s == "mm") return "Millimeters";
            if (s == "centimeters" || s == "cm") return "Centimeters";
            if (s == "meters" || s == "m") return "Meters";
            if (s == "kilometers" || s == "km") return "Kilometers";
            throw new HarnessException("--units must be millimeters, centimeters, meters or kilometers, not '" + v + "'");
        }

        static string Msg(Exception e)
        {
            if (e is TargetInvocationException && e.InnerException != null) e = e.InnerException;
            return e.GetType().Name + ": " + e.Message;
        }

        /// <summary>Flatten to the innermost exception and its stack, for diagnosing a live call.</summary>
        static string Deep(Exception e)
        {
            while (e.InnerException != null) e = e.InnerException;
            return e.GetType().Name + ": " + e.Message + " @ " + e.StackTrace;
        }
    }

    // ------------------------------------------------------------------ CAS record block codec

    /// <summary>
    /// Decodes a staged .casrecord (the block-compressed record stored in a game/applied CAS
    /// archive) into the logical payload of its EBX/RES/chunk. The file is a sequence of 8-byte
    /// big-endian block headers: u32 decompressed size (low 24 bits), u16 code (codec in bits
    /// 15..8 masked 0x7F; bits 3..0 are the compressed size's high nibble) and u16 compressed
    /// size low 16 bits, followed by the block body. Codec 0x00 is stored (body length must equal
    /// the declared size), 0x02 is zlib, 0x11/0x15/0x19 is Oodle (decoded by the game's own
    /// oo2core_9_win64.dll, the normal 14-argument ABI with 64-byte input/output padding, the
    /// same call validated in MOD_APPLIED_ASSET_RECOVERY.md §3). Oodle is a compression codec,
    /// not encryption; no mod decryptor is used. Other codecs fail with a clear error.
    /// </summary>
    static class CasRecord
    {
        internal static byte[] Decode(byte[] record, out JObj info)
        {
            if (record == null || record.Length == 0) throw new HarnessException("empty CAS record");
            int offset = 0;
            int blocks = 0;
            var codecs = new List<object>();
            var blockList = new List<object>();
            using (var output = new MemoryStream())
            {
                while (offset < record.Length)
                {
                    if (record.Length - offset < 8)
                        throw new HarnessException("truncated CAS block header at offset " + offset);
                    uint rawSize = ((uint)record[offset] << 24) | ((uint)record[offset + 1] << 16) |
                                   ((uint)record[offset + 2] << 8) | record[offset + 3];
                    int size = (int)(rawSize & 0x00FFFFFFu);
                    int code = (record[offset + 4] << 8) | record[offset + 5];
                    int codec = (code >> 8) & 0x7F;
                    int extra = code & 0x0F;
                    int compressedSize = ((record[offset + 6] << 8) | record[offset + 7]) + (extra << 16);
                    offset += 8;
                    if (size <= 0 || size > 32 * 1024 * 1024)
                        throw new HarnessException("invalid CAS block size " + size + " at block " + blocks);
                    if (compressedSize <= 0 || compressedSize > record.Length - offset)
                        throw new HarnessException("invalid or truncated CAS block data at block " + blocks +
                            " (needs " + compressedSize + " B, " + (record.Length - offset) + " B remain)");
                    byte[] body = new byte[compressedSize];
                    Buffer.BlockCopy(record, offset, body, 0, compressedSize);
                    offset += compressedSize;
                    byte[] decoded;
                    if (codec == 0x00)
                    {
                        if (compressedSize != size)
                            throw new HarnessException("stored CAS block " + blocks + " size mismatch: header " + size + ", data " + compressedSize);
                        decoded = body;
                    }
                    else if (codec == 0x02)
                    {
                        decoded = ZlibDecompress(body, size, blocks);
                    }
                    else if (codec == 0x0F)
                    {
                        throw new HarnessException("unsupported CAS block codec 0x0F (zstd) at block " + blocks +
                            "; the retained presentation media fixtures use only stored 0x00 and Oodle 0x11 blocks");
                    }
                    else if (codec == 0x11 || codec == 0x15 || codec == 0x19)
                    {
                        decoded = OodleDecoder.Decompress(body, size, codec);
                    }
                    else
                    {
                        throw new HarnessException("unsupported CAS block codec 0x" + codec.ToString("X2") + " at block " + blocks);
                    }
                    if (decoded == null || decoded.Length != size)
                        throw new HarnessException("CAS block " + blocks + " decoded " +
                            (decoded == null ? 0 : decoded.Length) + " B, expected " + size + " B");
                    output.Write(decoded, 0, decoded.Length);
                    blockList.Add(new JObj().Set("index", blocks).Set("codec", "0x" + codec.ToString("X02"))
                        .Set("compressed_bytes", compressedSize).Set("decoded_bytes", size));
                    codecs.Add("0x" + codec.ToString("X02"));
                    blocks++;
                }
                info = new JObj().Set("blocks", blocks).Set("block_list", blockList)
                    .Set("codecs", codecs.ToArray()).Set("decoded_bytes", (int)output.Length);
                return output.ToArray();
            }
        }

        static byte[] ZlibDecompress(byte[] data, int size, int block)
        {
            if (data.Length < 6)
                throw new HarnessException("zlib CAS block " + block + " is too short");
            try
            {
                using (var input = new MemoryStream(data, 2, data.Length - 6, false))
                using (var deflate = new System.IO.Compression.DeflateStream(input, System.IO.Compression.CompressionMode.Decompress))
                using (var output = new MemoryStream())
                {
                    deflate.CopyTo(output);
                    var bytes = output.ToArray();
                    if (bytes.Length != size)
                        throw new HarnessException("zlib CAS block " + block + " decoded " + bytes.Length + " B, expected " + size + " B");
                    return bytes;
                }
            }
            catch (HarnessException) { throw; }
            catch (Exception ex)
            {
                throw new HarnessException("zlib CAS block " + block + " failed: " + ex.GetType().Name + ": " + ex.Message);
            }
        }
    }

    /// <summary>Direct P/Invoke to the game's Oodle decompressor for CAS block codec 0x11/0x15/0x19.</summary>
    static class OodleDecoder
    {
        [System.Runtime.InteropServices.UnmanagedFunctionPointer(System.Runtime.InteropServices.CallingConvention.Cdecl)]
        delegate long OodleDecompressDelegate(IntPtr src, long srcSize, IntPtr dst, long dstSize,
            int fuzzSafe, int checkCRC, int verbosity, IntPtr decodeBuffer, long decodeBufferSize,
            IntPtr fpCallbacks, IntPtr callbackUserData, IntPtr decoderState, long decoderStateSize, int threadPhase);

        [System.Runtime.InteropServices.DllImport("kernel32.dll", CharSet = System.Runtime.InteropServices.CharSet.Unicode, SetLastError = true)]
        static extern IntPtr LoadLibrary(string fileName);
        [System.Runtime.InteropServices.DllImport("kernel32.dll", CharSet = System.Runtime.InteropServices.CharSet.Ansi, SetLastError = true)]
        static extern IntPtr GetProcAddress(IntPtr hModule, string procName);

        static readonly object LoadLock = new object();
        static OodleDecompressDelegate decompress;
        static string loadedLibrary;

        static void EnsureLoaded()
        {
            if (decompress != null) return;
            lock (LoadLock)
            {
                if (decompress != null) return;
                string dir = Program.GameDir;
                string path = string.IsNullOrEmpty(dir) ? null : Path.Combine(dir, "oo2core_9_win64.dll");
                if ((path == null || !File.Exists(path)) && !string.IsNullOrEmpty(dir) && Directory.Exists(dir))
                {
                    var hits = Directory.GetFiles(dir, "oo2core_*_win64.dll");
                    if (hits.Length > 0) path = hits[0];
                }
                if (string.IsNullOrEmpty(path) || !File.Exists(path))
                    throw new HarnessException("Oodle decoder unavailable: oo2core_9_win64.dll not found in game folder " +
                        dir + " (set MU_MADDEN_GAME_DIR)");
                IntPtr module = LoadLibrary(path);
                if (module == IntPtr.Zero)
                    throw new HarnessException("could not load Oodle decoder " + path +
                        " (Win32 error " + System.Runtime.InteropServices.Marshal.GetLastWin32Error() + ")");
                IntPtr proc = GetProcAddress(module, "OodleLZ_Decompress");
                if (proc == IntPtr.Zero)
                    throw new HarnessException("OodleLZ_Decompress export not found in " + path);
                decompress = (OodleDecompressDelegate)System.Runtime.InteropServices.Marshal.GetDelegateForFunctionPointer(
                    proc, typeof(OodleDecompressDelegate));
                loadedLibrary = path;
            }
        }

        internal static byte[] Decompress(byte[] data, int size, int codec)
        {
            EnsureLoaded();
            byte[] srcPad = new byte[data.Length + 64 + 16];
            Buffer.BlockCopy(data, 0, srcPad, 0, data.Length);
            byte[] dstPad = new byte[size + 64 + 16];
            var srcHandle = System.Runtime.InteropServices.GCHandle.Alloc(srcPad, System.Runtime.InteropServices.GCHandleType.Pinned);
            var dstHandle = System.Runtime.InteropServices.GCHandle.Alloc(dstPad, System.Runtime.InteropServices.GCHandleType.Pinned);
            try
            {
                long n = decompress(srcHandle.AddrOfPinnedObject(), (long)data.Length,
                    dstHandle.AddrOfPinnedObject(), (long)size, 1, 0, 0,
                    IntPtr.Zero, 0, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, 0, 3);
                if (n != (long)size)
                    throw new HarnessException("Oodle decompression failed for CAS block codec 0x" + codec.ToString("X02") +
                        ": returned " + n + ", expected " + size);
                byte[] result = new byte[size];
                Buffer.BlockCopy(dstPad, 0, result, 0, size);
                return result;
            }
            finally
            {
                srcHandle.Free();
                dstHandle.Free();
            }
        }
    }

    // ------------------------------------------------------------------ raw RIFF EBX byte patcher

    /// <summary>
    /// Byte-level RIFF EBX inspection and fixed-size patching (EFIX GUIDs / import pairs and
    /// in-place EBXD asset name). Used as the verified fallback when EbxWriterRiff.GetClass(Guid)
    /// blocks re-serialization on build 3487906. Every patched payload is read back through
    /// EbxReader before it can be saved.
    /// </summary>
    static class RawRiffEbx
    {
        const BindingFlags AnyMember = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static | BindingFlags.Instance;

        internal class RiffChunk
        {
            public string FourCC;
            public int HeaderOffset;
            public int DataOffset;
            public int Size;
        }

        internal static bool IsRiffEbx(byte[] data)
        {
            return data != null && data.Length >= 12
                && data[0] == (byte)'R' && data[1] == (byte)'I' && data[2] == (byte)'F' && data[3] == (byte)'F'
                && data[8] == (byte)'E' && data[9] == (byte)'B' && data[10] == (byte)'X';
        }

        static bool IsPrintableFourCC(byte[] data, int offset)
        {
            if (offset < 0 || offset + 4 > data.Length) return false;
            for (int i = 0; i < 4; i++)
            {
                byte b = data[offset + i];
                if (b < 0x20 || b > 0x7E) return false;
            }
            return true;
        }

        internal static List<RiffChunk> ParseChunks(byte[] data)
        {
            var chunks = new List<RiffChunk>();
            if (!IsRiffEbx(data)) return chunks;
            int pos = 12;
            while (pos + 8 <= data.Length)
            {
                if (!IsPrintableFourCC(data, pos))
                {
                    int advanced = -1;
                    for (int pad = 1; pad <= 16 && pos + pad + 8 <= data.Length; pad++)
                    {
                        if (data[pos + pad - 1] != 0) break;
                        if (IsPrintableFourCC(data, pos + pad)) { advanced = pos + pad; break; }
                    }
                    if (advanced < 0) break;
                    pos = advanced;
                }
                string fourcc = Encoding.ASCII.GetString(data, pos, 4);
                uint rawSize = BitConverter.ToUInt32(data, pos + 4);
                if (rawSize > (uint)(data.Length - (pos + 8))) break;
                int size = (int)rawSize;
                chunks.Add(new RiffChunk { FourCC = fourcc, HeaderOffset = pos, DataOffset = pos + 8, Size = size });
                pos = pos + 8 + size;
                if ((pos & 1) != 0 && pos < data.Length && data[pos] == 0) pos++;
            }
            return chunks;
        }

        internal static JObj Inspect(byte[] data)
        {
            var r = new JObj();
            if (data == null)
                return r.Set("available", false).Set("is_riff", false).Set("bytes", 0);
            bool riff = IsRiffEbx(data);
            string magic = data.Length >= 4 ? Encoding.ASCII.GetString(data, 0, 4) : "";
            string form = data.Length >= 12 ? Encoding.ASCII.GetString(data, 8, 4).TrimEnd('\0', ' ') : "";
            r.Set("available", true).Set("bytes", data.Length).Set("is_riff", riff).Set("magic", magic).Set("form", form);
            var chunkList = new List<object>();
            foreach (var c in ParseChunks(data))
                chunkList.Add(new JObj().Set("fourcc", c.FourCC).Set("offset", c.HeaderOffset).Set("data_offset", c.DataOffset).Set("size", c.Size));
            r.Set("chunks", chunkList);
            return r;
        }

        internal static byte[] ReadRawEbxBytes(EbxAssetEntry entry)
        {
            if (entry == null) return null;
            try
            {
                var modProp = entry.GetType().GetProperty("ModifiedEntry", AnyMember);
                var mod = modProp == null ? null : modProp.GetValue(entry, null);
                if (mod != null)
                {
                    var dataProp = mod.GetType().GetProperty("Data", AnyMember);
                    var raw = dataProp == null ? null : dataProp.GetValue(mod, null) as byte[];
                    if (raw != null && raw.Length > 0) return raw;
                }
            }
            catch { }

            try
            {
                var methods = typeof(AssetManager).GetMethods(AnyMember)
                    .Where(m => m.Name == "GetEbxStream" && m.GetParameters().Length >= 1 && m.GetParameters()[0].ParameterType == typeof(EbxAssetEntry))
                    .OrderBy(m => m.GetParameters().Length)
                    .ToList();
                foreach (var m in methods)
                {
                    var ps = m.GetParameters();
                    object[] callArgs;
                    if (ps.Length == 1) callArgs = new object[] { entry };
                    else if (ps.Length == 2 && ps[1].ParameterType == typeof(bool)) callArgs = new object[] { entry, false };
                    else continue;
                    var stream = m.Invoke(Boot.Am, callArgs) as Stream;
                    if (stream == null) continue;
                    using (stream)
                    using (var mem = new MemoryStream())
                    {
                        stream.CopyTo(mem);
                        if (mem.Length > 0) return mem.ToArray();
                    }
                }
            }
            catch { }
            return null;
        }

        static List<int> FindAll(byte[] haystack, int start, int length, byte[] needle)
        {
            var hits = new List<int>();
            int end = Math.Min(haystack.Length, start + length);
            for (int i = start; i + needle.Length <= end; i++)
            {
                bool match = true;
                for (int j = 0; j < needle.Length; j++)
                    if (haystack[i + j] != needle[j]) { match = false; break; }
                if (match) hits.Add(i);
            }
            return hits;
        }

        internal static byte[] PatchExternalPointer(byte[] raw, Guid fromFile, Guid fromClass, Guid toFile, Guid toClass, out int replacedCount)
        {
            replacedCount = 0;
            if (!IsRiffEbx(raw)) return null;
            var chunks = ParseChunks(raw);
            var efix = chunks.FirstOrDefault(c => c.FourCC == "EFIX");
            if (efix == null) return null;

            var needle = new byte[32];
            Buffer.BlockCopy(fromFile.ToByteArray(), 0, needle, 0, 16);
            Buffer.BlockCopy(fromClass.ToByteArray(), 0, needle, 16, 16);
            var replacement = new byte[32];
            Buffer.BlockCopy(toFile.ToByteArray(), 0, replacement, 0, 16);
            Buffer.BlockCopy(toClass.ToByteArray(), 0, replacement, 16, 16);

            var hits = FindAll(raw, efix.DataOffset, efix.Size, needle);
            if (hits.Count == 0) return null;
            var patched = (byte[])raw.Clone();
            foreach (var pos in hits)
            {
                Buffer.BlockCopy(replacement, 0, patched, pos, 32);
                replacedCount++;
            }
            return patched;
        }

        internal static byte[] PatchCloneIdentity(byte[] raw, EbxAsset original, Guid newFileGuid,
            Dictionary<Guid, Guid> exportedMap, string oldName, string newName, out string reason)
        {
            reason = null;
            if (!IsRiffEbx(raw)) { reason = "source stream is not RIFF EBX"; return null; }
            var chunks = ParseChunks(raw);
            var efix = chunks.FirstOrDefault(c => c.FourCC == "EFIX");
            var ebxd = chunks.FirstOrDefault(c => c.FourCC == "EBXD");
            if (efix == null || ebxd == null) { reason = "RIFF EBX missing EFIX or EBXD chunk"; return null; }

            var patched = (byte[])raw.Clone();
            var oldFileBytes = original.FileGuid.ToByteArray();
            var fileHits = FindAll(patched, efix.DataOffset, efix.Size, oldFileBytes);
            if (fileHits.Count != 1)
            {
                reason = "expected 1 FileGuid in EFIX, found " + fileHits.Count;
                return null;
            }
            Buffer.BlockCopy(newFileGuid.ToByteArray(), 0, patched, fileHits[0], 16);

            foreach (var kv in exportedMap)
            {
                var hits = FindAll(patched, efix.DataOffset, efix.Size, kv.Key.ToByteArray());
                if (hits.Count == 1)
                {
                    Buffer.BlockCopy(kv.Value.ToByteArray(), 0, patched, hits[0], 16);
                    continue;
                }
                if (hits.Count > 1)
                {
                    reason = "expected 1 exported ClassGuid " + kv.Key + " in EFIX, found " + hits.Count;
                    return null;
                }
                // RIFF EBX stores each exported instance's 16-byte GUID inline in EBXD
                // at the start of that exported object's data block, not in EFIX.
                var ebxdHits = FindAll(patched, ebxd.DataOffset, ebxd.Size, kv.Key.ToByteArray());
                if (ebxdHits.Count != 1)
                {
                    reason = "expected 1 exported ClassGuid " + kv.Key + " in EFIX or EBXD, found EFIX=" + hits.Count + " EBXD=" + ebxdHits.Count;
                    return null;
                }
                Buffer.BlockCopy(kv.Value.ToByteArray(), 0, patched, ebxdHits[0], 16);
            }

            var oldNameBytes = Encoding.UTF8.GetBytes(oldName + "\0");
            var newNameBytes = Encoding.UTF8.GetBytes(newName + "\0");
            var nameHits = FindAll(patched, ebxd.DataOffset, ebxd.Size, oldNameBytes);
            if (nameHits.Count != 1)
            {
                reason = "expected 1 root Name string in EBXD, found " + nameHits.Count;
                return null;
            }
            int namePos = nameHits[0];
            int ebxdEnd = ebxd.DataOffset + ebxd.Size;
            int slotLen = oldNameBytes.Length;
            while (namePos + slotLen < ebxdEnd && patched[namePos + slotLen] == 0) slotLen++;
            // Leave at least one trailing NUL byte before any following non-zero data.
            if (newNameBytes.Length > slotLen)
            {
                reason = "destination name (" + newNameBytes.Length + " B) exceeds in-place EBXD string slot (" + slotLen + " B)";
                return null;
            }
            for (int i = 0; i < oldNameBytes.Length; i++) patched[namePos + i] = 0;
            Buffer.BlockCopy(newNameBytes, 0, patched, namePos, newNameBytes.Length);
            return patched;
        }

        internal static EbxAsset ReadBackRiff(byte[] bytes)
        {
            if (bytes == null || bytes.Length == 0) return null;
            bool riff = IsRiffEbx(bytes);
            try
            {
                using (var ms = new MemoryStream(bytes, false))
                using (var reader = EbxReader.CreateProjectReader(ms, Boot.Fs, true, riff))
                    return reader.ReadAsset<EbxAsset>();
            }
            catch
            {
                try
                {
                    var createReader = typeof(EbxReader).GetMethods(BindingFlags.Public | BindingFlags.Static)
                        .FirstOrDefault(m => m.Name == "CreateReader" && m.GetParameters().Length >= 2);
                    if (createReader == null) return null;
                    using (var ms = new MemoryStream(bytes, false))
                    {
                        var ps = createReader.GetParameters();
                        object[] callArgs = ps.Length == 2
                            ? new object[] { ms, Boot.Fs }
                            : new object[] { ms, Boot.Fs, true };
                        using (var reader = (EbxReader)createReader.Invoke(null, callArgs))
                            return reader.ReadAsset<EbxAsset>();
                    }
                }
                catch { return null; }
            }
        }

        internal static bool StoreRawModifiedEbx(EbxAssetEntry entry, byte[] rawBytes, EbxAsset verifiedAsset, out string note)
        {
            note = "";
            try
            {
                var modByBytes = typeof(AssetManager).GetMethod("ModifyEbx", AnyMember, null, new[] { typeof(string), typeof(byte[]) }, null);
                if (modByBytes != null)
                {
                    modByBytes.Invoke(Boot.Am, new object[] { entry.Name, rawBytes });
                    note = "AssetManager.ModifyEbx(string, byte[])";
                    return true;
                }
            }
            catch (Exception ex)
            {
                note = "ModifyEbx(string, byte[]) failed: " + ex.GetBaseException().Message;
            }

            try
            {
                var modProp = entry.GetType().GetProperty("ModifiedEntry", AnyMember);
                if (modProp == null) { note = "EbxAssetEntry.ModifiedEntry not found"; return false; }
                object mod = modProp.GetValue(entry, null);
                if (mod == null)
                {
                    mod = Activator.CreateInstance(modProp.PropertyType);
                    modProp.SetValue(entry, mod, null);
                }
                var mt = mod.GetType();
                var dataObjProp = mt.GetProperty("DataObject", AnyMember);
                if (dataObjProp != null && dataObjProp.CanWrite) dataObjProp.SetValue(mod, null, null);
                var dataProp = mt.GetProperty("Data", AnyMember);
                if (dataProp == null || !dataProp.CanWrite) { note = "ModifiedAssetEntry.Data is not writable"; return false; }
                dataProp.SetValue(mod, rawBytes, null);

                var origSizeProp = mt.GetProperty("OriginalSize", AnyMember);
                if (origSizeProp != null && origSizeProp.CanWrite) origSizeProp.SetValue(mod, (long)rawBytes.Length, null);

                var depProp = mt.GetProperty("DependentAssets", AnyMember);
                if (depProp != null && depProp.CanWrite && verifiedAsset != null)
                    depProp.SetValue(mod, verifiedAsset.Dependencies.ToList(), null);

                var sha1Prop = mt.GetProperty("Sha1", AnyMember);
                if (sha1Prop != null && sha1Prop.CanWrite)
                {
                    var genSha1 = typeof(Utils).GetMethod("GenerateSha1", BindingFlags.Public | BindingFlags.Static, null, new[] { typeof(byte[]) }, null);
                    if (genSha1 != null) sha1Prop.SetValue(mod, genSha1.Invoke(null, new object[] { rawBytes }), null);
                }

                var transientProp = mt.GetProperty("IsTransientModified", AnyMember);
                if (transientProp != null && transientProp.CanWrite) transientProp.SetValue(mod, false, null);

                entry.IsDirty = true;
                note = "ModifiedEntry.Data raw RIFF bytes (" + rawBytes.Length + " B)";
                return true;
            }
            catch (Exception ex)
            {
                note = "StoreRawModifiedEbx failed: " + ex.GetBaseException().Message;
                return false;
            }
        }
    }

    // ------------------------------------------------------------------ 3487906 EBX diagnostic & writer unblock

    /// <summary>
    /// Diagnoses and unblocks FrostySdk.IO.EbxWriterRiff.GetClass(Guid) failures introduced by
    /// Madden 27 build 3487906 (ScoreHudWrapper, ScoreHud_MH, ScoreHud_MN, GameScoreSmallBannerWidget_MH).
    /// All non-baseline FrostySdk internals are reached by reflection so compilation stays pinned to
    /// MMC Editor 1.1.0.7's proven public surface.
    /// </summary>
    static class EbxWriterUnblock
    {
        const BindingFlags AnyMember = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static | BindingFlags.Instance;
        static bool repairAttempted;
        static JObj lastRepairReport;

        sealed class RefEq : IEqualityComparer<object>
        {
            public new bool Equals(object a, object b) { return ReferenceEquals(a, b); }
            public int GetHashCode(object o) { return RuntimeHelpers.GetHashCode(o); }
        }

        static Type FindFrostyType(string name)
        {
            var asm = typeof(EbxBaseWriter).Assembly;
            var exact = asm.GetType(name, false);
            if (exact != null) return exact;
            Type[] types;
            try { types = asm.GetTypes(); }
            catch (ReflectionTypeLoadException ex) { types = ex.Types.Where(t => t != null).ToArray(); }
            return types.FirstOrDefault(t => t.FullName == name || t.Name == name);
        }

        static Exception Unwrap(Exception ex)
        {
            while (ex is TargetInvocationException && ex.InnerException != null) ex = ex.InnerException;
            return ex;
        }

        static bool TryStockWrite(EbxAsset asset, out byte[] bytes, out string writerType, out Exception error)
        {
            bytes = null;
            writerType = null;
            error = null;
            try
            {
                using (var ms = new MemoryStream())
                {
                    using (var writer = EbxBaseWriter.CreateProjectWriter(ms, EbxWriteFlags.IncludeTransient, true))
                    {
                        writerType = writer.GetType().FullName;
                        writer.WriteAsset(asset);
                    }
                    bytes = ms.ToArray();
                }
                return true;
            }
            catch (Exception ex)
            {
                error = Unwrap(ex);
                return false;
            }
        }

        static bool TryCreateWriter(EbxAsset asset, out byte[] bytes, out string writerType, out Exception error)
        {
            bytes = null;
            writerType = null;
            error = null;
            try
            {
                var methods = typeof(EbxBaseWriter).GetMethods(BindingFlags.Public | BindingFlags.Static)
                    .Where(m => m.Name == "CreateWriter")
                    .OrderBy(m => m.GetParameters().Length)
                    .ToList();
                if (methods.Count == 0) { error = new MissingMethodException("EbxBaseWriter.CreateWriter not found"); return false; }
                var createWriter = methods.FirstOrDefault(x => x.GetParameters().Length >= 1 && x.GetParameters()[0].ParameterType == typeof(Stream));
                if (createWriter == null) { error = new MissingMethodException("EbxBaseWriter.CreateWriter(Stream, ...) not found"); return false; }
                using (var ms = new MemoryStream())
                {
                    var ps = createWriter.GetParameters();
                    var callArgs = new object[ps.Length];
                    callArgs[0] = ms;
                    for (int i = 1; i < ps.Length; i++)
                    {
                        if (ps[i].ParameterType == typeof(EbxWriteFlags)) callArgs[i] = EbxWriteFlags.None;
                        else if (ps[i].ParameterType == typeof(bool)) callArgs[i] = true;
                        else callArgs[i] = ps[i].IsOptional ? ps[i].DefaultValue : null;
                    }
                    using (var writer = (EbxBaseWriter)createWriter.Invoke(null, callArgs))
                    {
                        writerType = writer.GetType().FullName;
                        writer.WriteAsset(asset);
                    }
                    bytes = ms.ToArray();
                }
                return true;
            }
            catch (Exception ex)
            {
                error = Unwrap(ex);
                return false;
            }
        }

        static List<Guid> ExtractGuidsFromObject(object o, int depth)
        {
            var found = new List<Guid>();
            if (o == null || depth > 4) return found;
            if (o is Guid)
            {
                var g = (Guid)o;
                if (g != Guid.Empty && !found.Contains(g)) found.Add(g);
                return found;
            }
            var t = o.GetType();
            if (t.IsPrimitive || t == typeof(string) || t.IsEnum) return found;
            foreach (var p in t.GetProperties(AnyMember))
            {
                if (!p.CanRead || p.GetIndexParameters().Length != 0) continue;
                try
                {
                    if (p.PropertyType == typeof(Guid))
                    {
                        var g = (Guid)p.GetValue(o, null);
                        if (g != Guid.Empty && !found.Contains(g)) found.Add(g);
                    }
                    else if (p.PropertyType.Name.IndexOf("TypeRef", StringComparison.OrdinalIgnoreCase) >= 0 ||
                             p.PropertyType.Name.IndexOf("Guid", StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        foreach (var g in ExtractGuidsFromObject(p.GetValue(o, null), depth + 1))
                            if (!found.Contains(g)) found.Add(g);
                    }
                }
                catch { }
            }
            foreach (var f in t.GetFields(AnyMember))
            {
                if (f.IsStatic) continue;
                try
                {
                    if (f.FieldType == typeof(Guid))
                    {
                        var g = (Guid)f.GetValue(o);
                        if (g != Guid.Empty && !found.Contains(g)) found.Add(g);
                    }
                    else if (f.FieldType.Name.IndexOf("TypeRef", StringComparison.OrdinalIgnoreCase) >= 0 ||
                             f.FieldType.Name.IndexOf("Guid", StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        foreach (var g in ExtractGuidsFromObject(f.GetValue(o), depth + 1))
                            if (!found.Contains(g)) found.Add(g);
                    }
                }
                catch { }
            }
            return found;
        }

        static List<Guid> GetTypeAttributeGuids(Type t)
        {
            var guids = new List<Guid>();
            if (t == null) return guids;
            try
            {
                foreach (var attr in t.GetCustomAttributes(false))
                {
                    foreach (var g in ExtractGuidsFromObject(attr, 0))
                        if (!guids.Contains(g)) guids.Add(g);
                    var at = attr.GetType();
                    foreach (var p in at.GetProperties(AnyMember))
                    {
                        if (p.PropertyType != typeof(string) || !p.CanRead || p.GetIndexParameters().Length != 0) continue;
                        if (p.Name.IndexOf("Guid", StringComparison.OrdinalIgnoreCase) < 0 && p.Name != "Value") continue;
                        try
                        {
                            var s = p.GetValue(attr, null) as string;
                            Guid parsed;
                            if (!string.IsNullOrEmpty(s) && Guid.TryParse(s, out parsed) && parsed != Guid.Empty && !guids.Contains(parsed))
                                guids.Add(parsed);
                        }
                        catch { }
                    }
                }
            }
            catch { }

            try
            {
                var refl = typeof(TypeLibrary).GetNestedType("Reflection", AnyMember);
                if (refl != null)
                {
                    var getGuid = refl.GetMethod("GetTypeGuid", AnyMember, null, new[] { typeof(Type) }, null);
                    if (getGuid != null)
                    {
                        var res = getGuid.Invoke(null, new object[] { t });
                        if (res is Guid)
                        {
                            var g = (Guid)res;
                            if (g != Guid.Empty && !guids.Contains(g)) guids.Add(g);
                        }
                    }
                }
            }
            catch { }
            return guids;
        }

        static Type LookupTypeLibraryByGuid(Guid guid)
        {
            try
            {
                var m = typeof(TypeLibrary).GetMethod("GetType", BindingFlags.Public | BindingFlags.Static, null, new[] { typeof(Guid) }, null);
                if (m != null) return m.Invoke(null, new object[] { guid }) as Type;
            }
            catch { }
            return null;
        }

        static JObj ReflectTypeSummary(Type t)
        {
            var o = new JObj().Set("found", t != null);
            if (t == null) return o;
            o.Set("full_name", t.FullName).Set("assembly", t.Assembly.GetName().Name);
            var fields = new List<object>();
            foreach (var f in t.GetFields(AnyMember))
            {
                var fo = new JObj().Set("name", f.Name).Set("type", f.FieldType.Name).Set("static", f.IsStatic);
                if (f.IsStatic)
                {
                    try
                    {
                        var val = f.GetValue(null);
                        var col = val as ICollection;
                        if (col != null) fo.Set("count", col.Count);
                        else if (val != null) fo.Set("value_type", val.GetType().Name);
                    }
                    catch { }
                }
                fields.Add(fo);
            }
            var methods = new List<object>();
            foreach (var m in t.GetMethods(AnyMember))
            {
                if (m.DeclaringType == typeof(object)) continue;
                var nm = m.Name;
                if (nm.IndexOf("Class", StringComparison.OrdinalIgnoreCase) < 0 &&
                    nm.IndexOf("Boxed", StringComparison.OrdinalIgnoreCase) < 0 &&
                    nm.IndexOf("Type", StringComparison.OrdinalIgnoreCase) < 0 &&
                    nm.IndexOf("Guid", StringComparison.OrdinalIgnoreCase) < 0 &&
                    nm.IndexOf("Write", StringComparison.OrdinalIgnoreCase) < 0) continue;
                var sig = nm + "(" + string.Join(", ", m.GetParameters().Select(p => p.ParameterType.Name).ToArray()) + ") -> " + m.ReturnType.Name;
                methods.Add(sig);
            }
            o.Set("fields", fields).Set("relevant_methods", methods);
            return o;
        }

        static void CollectBoxedValues(object value, string path, int depth, HashSet<object> seen, List<KeyValuePair<string, FrostySdk.Ebx.BoxedValueRef>> outList)
        {
            if (value == null || depth > 128) return;
            var t = value.GetType();
            if (EbxReflect.IsLeaf(t) || value is byte[]) return;
            if (t.Name == "CString" || t.Name == "AssetClassGuid" || t.Name == "ResourceRef" || t.Name == "TypeRef" || t.Name == "TypeInfoRef") return;
            if (value is FrostySdk.Ebx.PointerRef)
            {
                var ptr = (FrostySdk.Ebx.PointerRef)value;
                if (ptr.Type == PointerRefType.Internal && ptr.Internal != null)
                    CollectBoxedValues(ptr.Internal, path, depth + 1, seen, outList);
                return;
            }
            if (!t.IsValueType && !seen.Add(value)) return;
            if (value is FrostySdk.Ebx.BoxedValueRef)
            {
                var box = (FrostySdk.Ebx.BoxedValueRef)value;
                outList.Add(new KeyValuePair<string, FrostySdk.Ebx.BoxedValueRef>(path, box));
                if (box.Value != null) CollectBoxedValues(box.Value, path + ".Value", depth + 1, seen, outList);
                return;
            }
            var list = value as IList;
            if (list != null)
            {
                for (int i = 0; i < list.Count; i++)
                    CollectBoxedValues(list[i], path + "[" + i + "]", depth + 1, seen, outList);
                return;
            }
            foreach (var p in EbxReflect.Fields(t))
            {
                object fv;
                try { fv = p.GetValue(value, null); }
                catch { continue; }
                var fp = path.Length == 0 ? p.Name : path + "." + p.Name;
                CollectBoxedValues(fv, fp, depth + 1, seen, outList);
            }
        }

        static object CreateScratchRiffWriter(out MethodInfo getClassMethod, out MethodInfo processBoxedMethod)
        {
            getClassMethod = null;
            processBoxedMethod = null;
            object writer = null;
            try
            {
                writer = EbxBaseWriter.CreateProjectWriter(new MemoryStream(), EbxWriteFlags.IncludeTransient, true);
            }
            catch
            {
                var wt = FindFrostyType("FrostySdk.IO.EbxWriterRiff");
                if (wt != null)
                {
                    try { writer = FormatterServices.GetUninitializedObject(wt); }
                    catch { }
                }
            }
            if (writer != null)
            {
                var wt = writer.GetType();
                getClassMethod = wt.GetMethod("GetClass", AnyMember, null, new[] { typeof(Guid) }, null);
                processBoxedMethod = wt.GetMethod("ProcessBoxedValue", AnyMember, null, new[] { typeof(FrostySdk.Ebx.BoxedValueRef) }, null);
            }
            return writer;
        }

        internal static JObj DiagnoseAsset(EbxAssetEntry entry, EbxAsset asset)
        {
            var missingGuids = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var missingTypes = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var failingBoxed = new List<object>();

            byte[] rawBytes = RawRiffEbx.ReadRawEbxBytes(entry);
            var rawInfo = RawRiffEbx.Inspect(rawBytes);

            byte[] stockBytes;
            string stockWriterType;
            Exception stockEx;
            bool stockOk = TryStockWrite(asset, out stockBytes, out stockWriterType, out stockEx);

            byte[] createBytes;
            string createWriterType;
            Exception createEx;
            bool createOk = TryCreateWriter(asset, out createBytes, out createWriterType, out createEx);

            MethodInfo getClassMethod, processBoxedMethod;
            object scratchWriter = CreateScratchRiffWriter(out getClassMethod, out processBoxedMethod);

            var objectTypesChecked = new HashSet<string>(StringComparer.Ordinal);
            var objectTypeDiagnostics = new List<object>();
            foreach (var obj in asset.Objects)
            {
                if (obj == null) continue;
                var ot = obj.GetType();
                if (!objectTypesChecked.Add(ot.FullName)) continue;
                var attrGuids = GetTypeAttributeGuids(ot);
                foreach (var g in attrGuids)
                {
                    var tlType = LookupTypeLibraryByGuid(g);
                    string gcErr = null;
                    bool? gcOk = null;
                    if (scratchWriter != null && getClassMethod != null)
                    {
                        try { getClassMethod.Invoke(scratchWriter, new object[] { g }); gcOk = true; }
                        catch (Exception ex) { gcOk = false; gcErr = Unwrap(ex).GetType().Name + ": " + Unwrap(ex).Message; }
                    }
                    if (tlType == null || (gcOk.HasValue && !gcOk.Value))
                    {
                        missingGuids.Add(g.ToString());
                        missingTypes.Add(ot.Name);
                        objectTypeDiagnostics.Add(new JObj()
                            .Set("type", ot.Name)
                            .Set("guid", g.ToString())
                            .Set("type_library_found", tlType != null)
                            .Set("writer_get_class_ok", gcOk)
                            .Set("writer_get_class_error", gcErr));
                    }
                }
            }

            var boxedList = new List<KeyValuePair<string, FrostySdk.Ebx.BoxedValueRef>>();
            CollectBoxedValues(asset.RootObject, "", 0, new HashSet<object>(new RefEq()), boxedList);

            foreach (var kv in boxedList)
            {
                var path = kv.Key;
                var box = kv.Value;
                var candidateGuids = new List<Guid>();
                foreach (var g in ExtractGuidsFromObject(box, 0))
                    if (!candidateGuids.Contains(g)) candidateGuids.Add(g);
                if (box.Value != null)
                {
                    foreach (var g in GetTypeAttributeGuids(box.Value.GetType()))
                        if (!candidateGuids.Contains(g)) candidateGuids.Add(g);
                }

                string getClassErr = null;
                Guid failingGuid = Guid.Empty;
                bool? getClassOk = null;
                bool? typeLibOk = null;
                foreach (var g in candidateGuids)
                {
                    var tl = LookupTypeLibraryByGuid(g);
                    if (tl == null) typeLibOk = false;
                    else if (!typeLibOk.HasValue) typeLibOk = true;

                    if (scratchWriter != null && getClassMethod != null)
                    {
                        try
                        {
                            getClassMethod.Invoke(scratchWriter, new object[] { g });
                            if (!getClassOk.HasValue) getClassOk = true;
                        }
                        catch (Exception ex)
                        {
                            var u = Unwrap(ex);
                            getClassOk = false;
                            failingGuid = g;
                            getClassErr = u.GetType().Name + ": " + u.Message;
                        }
                    }
                }

                string procErr = null;
                bool? procOk = null;
                if (scratchWriter != null && processBoxedMethod != null)
                {
                    try
                    {
                        processBoxedMethod.Invoke(scratchWriter, new object[] { box });
                        procOk = true;
                    }
                    catch (Exception ex)
                    {
                        var u = Unwrap(ex);
                        procOk = false;
                        procErr = u.GetType().Name + ": " + u.Message;
                    }
                }

                bool isFailure = (getClassOk.HasValue && !getClassOk.Value)
                    || (procOk.HasValue && !procOk.Value)
                    || (typeLibOk.HasValue && !typeLibOk.Value);
                if (isFailure)
                {
                    if (failingGuid != Guid.Empty) missingGuids.Add(failingGuid.ToString());
                    foreach (var g in candidateGuids) missingGuids.Add(g.ToString());
                    if (box.Value != null) missingTypes.Add(box.Value.GetType().Name);
                    var origRef = "";
                    try
                    {
                        object origRefObj = box.OriginalTypeRef;
                        origRef = origRefObj == null ? "" : origRefObj.ToString();
                    }
                    catch { }
                    failingBoxed.Add(new JObj()
                        .Set("path", path)
                        .Set("display", box.ToString())
                        .Set("ebx_field_type", box.Type.ToString())
                        .Set("array_type", box.ArrayType.ToString())
                        .Set("category", box.Category.ToString())
                        .Set("value_type", box.Value == null ? null : box.Value.GetType().Name)
                        .Set("original_type_ref", origRef)
                        .Set("candidate_guids", candidateGuids.Select(g => g.ToString()).ToArray())
                        .Set("failing_guid", failingGuid == Guid.Empty ? null : failingGuid.ToString())
                        .Set("type_library_found", typeLibOk)
                        .Set("writer_get_class_ok", getClassOk)
                        .Set("writer_get_class_error", getClassErr)
                        .Set("process_boxed_ok", procOk)
                        .Set("process_boxed_error", procErr));
                }
            }

            if (scratchWriter is IDisposable) { try { ((IDisposable)scratchWriter).Dispose(); } catch { } }

            var sdkReflection = new JObj()
                .Set("ebx_writer_riff", ReflectTypeSummary(FindFrostyType("FrostySdk.IO.EbxWriterRiff")))
                .Set("ebx_reader_riff", ReflectTypeSummary(FindFrostyType("FrostySdk.IO.EbxReaderRiff")))
                .Set("type_library", ReflectTypeSummary(typeof(TypeLibrary)))
                .Set("shared_type_descriptor_types", FindSharedDescriptorTypeNames());

            var unblockProbe = new JObj().Set("needed", !stockOk);
            string verdict = stockOk ? "WRITABLE" : "WRITER_BLOCKED";
            if (!stockOk)
            {
                string mode, unblockErr;
                byte[] fixedBytes = SerializeForProject(asset, out mode, out unblockErr);
                bool unblocked = fixedBytes != null;
                unblockProbe.Set("type_table_repair", lastRepairReport)
                    .Set("unblocked", unblocked)
                    .Set("writer_mode", mode)
                    .Set("serialized_bytes", fixedBytes == null ? 0 : fixedBytes.Length)
                    .Set("error", unblockErr)
                    .Set("raw_riff_fallback_available", RawRiffEbx.IsRiffEbx(rawBytes));
                if (unblocked) verdict = "UNBLOCKED";
            }

            return new JObj()
                .Set("command", "ebx-diag")
                .Set("verdict", verdict)
                .Set("game_build", Boot.Fs.Head)
                .Set("asset", entry.Name)
                .Set("asset_type", entry.Type)
                .Set("file_guid", asset.FileGuid.ToString())
                .Set("root_guid", asset.RootInstanceGuid.ToString())
                .Set("object_count", asset.Objects.Count())
                .Set("distinct_object_types", objectTypesChecked.Count)
                .Set("boxed_value_count", boxedList.Count)
                .Set("stock_writer_type", stockWriterType)
                .Set("stock_writer_ok", stockOk)
                .Set("stock_writer_bytes", stockBytes == null ? 0 : stockBytes.Length)
                .Set("stock_writer_error", stockEx == null ? null : stockEx.GetType().Name + ": " + stockEx.Message)
                .Set("stock_writer_stack", stockEx == null ? null : stockEx.StackTrace)
                .Set("create_writer_type", createWriterType)
                .Set("create_writer_ok", createOk)
                .Set("create_writer_error", createEx == null ? null : createEx.GetType().Name + ": " + createEx.Message)
                .Set("missing_class_guids", missingGuids.OrderBy(x => x).ToArray())
                .Set("missing_object_types", missingTypes.OrderBy(x => x).ToArray())
                .Set("failing_object_types", objectTypeDiagnostics)
                .Set("failing_boxed_values", failingBoxed)
                .Set("raw_riff", rawInfo)
                .Set("sdk_reflection", sdkReflection)
                .Set("unblock_probe", unblockProbe);
        }

        static string[] FindSharedDescriptorTypeNames()
        {
            Type[] types;
            try { types = typeof(EbxBaseWriter).Assembly.GetTypes(); }
            catch (ReflectionTypeLoadException ex) { types = ex.Types.Where(t => t != null).ToArray(); }
            return types.Where(t => t.Name.IndexOf("SharedTypeDescriptor", StringComparison.OrdinalIgnoreCase) >= 0)
                .Select(t => t.FullName).OrderBy(n => n).ToArray();
        }

        internal static void EnsureTypeTablesRepaired()
        {
            if (repairAttempted) return;
            TryRepairTypeTables();
        }

        static void EnsureSharedTypeDescriptorsLoaded()
        {
            var r2 = FindFrostyType("FrostySdk.IO.EbxReaderV2");
            if (r2 == null || Boot.Fs == null || !Boot.InitfsLoaded) return;
            var stdField = r2.GetField("std", AnyMember);
            var patchField = r2.GetField("patchStd", AnyMember);
            if (stdField == null || stdField.GetValue(null) != null) return;
            var stdType = FindFrostyType("FrostySdk.IO.EbxSharedTypeDescriptors");
            if (stdType == null) return;
            try
            {
                var ctor2 = stdType.GetConstructor(AnyMember, null, new[] { typeof(FileSystemManager), typeof(string) }, null);
                var ctor3 = stdType.GetConstructor(AnyMember, null, new[] { typeof(FileSystemManager), typeof(string), typeof(bool) }, null);
                if (ctor2 != null && Boot.Fs.HasFileInMemoryFs("SharedTypeDescriptors.ebx"))
                    stdField.SetValue(null, ctor2.Invoke(new object[] { Boot.Fs, "SharedTypeDescriptors.ebx" }));
                if (patchField != null && patchField.GetValue(null) == null && Boot.Fs.HasFileInMemoryFs("SharedTypeDescriptors_patch.ebx"))
                {
                    if (ctor3 != null) patchField.SetValue(null, ctor3.Invoke(new object[] { Boot.Fs, "SharedTypeDescriptors_patch.ebx", true }));
                    else if (ctor2 != null) patchField.SetValue(null, ctor2.Invoke(new object[] { Boot.Fs, "SharedTypeDescriptors_patch.ebx" }));
                }
            }
            catch { }
        }

        /// <summary>
        /// Attempts in-process reconciliation between FrostySdk's SharedTypeDescriptors (std vs
        /// patchStd) and TypeLibrary GUID tables so 3487906/3495249 patch descriptors and missing
        /// SDK enum/type descriptors are visible to EbxWriterRiff.GetClass(Guid). Non-destructive:
        /// never overwrites existing entries.
        /// </summary>
        static JObj TryRepairTypeTables()
        {
            repairAttempted = true;
            EnsureSharedTypeDescriptorsLoaded();
            int patched = 0;
            var actions = new List<string>();
            var tables = new List<KeyValuePair<string, object>>();
            var seenTables = new HashSet<object>(new RefEq());

            Action<string, object> collectFromObject = delegate(string prefix, object target)
            {
                if (target == null) return;
                foreach (var f in target.GetType().GetFields(AnyMember))
                {
                    if (f.IsStatic) continue;
                    if (f.FieldType.Name.IndexOf("SharedTypeDescriptor", StringComparison.OrdinalIgnoreCase) < 0) continue;
                    try
                    {
                        var v = f.GetValue(target);
                        if (v != null && seenTables.Add(v)) tables.Add(new KeyValuePair<string, object>(prefix + "." + f.Name, v));
                    }
                    catch { }
                }
            };

            Type[] sdkTypes;
            try { sdkTypes = typeof(EbxBaseWriter).Assembly.GetTypes(); }
            catch (ReflectionTypeLoadException ex) { sdkTypes = ex.Types.Where(t => t != null).ToArray(); }
            foreach (var t in sdkTypes)
            {
                foreach (var f in t.GetFields(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static))
                {
                    if (f.FieldType.Name.IndexOf("SharedTypeDescriptor", StringComparison.OrdinalIgnoreCase) < 0) continue;
                    try
                    {
                        var v = f.GetValue(null);
                        if (v != null && seenTables.Add(v)) tables.Add(new KeyValuePair<string, object>(t.Name + "." + f.Name, v));
                    }
                    catch { }
                }
            }
            collectFromObject("AssetManager", Boot.Am);
            collectFromObject("FileSystemManager", Boot.Fs);

            // Sync missing Guid entries from any patch descriptor table into any base descriptor table.
            var patchTables = tables.Where(kv => kv.Key.IndexOf("patch", StringComparison.OrdinalIgnoreCase) >= 0).ToList();
            var baseTables = tables.Where(kv => kv.Key.IndexOf("patch", StringComparison.OrdinalIgnoreCase) < 0).ToList();
            foreach (var pt in patchTables)
            {
                foreach (var bt in baseTables)
                {
                    int copied = SyncDescriptorTable(pt.Value, bt.Value);
                    if (copied > 0)
                    {
                        patched += copied;
                        actions.Add("copied " + copied + " Guid class mapping(s) from " + pt.Key + " -> " + bt.Key);
                    }
                }
            }

            // Reconcile TypeLibrary Guid->Type aliases with live descriptor tables by class name hash.
            int aliased = ReconcileTypeLibraryAliases(tables);
            if (aliased > 0)
            {
                patched += aliased;
                actions.Add("registered " + aliased + " TypeLibrary/descriptor Guid alias(es)");
            }

            // Register concrete SDK types (e.g. enums like ThemeType / ScoreHud) whose TypeInfoGuid
            // is absent from SharedTypeDescriptors.ebx so EbxWriterRiff.GetClass(Guid) does not throw.
            int synthesized = RegisterMissingSdkDescriptors();
            if (synthesized > 0)
            {
                patched += synthesized;
                actions.Add("registered " + synthesized + " missing SDK descriptor(s) in EbxReaderV2.std");
            }

            lastRepairReport = new JObj()
                .Set("tables_discovered", tables.Select(kv => kv.Key).ToArray())
                .Set("patched_entries", patched)
                .Set("actions", actions);
            return lastRepairReport;
        }

        static IDictionary FindGuidDict(object table)
        {
            if (table == null) return null;
            foreach (var f in table.GetType().GetFields(AnyMember))
            {
                if (f.IsStatic) continue;
                try
                {
                    var d = f.GetValue(table) as IDictionary;
                    if (d == null) continue;
                    var gt = f.FieldType.IsGenericType ? f.FieldType.GetGenericArguments() : Type.EmptyTypes;
                    if (gt.Length == 2 && gt[0] == typeof(Guid)) return d;
                }
                catch { }
            }
            return null;
        }

        static IList FindListByFieldName(object table, string hint)
        {
            if (table == null) return null;
            foreach (var f in table.GetType().GetFields(AnyMember))
            {
                if (f.IsStatic || f.Name.IndexOf(hint, StringComparison.OrdinalIgnoreCase) < 0) continue;
                try
                {
                    var list = f.GetValue(table) as IList;
                    if (list != null) return list;
                }
                catch { }
            }
            return null;
        }

        static int SyncDescriptorTable(object srcTable, object dstTable)
        {
            if (srcTable == null || dstTable == null || ReferenceEquals(srcTable, dstTable)) return 0;
            var srcMap = FindGuidDict(srcTable);
            var dstMap = FindGuidDict(dstTable);
            if (srcMap == null || dstMap == null) return 0;

            var srcClasses = FindListByFieldName(srcTable, "class");
            var dstClasses = FindListByFieldName(dstTable, "class");
            var srcFields = FindListByFieldName(srcTable, "field");
            var dstFields = FindListByFieldName(dstTable, "field");
            var dstGuids = FindListByFieldName(dstTable, "guid");

            int copied = 0;
            var keys = new List<object>();
            foreach (var k in srcMap.Keys) keys.Add(k);
            foreach (var key in keys)
            {
                if (dstMap.Contains(key)) continue;
                var val = srcMap[key];
                if (val is int && srcClasses != null && dstClasses != null)
                {
                    int srcIdx = (int)val;
                    if (srcIdx < 0 || srcIdx >= srcClasses.Count) continue;
                    object cls = srcClasses[srcIdx];
                    if (cls == null) continue;
                    if (srcFields != null && dstFields != null)
                    {
                        var fiProp = cls.GetType().GetProperty("FieldIndex", AnyMember);
                        var fcProp = cls.GetType().GetProperty("FieldCount", AnyMember);
                        var fiField = cls.GetType().GetField("FieldIndex", AnyMember);
                        var fcField = cls.GetType().GetField("FieldCount", AnyMember);
                        int fieldStart = fiProp != null ? Convert.ToInt32(fiProp.GetValue(cls, null))
                            : (fiField != null ? Convert.ToInt32(fiField.GetValue(cls)) : -1);
                        int fieldCount = fcProp != null ? Convert.ToInt32(fcProp.GetValue(cls, null))
                            : (fcField != null ? Convert.ToInt32(fcField.GetValue(cls)) : 0);
                        if (fieldStart >= 0 && fieldCount > 0 && fieldStart + fieldCount <= srcFields.Count)
                        {
                            int newFieldStart = dstFields.Count;
                            for (int i = 0; i < fieldCount; i++) dstFields.Add(srcFields[fieldStart + i]);
                            if (fiProp != null && fiProp.CanWrite) fiProp.SetValue(cls, newFieldStart, null);
                            else if (fiField != null) fiField.SetValue(cls, newFieldStart);
                        }
                    }
                    int newClassIdx = dstClasses.Count;
                    dstClasses.Add(cls);
                    if (dstGuids != null && key is Guid)
                    {
                        while (dstGuids.Count < newClassIdx) dstGuids.Add(Guid.Empty);
                        if (dstGuids.Count == newClassIdx) dstGuids.Add((Guid)key);
                    }
                    dstMap[key] = newClassIdx;
                    copied++;
                }
                else if (!(val is int))
                {
                    try { dstMap[key] = val; copied++; } catch { }
                }
            }
            return copied;
        }

        static int ReconcileTypeLibraryAliases(List<KeyValuePair<string, object>> tables)
        {
            int added = 0;
            // Collect static Guid->Type dictionary on TypeLibrary if present.
            IDictionary tlGuidToType = null;
            foreach (var f in typeof(TypeLibrary).GetFields(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static))
            {
                try
                {
                    var d = f.GetValue(null) as IDictionary;
                    if (d == null) continue;
                    var gt = f.FieldType.IsGenericType ? f.FieldType.GetGenericArguments() : Type.EmptyTypes;
                    if (gt.Length == 2 && gt[0] == typeof(Guid) && gt[1] == typeof(Type)) { tlGuidToType = d; break; }
                }
                catch { }
            }
            if (tlGuidToType == null) return 0;

            var byHash = new Dictionary<uint, KeyValuePair<Guid, Type>>();
            foreach (DictionaryEntry de in tlGuidToType)
            {
                var g = (Guid)de.Key;
                var t = de.Value as Type;
                if (t == null) continue;
                uint h = unchecked((uint)Frosty.Hash.Fnv1.HashString(t.Name));
                if (!byHash.ContainsKey(h)) byHash[h] = new KeyValuePair<Guid, Type>(g, t);
            }

            foreach (var tb in tables)
            {
                var map = FindGuidDict(tb.Value);
                var classes = FindListByFieldName(tb.Value, "class");
                if (map == null || classes == null) continue;
                var snapshot = new List<KeyValuePair<Guid, object>>();
                foreach (DictionaryEntry de in map)
                    if (de.Key is Guid) snapshot.Add(new KeyValuePair<Guid, object>((Guid)de.Key, de.Value));
                foreach (var kv in snapshot)
                {
                    object cls = kv.Value is int && (int)kv.Value >= 0 && (int)kv.Value < classes.Count
                        ? classes[(int)kv.Value]
                        : kv.Value;
                    if (cls == null) continue;
                    uint nameHash = 0;
                    var nhProp = cls.GetType().GetProperty("NameHash", AnyMember);
                    var nhField = cls.GetType().GetField("NameHash", AnyMember);
                    if (nhProp != null) nameHash = Convert.ToUInt32(nhProp.GetValue(cls, null));
                    else if (nhField != null) nameHash = Convert.ToUInt32(nhField.GetValue(cls));
                    if (nameHash == 0) continue;
                    KeyValuePair<Guid, Type> sdkPair;
                    if (!byHash.TryGetValue(nameHash, out sdkPair)) continue;
                    if (!tlGuidToType.Contains(kv.Key))
                    {
                        try { tlGuidToType[kv.Key] = sdkPair.Value; added++; } catch { }
                    }
                    if (!map.Contains(sdkPair.Key))
                    {
                        try { map[sdkPair.Key] = kv.Value; added++; } catch { }
                    }
                    foreach (var tig in sdkPair.Value.GetCustomAttributes(typeof(FrostySdk.Attributes.TypeInfoGuidAttribute), false)
                        .Cast<FrostySdk.Attributes.TypeInfoGuidAttribute>())
                    {
                        if (!map.Contains(tig.Guid))
                        {
                            try { map[tig.Guid] = kv.Value; added++; } catch { }
                        }
                    }
                }
            }
            return added;
        }

        static int RegisterMissingSdkDescriptors()
        {
            var r2 = FindFrostyType("FrostySdk.IO.EbxReaderV2");
            if (r2 == null) return 0;
            var stdField = r2.GetField("std", AnyMember);
            var stdObj = stdField == null ? null : stdField.GetValue(null);
            if (stdObj == null) return 0;

            var stdClasses = FindListByFieldName(stdObj, "classes");
            var stdFields = FindListByFieldName(stdObj, "fields");
            var stdGuids = FindListByFieldName(stdObj, "guid");
            var stdMapping = FindGuidDict(stdObj);
            if (stdClasses == null || stdFields == null || stdGuids == null || stdMapping == null) return 0;

            int registered = 0;
            foreach (var sdkType in TypeLibrary.GetConcreteTypes())
            {
                var tigs = sdkType.GetCustomAttributes(typeof(FrostySdk.Attributes.TypeInfoGuidAttribute), false)
                    .Cast<FrostySdk.Attributes.TypeInfoGuidAttribute>().ToList();
                if (tigs.Count == 0) continue;
                bool alreadyMapped = false;
                for (int i = 0; i < tigs.Count; i++)
                {
                    if (stdMapping.Contains(tigs[i].Guid)) { alreadyMapped = true; break; }
                }
                if (alreadyMapped) continue;

                var meta = (FrostySdk.Attributes.EbxClassMetaAttribute)Attribute.GetCustomAttribute(
                    sdkType, typeof(FrostySdk.Attributes.EbxClassMetaAttribute), false);
                if (meta == null) continue;

                var newCls = new EbxClass();
                newCls.Name = sdkType.Name;
                newCls.NameHash = unchecked((uint)Frosty.Hash.Fnv1.HashString(sdkType.Name));
                newCls.Type = meta.Flags;
                newCls.Alignment = sdkType.IsEnum ? (byte)0 : meta.Alignment;
                newCls.Size = sdkType.IsEnum ? (ushort)0 : meta.Size;
                newCls.FieldIndex = stdFields.Count;
                newCls.FieldCount = 0;

                if (sdkType.IsEnum)
                {
                    foreach (var en in Enum.GetNames(sdkType))
                    {
                        var ef = new EbxField();
                        ef.Name = en;
                        ef.NameHash = unchecked((uint)Frosty.Hash.Fnv1.HashString(en));
                        ef.DataOffset = unchecked((uint)(Convert.ToInt64(Enum.Parse(sdkType, en)) & 0xFFFFFFFFL));
                        stdFields.Add(ef);
                        newCls.FieldCount++;
                    }
                }

                int idx = stdClasses.Count;
                newCls.Index = idx;
                stdClasses.Add(newCls);
                while (stdGuids.Count < idx) stdGuids.Add(Guid.Empty);
                stdGuids.Add(tigs[tigs.Count - 1].Guid);
                for (int i = 0; i < tigs.Count; i++)
                {
                    if (!stdMapping.Contains(tigs[i].Guid)) stdMapping[tigs[i].Guid] = idx;
                }
                registered++;
            }
            return registered;
        }

        static bool VerifyRoundTrip(byte[] bytes, EbxAsset original)
        {
            if (bytes == null || bytes.Length == 0) return false;
            var rb = RawRiffEbx.ReadBackRiff(bytes);
            return rb != null && rb.IsValid && rb.Objects.Count() == original.Objects.Count();
        }

        internal static byte[] SerializeForProject(EbxAsset asset, out string mode, out string error)
        {
            mode = "stock";
            error = null;
            byte[] bytes;
            string writerType;
            Exception stockEx;
            if (TryStockWrite(asset, out bytes, out writerType, out stockEx))
                return bytes;

            // Layer 1: runtime SharedTypeDescriptor / TypeLibrary table reconciliation.
            if (!repairAttempted) TryRepairTypeTables();
            Exception afterRepairEx;
            if (TryStockWrite(asset, out bytes, out writerType, out afterRepairEx) && VerifyRoundTrip(bytes, asset))
            {
                mode = "type_table_patch";
                return bytes;
            }

            // Layer 2: alternate CreateWriter path (verified via read-back).
            Exception createEx;
            if (TryCreateWriter(asset, out bytes, out writerType, out createEx) && VerifyRoundTrip(bytes, asset))
            {
                mode = "create_writer_fallback";
                return bytes;
            }

            var cause = afterRepairEx ?? stockEx;
            mode = "blocked";
            error = "WRITER_BLOCKED: " + (cause == null ? "unknown writer error" : cause.GetType().Name + ": " + cause.Message)
                + " (run `MmcHarness.exe ebx-diag <asset>` for missing build-3487906 class GUIDs or update MU_MMC_EDITOR_DIR)";
            return null;
        }

        internal static bool TryEnsureWritable(EbxAssetEntry entry, EbxAsset asset, out string mode, out string error)
        {
            byte[] bytes = SerializeForProject(asset, out mode, out error);
            if (bytes != null) return true;
            if (entry != null && error != null && error.IndexOf(entry.Name, StringComparison.OrdinalIgnoreCase) < 0)
                error = error + " [asset: " + entry.Name + "]";
            return false;
        }

        internal static void EnsureWritableBeforeSave(EbxAssetEntry entry, EbxAsset asset, out string mode)
        {
            string err;
            if (!TryEnsureWritable(entry, asset, out mode, out err))
                throw new HarnessException(err);
        }
    }
}
