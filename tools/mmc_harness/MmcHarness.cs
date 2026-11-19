// MmcHarness: a headless console front end over MMC Editor's own Frosty libraries.
//
// Build:   bash tools/mmc_harness/build.sh   (C# 5, csc.exe from .NET Framework 4.x, x64)
// Output:  C:\Madden27Modding\MuHarness\MmcHarness.exe (outside the repo)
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
            "  hud-away-probe <project.fbproject> <mu/research/afc-hud> <comma-separated-afc-ids> [--rebuild]\n" +
            "  ebx-clone <project.fbproject> <source> <mu/research/destination>\n" +
            "  ebx-rewire <project.fbproject> <asset> <from-asset> <to-asset> [--allow-none]\n" +
            "  texture-clone <project.fbproject> <source-ebx> <mu/research/destination> [--res NAME] [--bundle B[,B]]\n" +
            "  res-clone <project.fbproject> <source-ebx> <mu/research/destination> [--res NAME] [--bundle B[,B]] [--zero-meta] [--register-font]\n" +
            "  ebx-set <project.fbproject> <asset> <field.path[0].x> <value>\n" +
            "  ebx-set-batch <project.fbproject> <ops.tsv>   (lines: asset<TAB>path<TAB>value; one boot, one save)\n" +
            "  duplicate-face <project.fbproject> <source-head-folder> <LastFirst_N>\n" +
            "  export-mesh <mesh-asset> <out.fbx> [--single-lod] [--skeleton NAME] [--version 2012] [--units centimeters]\n" +
            "  export-mod <project.fbproject> <out.fbmod> --title T --author A --version V [--category C] [--description D] [--legacy]";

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
                    a == "--register-font" || a == "--zero-meta" || a == "--allow-none") { flags.Add(a); continue; }
                if (a.StartsWith("--") && a.Length > 2)
                {
                    if (i + 1 >= args.Length) throw new HarnessException("missing value for " + a);
                    opts[a.Substring(2)] = args[++i];
                    continue;
                }
                pos.Add(a);
            }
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
                case "hud-away-probe": Need(pos, 3, "hud-away-probe <project> <mu/research/afc-hud> <afc-ids>"); return HudAwayProbe(pos[0], pos[1], pos[2], flags.Contains("--rebuild"));
                case "ebx-clone": Need(pos, 3, "ebx-clone <project> <source> <mu/research/destination>"); return EbxClone(pos[0], pos[1], pos[2]);
                case "ebx-rewire": Need(pos, 4, "ebx-rewire <project> <asset> <from-asset> <to-asset>"); return EbxRewire(pos[0], pos[1], pos[2], pos[3], flags.Contains("--allow-none"));
                case "texture-clone":
                    Need(pos, 3, "texture-clone <project> <source-ebx> <mu/research/destination>");
                    return CloneWithResource(pos[0], pos[1], pos[2], Opt(opts, "res", null), Opt(opts, "bundle", null), true, false, false);
                case "res-clone":
                    Need(pos, 3, "res-clone <project> <source-ebx> <mu/research/destination>");
                    return CloneWithResource(pos[0], pos[1], pos[2], Opt(opts, "res", null), Opt(opts, "bundle", null), false,
                        flags.Contains("--zero-meta"), flags.Contains("--register-font"));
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

        // Research-only EBX clone. External dependencies stay shared; RES/chunks are not copied.
        static JObj EbxClone(string projectPath, string source, string destination)
        {
            destination = Norm(destination);
            if (!destination.StartsWith("mu/research/", StringComparison.OrdinalIgnoreCase) ||
                destination.Split('/').Any(p => p == "." || p == ".." || p.Length == 0))
                throw new HarnessException("clone destination must be a new asset under mu/research/");
            Boot.Start();
            Boot.RequireInitfs();
            var project = Projects.Open(projectPath);
            if (Boot.Am.GetEbxEntry(destination) != null) throw new HarnessException("destination already exists: " + destination);
            var entry = Ebx(source);
            var original = Boot.Am.GetEbx(entry, false);
            var oldFileGuid = original.FileGuid;
            // Use the SDK's project serializer to preserve internal reference topology.
            EbxAsset clone;
            using (var buffer = new MemoryStream())
            {
                using (var writer = EbxBaseWriter.CreateProjectWriter(buffer, EbxWriteFlags.IncludeTransient, true))
                    writer.WriteAsset(original);
                buffer.Position = 0;
                bool riff = buffer.Length >= 4 && Encoding.ASCII.GetString(buffer.GetBuffer(), 0, 4) == "RIFF";
                Console.Error.WriteLine("harness: clone project serialization bytes=" + buffer.Length + " riff=" + riff);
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
            var bundles = entry.Bundles.Concat(entry.AddedBundles).Except(entry.RemBundles).Distinct().ToArray();
            if (bundles.Length == 0) throw new HarnessException("source has no bundle membership; clone refused");
            var added = Boot.Am.AddEbx(destination, clone, bundles);
            Projects.Save(project, projectPath);
            return new JObj().Set("ok", true).Set("project", projectPath).Set("source", entry.Name)
                .Set("destination", added.Name).Set("source_file_guid", oldFileGuid.ToString())
                .Set("file_guid", clone.FileGuid.ToString()).Set("root_guid", clone.RootInstanceGuid.ToString())
                .Set("object_count", clone.Objects.Count()).Set("exported_identity_map", identities)
                .Set("bundle_ids", bundles).Set("external_dependencies_shared", clone.Dependencies.Select(g => g.ToString()).ToArray())
                .Set("is_added", added.IsAdded).Set("modified_assets", Boot.Am.GetModifiedCount());
        }

        /// <summary>
        /// Rewrites every external PointerRef in one project asset from one asset's root to another's.
        /// The probe consumers point at their textures (and at child widgets) through plain external
        /// pointers; a clone only helps if the consumer is moved onto it, and the path to a pointer
        /// inside a boxed interface field is not reachable with the ebx-set dotted path.
        /// Only references whose ClassGuid is the from-asset's root are rewritten; a pointer to one of
        /// its internal objects is counted as skipped (it needs an object-level map).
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
            Boot.Am.ModifyEbx(entry.Name, ebx);
            Projects.Save(project, projectPath);
            return new JObj().Set("ok", true).Set("project", projectPath).Set("asset", entry.Name)
                .Set("from", fromEntry.Name).Set("from_file_guid", fromObj.FileGuid.ToString())
                .Set("to", toEntry.Name).Set("to_file_guid", toObj.FileGuid.ToString())
                .Set("to_root_guid", toObj.RootInstanceGuid.ToString())
                .Set("pointers_replaced", replaced).Set("pointers_skipped_other_class", skipped)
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
            string bundlesCsv, bool texture, bool zeroMeta, bool registerFont)
        {
            destination = Norm(destination);
            if (!destination.StartsWith("mu/research/", StringComparison.OrdinalIgnoreCase))
                throw new HarnessException("clone destination must be a new asset under mu/research/");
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
            if (!resName.StartsWith("mu/research/", StringComparison.OrdinalIgnoreCase))
                throw new HarnessException("the clone's resource must be a new name under mu/research/, not " + resName);
            if (Boot.Am.GetResEntry(resName) != null) throw new HarnessException("resource name already exists: " + resName);
            int[] given = BundleIds(bundlesCsv);

            ulong newRid = Ulid("MuPackagingProbe/res/" + resName);
            if (newRid == 0 || Boot.Am.GetResEntry(newRid) != null)
                throw new HarnessException("derived resource id collides: 0x" + newRid.ToString("X16"));
            byte[] payload = ReadRes(srcRes);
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
                .Set("chunk_bytes", isTexture ? (object)chunkBytes.Length : "")
                .Set("chunk_sha256", isTexture ? Sha256(chunkBytes) : "")
                .Set("bundle_ids", ebxBundles).Set("bundle_names", BundleNames(ebxBundles))
                .Set("resource_bundle_ids", given ?? Membership(res))
                .Set("resource_refs_rewritten", resRefs)
                .Set("self_pointers_rewritten", selfRefs)
                .Set("font_registered", fontsRegistered > 0)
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
            EbxAsset clone;
            using (var buffer = new MemoryStream())
            {
                using (var writer = EbxBaseWriter.CreateProjectWriter(buffer, EbxWriteFlags.IncludeTransient, true))
                    writer.WriteAsset(original);
                buffer.Position = 0;
                bool riff = buffer.Length >= 4 && Encoding.ASCII.GetString(buffer.GetBuffer(), 0, 4) == "RIFF";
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
            Boot.Am.ModifyEbx(entry.Name, ebx);
            Projects.Save(project, projectPath);
            var d = new EbxDumper();
            return new JObj().Set("ok", true).Set("project", projectPath).Set("asset", entry.Name).Set("path", path)
                .Set("field_type", fieldType.Name).Set("old", d.Dump(oldVal, path)).Set("new", d.Dump(newVal, path))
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
                }
                object oldVal, newVal; Type fieldType;
                EbxPath.Set(ebx.RootObject, parts[1], parts[2], out oldVal, out newVal, out fieldType);
                if (fieldType == typeof(FrostySdk.Ebx.PointerRef)) ebx.Update();
                Boot.Am.ModifyEbx(entry.Name, ebx);
                if (edits.Count < 500)
                    edits.Add(new JObj().Set("asset", entry.Name).Set("path", parts[1]).Set("field_type", fieldType.Name)
                        .Set("old", d.Dump(oldVal, parts[1])).Set("new", d.Dump(newVal, parts[1])));
            }
            Projects.Save(project, projectPath);
            return new JObj().Set("ok", true).Set("project", projectPath).Set("ops", n)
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
                // Explicit research pointer replacement; normal field editing keeps its old semantics.
                if (t == typeof(FrostySdk.Ebx.PointerRef) && value.StartsWith("asset:", StringComparison.Ordinal))
                {
                    var targetName = value.Substring(6);
                    if (!targetName.StartsWith("mu/research/", StringComparison.OrdinalIgnoreCase))
                        throw new HarnessException("pointer replacement target must be under mu/research/");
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
    /// Duplicates one shipped player-head folder into a new asset, the way MMC Editor's Duplication
    /// plugin does (MOD_REVERSE_ENGINEERING §5, CYBERFACE_TIER_T_PLAN §2.5). The plugin's own
    /// Duplicate Face item is a menu command that opens a WPF window (DuplicateFaceWindow), so this
    /// repeats what it drives: duplicate every ebx in the head folder through
    /// DuplicationTool.DuplicateAsset (which dispatches to the per-type extension — MeshExtension,
    /// TextureExtension, ... — and calls AddToBRT for each copy), copy any resource those did not
    /// cover with DuplicateRes, point the copies' name strings and external pointers at the new
    /// names, and run the plugin's UpdateSBDTextures so the duplicated mesh's shader block uses the
    /// duplicated textures. The two shipped cyberfaces (PC_MODS/CYBERFACES) are the reference for
    /// the contents: mesh ebx and MeshSet res, _color/_normal/_tipcolor/_rootcolor textures, strand
    /// hair ebx, and the merged playerhead_brt res.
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

        static object toolReceiver;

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
            List<ResAssetEntry> srcRes, dstRes;
            Scan(folder, dest, out srcEbx, out dstEbx, out srcRes, out dstRes);
            if (dstEbx.Count + dstRes.Count > 0)
                throw new HarnessException("destination already exists: " + dest + " (" + (dstEbx.Count + dstRes.Count) + " entries)");
            if (srcEbx.Count == 0) throw new HarnessException("source face has no ebx assets: " + folder);

            var map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            var duplicated = new List<EbxAssetEntry>();
            var oldToNew = new Dictionary<Guid, Guid>();
            var fileMap = new Dictionary<Guid, EbxAssetEntry>();
            // Every name the folder's own resources start with: the head name, and any accessory
            // whose own name carries a different number (abanikandaIsrael_22742_…). Each maps to
            // the new head name for the string rewrite, so a reference to an accessory follows it.
            var headPrefixes = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { baseName };
            foreach (var entry in srcEbx)
            {
                string prefix;
                var target = dest + "/" + newBase + Suffix(entry.Name, folder, baseName, out prefix);
                headPrefixes.Add(prefix);
                var oldFileGuid = Boot.Am.GetEbx(entry, false).FileGuid;
                var added = DuplicateEbx(entry, target);
                map[entry.Name] = added.Name ?? target;
                duplicated.Add(added);
                oldToNew[entry.Guid] = added.Guid;
                fileMap[oldFileGuid] = added;
            }

            // Resources: the per-type extension copies the ones its asset owns (MeshSet, Texture and
            // their chunks); anything the destination still lacks is copied explicitly.
            var haveRes = new HashSet<string>(dstRes.Select(e => e.Name), StringComparer.OrdinalIgnoreCase);
            foreach (var e in ResChildren(dest)) haveRes.Add(e.Name);
            int resCopied = 0;
            foreach (var entry in srcRes)
            {
                string prefix;
                var target = dest + "/" + newBase + Suffix(entry.Name, folder, baseName, out prefix);
                headPrefixes.Add(prefix);
                if (haveRes.Contains(target)) continue;
                Console.Error.WriteLine("harness: duplicate-face res " + entry.Name + " -> " + target);
                DuplicateRes(entry, target);
                haveRes.Add(target);
                resCopied++;
            }

            // References: full asset names first, then the folder, then the bare head name, so a
            // path keeps its own suffix instead of gaining the old one after the new folder. The
            // copies' external ebx pointers are repointed through the FileGuid map for the same
            // reason (a name rewrite cannot reach a file GUID).
            var pairs = new List<KeyValuePair<string, string>>();
            foreach (var kv in map) pairs.Add(new KeyValuePair<string, string>(kv.Key, kv.Value));
            pairs.Sort((a, b) => b.Key.Length.CompareTo(a.Key.Length));
            pairs.Add(new KeyValuePair<string, string>(folder, dest));
            foreach (var headName in headPrefixes.OrderByDescending(p => p.Length))
                pairs.Add(new KeyValuePair<string, string>(headName, newBase));
            var rewriter = new StringReferences(pairs, fileMap);
            foreach (var added in duplicated)
            {
                var asset = Boot.Am.GetEbx(added, false);
                var before = rewriter.Count;
                rewriter.Rewrite(asset);
                if (rewriter.Count == before) continue;
                asset.Update();
                Boot.Am.ModifyEbx(added.Name, asset);
            }

            var oldMesh = Boot.Am.GetEbxEntry(folder + "/" + baseName + "_mesh");
            var newMesh = Boot.Am.GetEbxEntry(dest + "/" + newBase + "_mesh");
            if (oldMesh == null || newMesh == null)
                throw new HarnessException("no mesh asset after duplication (" + dest + "/" + newBase + "_mesh); a player head's mesh must be <name>_mesh");
            // DuplicationTool.DuplicateAsset already called AddToBRT(newMesh, oldMesh) for this copy
            // (its IL does it for every duplicate on this profile); if the merged table does not come
            // back modified, make the call directly so the face still joins playerhead_brt.
            var brt = Boot.Am.GetResEntry("content/common/logic/bundlereftables/playerhead_brt");
            if (brt != null && !brt.IsModified) ToolCall("AddToBRT", newMesh, oldMesh);
            var brtUpdated = brt != null && brt.IsModified;

            string sbdNote = null;
            bool sbd = false;
            try { sbd = UpdateSbd(duplicated, oldToNew, out sbdNote); }
            catch (Exception ex) { sbdNote = "UpdateSBDTextures not run: " + ex.GetBaseException().Message; }

            Projects.Save(project, projectPath);

            var resources = new List<object>();
            foreach (var e in EbxChildren(dest)) resources.Add(new JObj().Set("type", e.Type).Set("name", e.Name));
            foreach (var e in ResChildren(dest)) resources.Add(new JObj().Set("type", e.Type).Set("name", e.Name));

            var r = new JObj().Set("ok", true)
                .Set("source", folder).Set("new_asset", newBase).Set("folder", dest)
                .Set("resources", resources).Set("resource_count", resources.Count)
                .Set("brt_updated", brtUpdated).Set("sbd_updated", sbd)
                .Set("references_rewritten", rewriter.Count).Set("resources_copied", resCopied)
                .Set("project", projectPath).Set("modified_assets", Boot.Am.GetModifiedCount());
            if (sbdNote != null) r.Set("sbd_note", sbdNote);
            return r;
        }

        // ---- duplication

        /// <summary>
        /// DuplicationTool.DuplicateAsset(entry, newPath, newType) is the editor's own duplicate.
        /// Read from its IL (2026-11-13): it builds the extension table, dispatches to the
        /// DuplicateAssetExtension whose AssetType is a superclass of the entry's type (the "null"
        /// base extension otherwise), calls that extension's DuplicateAsset(entry, newPath,
        /// createNew: newType != null, newType), and then, on this profile, calls
        /// AddToBRT(newEntry, entry) so the copy joins its bundle ref table. newType is null: a name
        /// duplicate keeps the source's own type. It returns a bool and logs its own failures, so
        /// the duplicate is looked up afterwards and its absence is an error.
        /// </summary>
        static EbxAssetEntry DuplicateEbx(EbxAssetEntry entry, string target)
        {
            Console.Error.WriteLine("harness: duplicate-face " + entry.Name + " -> " + target);
            ToolCall("DuplicateAsset", entry, target, null);
            var added = Boot.Am.GetEbxEntry(target);
            if (added == null)
                throw new HarnessException("duplicating " + entry.Name + " failed (DuplicationTool.DuplicateAsset logged why above)");
            return added;
        }

        /// <summary>
        /// DuplicationTool.DuplicateRes(entry, name, ResourceType). The third parameter is the
        /// uint-backed ResourceType enum, so the entry's own ResType is converted through the
        /// method's declared parameter type instead of being passed as a bare uint.
        /// </summary>
        static void DuplicateRes(ResAssetEntry entry, string target)
        {
            var tool = Plugins.FindType("DuplicationPlugin", "DuplicationTool");
            var m = Plugins.Method(tool, "DuplicateRes", 3);
            var resType = m.GetParameters()[2].ParameterType;
            ToolCall("DuplicateRes", entry, target, Enum.ToObject(resType, entry.ResType));
        }

        static object ToolCall(string name, params object[] args)
        {
            var tool = Plugins.FindType("DuplicationPlugin", "DuplicationTool");
            var m = Plugins.Method(tool, name, args.Length);
            if (m.IsStatic) return Plugins.Invoke(m, null, args);
            if (toolReceiver == null) toolReceiver = Plugins.Make(tool);
            return Plugins.Invoke(m, toolReceiver, args);
        }

        /// <summary>
        /// DuplicatePlayerFaceMenuExtension.UpdateSBDTextures, the plugin's own post-duplicate fix-up
        /// (read from its IL): for each duplicated mesh it walks the linked ShaderBlockDepot and
        /// repoints every parameter's partitionGuid/instanceGuid from the old asset to the new one,
        /// through the old-to-new asset Guid map. It takes its collection's element type from the
        /// method signature, so the list is built with that type; when no duplicate is one of them
        /// the note says so and the duplicated resources stand as they are.
        /// </summary>
        static bool UpdateSbd(List<EbxAssetEntry> duplicated, Dictionary<Guid, Guid> oldToNew, out string note)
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
            foreach (var e in duplicated) if (meshType.IsInstanceOfType(e)) meshes.Add(e);
            if (meshes.Count == 0)
            {
                note = "the AssetManager did not hand out a " + meshType.Name + " for the duplicate; the duplicated resources were kept as they are";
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

        static bool IsChild(string name, string folder)
        {
            if (name == null) return false;
            if (!name.StartsWith(folder + "/", StringComparison.OrdinalIgnoreCase)) return false;
            return name.IndexOf('/', folder.Length + 1) < 0;
        }

        static List<EbxAssetEntry> EbxChildren(string folder)
        {
            var list = new List<EbxAssetEntry>();
            foreach (var e in Boot.Am.EnumerateEbx("", false, false, true, ""))
                if (IsChild(e.Name, folder)) list.Add(e);
            return list;
        }

        static List<ResAssetEntry> ResChildren(string folder)
        {
            var list = new List<ResAssetEntry>();
            foreach (var e in Boot.Am.EnumerateRes(0, false, ""))
                if (IsChild(e.Name, folder)) list.Add(e);
            return list;
        }

        /// <summary>One ebx pass and one res pass collect the source folder and check the destination.</summary>
        static void Scan(string folder, string dest, out List<EbxAssetEntry> srcEbx, out List<EbxAssetEntry> dstEbx,
            out List<ResAssetEntry> srcRes, out List<ResAssetEntry> dstRes)
        {
            srcEbx = new List<EbxAssetEntry>(); dstEbx = new List<EbxAssetEntry>();
            srcRes = new List<ResAssetEntry>(); dstRes = new List<ResAssetEntry>();
            foreach (var e in Boot.Am.EnumerateEbx("", false, false, true, ""))
            {
                if (IsChild(e.Name, folder)) srcEbx.Add(e);
                else if (IsChild(e.Name, dest)) dstEbx.Add(e);
            }
            foreach (var e in Boot.Am.EnumerateRes(0, false, ""))
            {
                if (IsChild(e.Name, folder)) srcRes.Add(e);
                else if (IsChild(e.Name, dest)) dstRes.Add(e);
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
        static string Suffix(string name, string folder, string baseName, out string prefix)
        {
            var leaf = name.Substring(folder.Length + 1);
            var head = HeadLetters.Match(baseName);
            var parts = HeadLeaf.Match(leaf);
            if (!head.Success
                || !parts.Success
                || !string.Equals(parts.Groups[1].Value, head.Groups[1].Value, StringComparison.OrdinalIgnoreCase))
                throw new HarnessException("asset " + name + " does not start with the head's name " + baseName
                    + " or its letters with an adjacent number; this head layout is not supported");
            prefix = parts.Groups[1].Value + parts.Groups[2].Value;
            return parts.Groups[3].Value;
        }
    }

    /// <summary>
    /// Rewrites what a duplicated ebx carries that names its source: asset-name strings (CString
    /// and string properties, ResourceRef names) from the old names to the new ones, in place, and
    /// external PointerRefs whose file GUID is an old asset's, onto the duplicate's file GUID and
    /// root instance GUID. Full asset names are replaced before the folder and the bare head name,
    /// so a path keeps its own suffix.
    /// </summary>
    class StringReferences
    {
        readonly List<KeyValuePair<string, string>> pairs;
        readonly Dictionary<Guid, EbxAssetEntry> fileMap;
        readonly HashSet<object> seen = new HashSet<object>(new RefEq());
        int count;
        const int MaxDepth = 32;

        class RefEq : IEqualityComparer<object>
        {
            public new bool Equals(object a, object b) { return ReferenceEquals(a, b); }
            public int GetHashCode(object o) { return RuntimeHelpers.GetHashCode(o); }
        }

        internal StringReferences(List<KeyValuePair<string, string>> pairs, Dictionary<Guid, EbxAssetEntry> fileMap)
        {
            this.pairs = pairs;
            this.fileMap = fileMap;
        }

        internal int Count { get { return count; } }

        internal int Rewrite(EbxAsset asset) { Walk(asset.RootObject, 0); return count; }

        static bool Leafish(Type t)
        {
            return t.IsPrimitive || t.IsEnum || t == typeof(string) || t == typeof(Guid) || t == typeof(decimal) || t.Name == "CString";
        }

        void Walk(object o, int depth)
        {
            if (o == null || depth > MaxDepth) return;
            var t = o.GetType();
            if (Leafish(t)) return;
            if (!t.IsValueType && !seen.Add(o)) return;
            var list = o as IList;
            if (list != null)
            {
                for (int i = 0; i < list.Count; i++)
                {
                    var replacement = Changed(list[i]);
                    if (replacement != null) list[i] = replacement;
                    else Walk(list[i], depth + 1);
                }
                return;
            }
            foreach (var p in EbxReflect.Fields(t))
            {
                if (!p.CanRead || p.GetIndexParameters().Length > 0) continue;
                object v;
                try { v = p.GetValue(o, null); } catch { continue; }
                var replacement = Changed(v);
                if (replacement != null) { if (p.CanWrite) { try { p.SetValue(o, replacement, null); } catch { } } continue; }
                if (v == null) continue;
                var vt = v.GetType();
                if (vt.IsValueType && !Leafish(vt))
                {
                    int before = count;
                    Walk(v, depth + 1);
                    if (count != before && p.CanWrite) { try { p.SetValue(o, v, null); } catch { } }
                    continue;
                }
                Walk(v, depth + 1);
            }
        }

        /// <summary>The rewritten value, or null when the value is not a name string or is unchanged.</summary>
        object Changed(object v)
        {
            if (v == null) return null;
            var t = v.GetType();
            if (t == typeof(string))
            {
                var s = (string)v;
                var r = RewriteText(s);
                return string.Equals(r, s, StringComparison.Ordinal) ? null : (object)r;
            }
            if (t.Name == "CString")
            {
                var s = v.ToString();
                var r = RewriteText(s);
                return string.Equals(r, s, StringComparison.Ordinal) ? null : Activator.CreateInstance(t, r);
            }
            if (t.Name == "PointerRef")
            {
                var pr = (FrostySdk.Ebx.PointerRef)v;
                if (pr.Type.ToString() != "External") return null;
                EbxAssetEntry target;
                if (!fileMap.TryGetValue(pr.External.FileGuid, out target)) return null;
                var asset = Boot.Am.GetEbx(target, false);
                if (pr.External.ClassGuid != asset.RootInstanceGuid) return null;   // exported subobjects are not mapped
                count++;
                return new FrostySdk.Ebx.PointerRef(new EbxImportReference { FileGuid = asset.FileGuid, ClassGuid = asset.RootInstanceGuid });
            }
            if (t.Name == "ResourceRef")
            {
                var p = t.GetProperty("Name", BindingFlags.Public | BindingFlags.Instance);
                if (p == null || p.PropertyType != typeof(string) || !p.CanRead || !p.CanWrite) return null;
                var s = (string)p.GetValue(v, null);
                if (s == null) return null;
                var r = RewriteText(s);
                if (string.Equals(r, s, StringComparison.Ordinal)) return null;
                p.SetValue(v, r, null);
                return v;
            }
            return null;
        }

        string RewriteText(string s)
        {
            if (string.IsNullOrEmpty(s)) return s;
            var r = s;
            foreach (var p in pairs)
            {
                if (p.Key.Length == 0) continue;
                r = Replace(r, p.Key, p.Value);
            }
            if (!string.Equals(r, s, StringComparison.Ordinal)) count++;
            return r;
        }

        static string Replace(string text, string oldValue, string newValue)
        {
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
}
