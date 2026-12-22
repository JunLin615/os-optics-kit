// Optional Windows .NET Framework worker for the Kit's standalone job protocol.
// Compile against the user's own licensed installation. No assemblies are redistributed.
using System;
using System.Collections;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using ZOSAPI;
using ZOSAPI.Editors.MFE;
using ZOSAPI.SystemData;
using Map = System.Collections.Generic.Dictionary<string, object>;

static class StandaloneReli
{
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer();

    static string Digest(byte[] bytes)
    {
        using (var hash = SHA256.Create())
            return BitConverter.ToString(hash.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant();
    }

    static void Save(string name, object record)
    {
        using (var file = new FileStream(name, FileMode.CreateNew, FileAccess.Write))
        using (var writer = new StreamWriter(file, new UTF8Encoding(false)))
            writer.WriteLine(Json.Serialize(record));
    }

    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            Thread.CurrentThread.CurrentCulture = CultureInfo.InvariantCulture;
            var home = Environment.GetEnvironmentVariable("OS_OPTICS_ZOS_DIR");
            if (String.IsNullOrEmpty(home) || !Path.IsPathRooted(home) || Path.GetPathRoot(home).Length < 3)
                throw new ArgumentException("Set OS_OPTICS_ZOS_DIR to the full trusted installation directory.");
            home = Path.GetFullPath(home);
            AppDomain.CurrentDomain.AssemblyResolve += delegate(object sender, ResolveEventArgs e) {
                var name = new AssemblyName(e.Name).Name;
                if (name != "ZOSAPI" && name != "ZOSAPI_Interfaces") return null;
                return Assembly.LoadFrom(Path.Combine(home, name + ".dll"));
            };
            var bytes = File.ReadAllBytes("request.json");
            if (args.Length != 1 || Digest(bytes) != args[0])
                throw new InvalidDataException("Staged request changed.");
            var request = Json.Deserialize<Map>(Encoding.UTF8.GetString(bytes));
            bool probe = request.ContainsKey("probe_only") && (bool)request["probe_only"];
            string model = probe ? null : (string)request["model"];
            if (!probe && model != "model.zmx")
                throw new InvalidDataException("This example needs a staged text ZMX file.");
            var files = (Map)request["files"];
            if (Digest(File.ReadAllBytes(Assembly.GetExecutingAssembly().Location)) != (string)files["adapter.exe"]
                    || (!probe && Digest(File.ReadAllBytes(model)) != (string)files[model]))
                throw new InvalidDataException("Staged job input changed.");
            Run(request, model);
            return 0;
        }
        catch (Exception e)
        {
            Console.Error.WriteLine(e.GetType().Name + " " + e.Message);
            return 4;
        }
    }

    static void Run(Map request, string model)
    {
        Console.Error.WriteLine("Opening standalone application");
        var app = new ZOSAPI_Connection().CreateNewApplication();
        if (app == null) throw new InvalidOperationException("No new standalone application.");
        var mode = app.Mode.ToString();
        if (mode != "Server" && mode != "Standalone")
            throw new InvalidOperationException("Expected a standalone application.");
        object probe = null, result = null;
        try
        {
            var version = Convert.ToString(app.OpticStudioVersion, CultureInfo.InvariantCulture);
            bool licensed = app.IsValidLicenseForAPI;
            probe = new { mode, version, licensed };
            if (model != null || !licensed) Save("probe.json", probe);
            if (!licensed || String.IsNullOrWhiteSpace(version))
                throw new InvalidOperationException("A valid API license and build are required.");
            if (model != null)
            {
                if ((string)request["version"] != version) throw new InvalidOperationException("Build mismatch.");
                Console.Error.WriteLine("Loading the staged optical system");
                var system = app.PrimarySystem;
                system.New(false);
                var path = Path.GetFullPath(model);
                if (!system.LoadFile(path, false) || String.IsNullOrEmpty(system.SystemFile)
                        || !String.Equals(path, Path.GetFullPath(system.SystemFile), StringComparison.OrdinalIgnoreCase))
                    throw new InvalidOperationException("The staged model did not load.");
                Check(system);
                result = Measure(system, (Map)request["settings"], path);
                Check(system);
            }
        }
        finally
        {
            Console.Error.WriteLine("Closing standalone application");
            app.CloseApplication();
        }
        // Only a completed standalone session can leave a successful result.
        if (model == null) Save("probe.json", probe);
        else Save("readback.json", result);
    }

    static void Check(IOpticalSystem system)
    {
        var message = system.GetCurrentStatus();
        if (!String.IsNullOrWhiteSpace(message)) throw new InvalidOperationException(message);
    }

    static int Positive(Map settings, string key)
    {
        if (!(settings[key] is int) || (int)settings[key] < 1)
            throw new ArgumentException(key + " must be a positive integer.");
        return (int)settings[key];
    }

    // A positive out-of-range WLEN index can silently reuse the last wavelength.
    // Check the active row count and the requested row in a single-configuration
    // sequential text export, then ask the running solver for the wavelength.
    static double DeclaredWave(string model, int index, int fields)
    {
        int count = 0;
        double um = 0;
        foreach (var raw in File.ReadLines(model))
        {
            var cells = raw.Split((char[])null, StringSplitOptions.RemoveEmptyEntries);
            if (cells.Length == 0) continue;
            if (cells[0] == "FTYP")
            {
                if (count != 0 || cells.Length < 5 || cells[1] != "0" || Int32.Parse(cells[3]) != fields)
                    throw new InvalidDataException("Expected one angular field table matching the active system.");
                count = Int32.Parse(cells[4]);
            }
            if (cells[0] == "MNUM" && (cells.Length < 2 || cells[1] != "1"))
                throw new InvalidDataException("Export a single configuration.");
            if (cells[0] == "WAVM" && cells.Length >= 3 && Int32.Parse(cells[1]) == index)
            {
                if (um != 0) throw new InvalidDataException("Duplicate wavelength row.");
                um = Double.Parse(cells[2], NumberStyles.Float, CultureInfo.InvariantCulture);
                if (!(um > 0) || Double.IsInfinity(um))
                    throw new InvalidDataException("Invalid wavelength.");
            }
        }
        if (index > count || um == 0)
            throw new InvalidDataException("Missing or out-of-range wavelength row.");
        return Math.Round(um * 1000, 9);
    }

    static object Measure(IOpticalSystem system, Map expected, string model)
    {
        Console.Error.WriteLine("Reading angular fields and wavelength");
        var fields = system.SystemData.Fields;
        if (system.Mode != SystemType.Sequential || fields.GetFieldType() != FieldType.Angle)
            throw new InvalidOperationException("This worker requires sequential, angular fields.");
        int wi = Positive(expected, "wave_index"), fi = Positive(expected, "field_index");
        int sample = Positive(expected, "sampling_requested");
        int fieldCount = fields.NumberOfFields;
        if (fi > fieldCount) throw new ArgumentException("Missing field.");
        var field = fields.GetField(fi);
        if (field == null || !field.IsActive) throw new ArgumentException("Inactive field.");
        double declared = DeclaredWave(model, wi, fieldCount);
        // WLEN uses the second integer column. Never request the zero / implicit wavelength.
        double nm = Math.Round(system.MFE.GetOperandValue(MeritOperandType.WLEN, 0, wi, 0, 0, 0, 0, 0, 0) * 1000, 9);
        if (nm != declared) throw new InvalidOperationException("The active wavelength differs from the staged model.");
        var observed = new {
            wave_index = wi, wavelength_nm = nm,
            field_index = field.FieldNumber, field_xy_deg = new [] { field.X, field.Y },
            sampling_requested = sample
        };
        var xy = (IList)expected["field_xy_deg"];
        if (expected.Count != 5 || xy.Count != 2 || field.FieldNumber != fi
                || nm != Convert.ToDouble(expected["wavelength_nm"])
                || field.X != Convert.ToDouble(xy[0]) || field.Y != Convert.ToDouble(xy[1]))
        {
            Save("readback.json", new { settings = observed, reason = "SETTINGS_MISMATCH" });
            throw new InvalidOperationException("Readback differs from the requested conditions.");
        }
        Console.Error.WriteLine("Measuring one RELI operand");
        double value = system.MFE.GetOperandValue(MeritOperandType.RELI, sample, wi, fi, 0, 0, 0, 0, 0);
        if (Double.IsNaN(value) || Double.IsInfinity(value) || value < 0)
            throw new InvalidOperationException("Invalid RELI result.");
        return new { settings = observed, wavelength_source = "WLEN", model_source = "FTYP/WAVM",
            values = new { RELI = value, unit = "1", zero_reported = value == 0, sampling_actual = (int?)null } };
    }
}
