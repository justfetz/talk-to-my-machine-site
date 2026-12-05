// LoadPlanner.cs: how many MSF fit on a truck? Row patterns and a CP-SAT integer program.
//
// NOT COMPILED IN CI, AND NEVER COMPILED OR RUN. The session that wrote this file had no
// .NET SDK, and NuGet was unreachable. It mirrors LoadPlanner.java and load_planner.py line
// for line, but nothing here has been checked by a compiler; treat it as a reading copy until
// someone runs it.
//
// Build with the Google.OrTools NuGet package (the Python run used 9.15.6755):
//   dotnet run -- ../example_trailer.csv ../example_inventory.csv
//   dotnet run -- --no-solve      (patterns and greedy only)
//
// Everything is an integer: inches, pounds and square feet. Every value in the example files
// is a synthetic assumption, not a plant's data or a legal limit.

using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Google.OrTools.Sat;

public static class LoadPlanner
{
    public record Trailer(int Length, int Width, int Height, int Payload, int Zones, int MaxZoneSharePct, int Clearance)
    {
        public int StackLimit => Height - Clearance;            // the door less the forklift clearance
    }

    public record Sku(string Name, string Label, int Length, int Width, int Height, int Sheets, int LbPerMsf,
                      int PalletLb, bool Turnable, bool BaseOk, bool TopOk, int Available)
    {
        public int Sqft => Sheets * Length * Width / 144;
        public int Weight => Sqft * LbPerMsf / 1000 + PalletLb;
        public (int Across, int Depth) Footprint(bool turned) => turned ? (Length, Width) : (Width, Length);
        public bool FitsOn(int across, int depth) =>
            (Width <= across && Length <= depth) || (Turnable && Length <= across && Width <= depth);
        public bool[] Orientations() => Turnable && Length != Width ? new[] { false, true } : new[] { false };
    }

    /// <summary>One unit on the floor, optionally with a second on top (Top = -1 for none).</summary>
    public record Column(int Base, bool Turned, int Top, int Across, int Depth, int Height);

    /// <summary>A row: a multiset of columns standing across the trailer.</summary>
    public record Pattern(int[] Columns, int[] Counts, int Across, int Depth, int Sqft, int Weight);

    // [page:patterns]
    public static List<Column> EnumerateColumns(Trailer t, List<Sku> skus)
    {
        var cols = new List<Column>();
        for (int b = 0; b < skus.Count; b++)
        {
            Sku bse = skus[b];
            foreach (bool turned in bse.Orientations())
            {
                var (across, depth) = bse.Footprint(turned);
                if (across > t.Width || bse.Height > t.StackLimit) continue;
                cols.Add(new Column(b, turned, -1, across, depth, bse.Height));
                if (!bse.BaseOk) continue;                       // nothing may ride on this unit
                for (int k = 0; k < skus.Count; k++)
                {
                    Sku top = skus[k];
                    if (top.TopOk                                    // may be stacked
                        && bse.Height + top.Height <= t.StackLimit   // fits the door
                        && top.Weight <= bse.Weight                  // never heavier on top
                        && top.FitsOn(across, depth))                // no overhang
                        cols.Add(new Column(b, turned, k, across, depth, bse.Height + top.Height));
                }
            }
        }
        return cols;
    }

    static long rowsMultisets, rowsOrdered;

    /// <summary>Multisets of columns in non-decreasing index order; keep the shallowest row per unit mix.</summary>
    public static List<Pattern> EnumeratePatterns(Trailer t, List<Sku> skus, List<Column> cols)
    {
        var best = new Dictionary<string, int>();
        var patterns = new List<Pattern>();
        Extend(0, t.Width, new List<int>(), skus, cols, best, patterns);
        return patterns;
    }

    static void Extend(int start, int widthLeft, List<int> chosen, List<Sku> skus, List<Column> cols,
                       Dictionary<string, int> best, List<Pattern> patterns)
    {
        for (int i = start; i < cols.Count; i++)
        {
            if (cols[i].Across > widthLeft) continue;
            chosen.Add(i);
            Pattern p = MakePattern(chosen, skus, cols);
            rowsMultisets++;
            rowsOrdered += Arrangements(chosen);
            string key = string.Join(",", p.Counts);
            if (!best.TryGetValue(key, out int at))
            {
                best[key] = patterns.Count;
                patterns.Add(p);
            }
            else if (p.Depth < patterns[at].Depth)
            {
                patterns[at] = p;                                // same units in less depth dominates
            }
            Extend(i, widthLeft - cols[i].Across, chosen, skus, cols, best, patterns);
            chosen.RemoveAt(chosen.Count - 1);
        }
    }
    // [/page:patterns]

    static Pattern MakePattern(List<int> chosen, List<Sku> skus, List<Column> cols)
    {
        var counts = new int[skus.Count];
        int across = 0, depth = 0;
        foreach (int i in chosen)
        {
            Column c = cols[i];
            counts[c.Base]++;
            if (c.Top >= 0) counts[c.Top]++;
            across += c.Across;
            depth = Math.Max(depth, c.Depth);
        }
        int sqft = 0, weight = 0;
        for (int s = 0; s < skus.Count; s++)
        {
            sqft += counts[s] * skus[s].Sqft;
            weight += counts[s] * skus[s].Weight;
        }
        return new Pattern(chosen.ToArray(), counts, across, depth, sqft, weight);
    }

    static long Arrangements(List<int> chosen)
    {
        long n = Factorial(chosen.Count);
        foreach (var g in chosen.GroupBy(i => i)) n /= Factorial(g.Count());
        return n;
    }

    static long Factorial(int k) { long f = 1; for (int i = 2; i <= k; i++) f *= i; return f; }

    /// <summary>Densest rows first (square feet per inch of floor, compared exactly), each while it fits.</summary>
    public static int[] Greedy(Trailer t, List<Sku> skus, List<Pattern> patterns)
    {
        var order = Enumerable.Range(0, patterns.Count).ToArray();
        Array.Sort(order, (i, j) =>
        {
            Pattern a = patterns[i], b = patterns[j];
            int c = ((long)b.Sqft * a.Depth).CompareTo((long)a.Sqft * b.Depth);
            return c != 0 ? c : i.CompareTo(j);
        });
        var use = new int[patterns.Count];
        int lengthLeft = t.Length, weightLeft = t.Payload;
        int[] left = skus.Select(s => s.Available).ToArray();
        foreach (int i in order)
        {
            Pattern p = patterns[i];
            while (p.Depth <= lengthLeft && p.Weight <= weightLeft && Fits(p.Counts, left))
            {
                use[i]++;
                lengthLeft -= p.Depth;
                weightLeft -= p.Weight;
                for (int s = 0; s < left.Length; s++) left[s] -= p.Counts[s];
            }
        }
        return use;
    }

    static bool Fits(int[] need, int[] left)
    {
        for (int s = 0; s < need.Length; s++) if (need[s] > left[s]) return false;
        return true;
    }

    public record Solution(string Status, long Sqft, long Bound, long[,] Use);

    // [page:model]
    /// <summary>x[p, z] = rows of pattern p in zone z. Maximize square feet.</summary>
    public static Solution Solve(Trailer t, List<Sku> skus, List<Pattern> patterns, bool balanced)
    {
        int zones = balanced ? t.Zones : 1;
        int zoneLen = t.Length / zones;
        int n = patterns.Count;
        var model = new CpModel();
        var x = new IntVar[n * zones];                           // index p * zones + z
        long[] depth = new long[x.Length], weight = new long[x.Length], sqft = new long[x.Length];
        for (int p = 0; p < n; p++)
        {
            Pattern pat = patterns[p];
            int most = zoneLen / pat.Depth;                      // rows of p that fit in one zone
            for (int s = 0; s < skus.Count; s++)
                if (pat.Counts[s] > 0) most = Math.Min(most, skus[s].Available / pat.Counts[s]);
            for (int z = 0; z < zones; z++)
            {
                int k = p * zones + z;
                x[k] = model.NewIntVar(0, most, $"x_{p}_{z}");
                depth[k] = pat.Depth; weight[k] = pat.Weight; sqft[k] = pat.Sqft;
            }
        }
        for (int z = 0; z < zones; z++)                          // rows in each zone fit its length
        {
            var inZone = new long[x.Length];
            for (int p = 0; p < n; p++) inZone[p * zones + z] = depth[p * zones + z];
            model.Add(LinearExpr.WeightedSum(x, inZone) <= zoneLen);
        }
        model.Add(LinearExpr.WeightedSum(x, weight) <= t.Payload);   // payload
        for (int s = 0; s < skus.Count; s++)                     // no more units than the dock holds
        {
            var units = new long[x.Length];
            for (int p = 0; p < n; p++)
                for (int z = 0; z < zones; z++) units[p * zones + z] = patterns[p].Counts[s];
            model.Add(LinearExpr.WeightedSum(x, units) <= skus[s].Available);
        }
        if (balanced)                                            // 100 * zone weight <= share * total
        {
            for (int z = 0; z < zones; z++)
            {
                var c = new long[x.Length];
                for (int k = 0; k < x.Length; k++)
                    c[k] = (k % zones == z ? 100 * weight[k] : 0) - (long)t.MaxZoneSharePct * weight[k];
                model.Add(LinearExpr.WeightedSum(x, c) <= 0);
            }
        }
        model.Maximize(LinearExpr.WeightedSum(x, sqft));

        var solver = new CpSolver();
        solver.StringParameters = "num_workers:1 max_deterministic_time:30";   // work units, not seconds
        CpSolverStatus status = solver.Solve(model);
    // [/page:model]
        if (status != CpSolverStatus.Optimal && status != CpSolverStatus.Feasible)
            throw new InvalidOperationException($"no load found: {status}");
        var use = new long[n, zones];
        for (int p = 0; p < n; p++)
            for (int z = 0; z < zones; z++) use[p, z] = solver.Value(x[p * zones + z]);
        return new Solution(status.ToString(), (long)Math.Round(solver.ObjectiveValue),
                            (long)Math.Round(solver.BestObjectiveBound), use);
    }

    static Trailer ReadTrailer(string path)
    {
        var v = new Dictionary<string, int>();
        foreach (string line in File.ReadAllLines(path).Skip(1))
        {
            if (string.IsNullOrWhiteSpace(line)) continue;
            string[] f = line.Split(',', 3);
            v[f[0]] = int.Parse(f[1].Trim());
        }
        return new Trailer(v["length_in"], v["width_in"], v["door_height_in"], v["payload_lb"],
                           v["zones"], v["max_zone_share_pct"], v["clearance_in"]);
    }

    static List<Sku> ReadSkus(string path) =>
        File.ReadAllLines(path).Skip(1).Where(l => !string.IsNullOrWhiteSpace(l)).Select(l =>
        {
            string[] f = l.Split(',');
            return new Sku(f[0], f[1], int.Parse(f[2]), int.Parse(f[3]), int.Parse(f[4]), int.Parse(f[5]),
                           int.Parse(f[6]), int.Parse(f[7]), f[8] == "1", f[9] == "1", f[10] == "1", int.Parse(f[11]));
        }).ToList();

    public static void Main(string[] args)
    {
        var a = args.ToList();
        bool noSolve = a.Remove("--no-solve");
        Trailer t = ReadTrailer(a.Count > 0 ? a[0] : "../example_trailer.csv");
        List<Sku> skus = ReadSkus(a.Count > 1 ? a[1] : "../example_inventory.csv");
        List<Column> cols = EnumerateColumns(t, skus);
        List<Pattern> patterns = EnumeratePatterns(t, skus, cols);
        int[] g = Greedy(t, skus, patterns);
        long greedySqft = 0;
        for (int p = 0; p < g.Length; p++) greedySqft += (long)g[p] * patterns[p].Sqft;
        Console.WriteLine($"columns {cols.Count}");
        Console.WriteLine($"row multisets {rowsMultisets}, ordered rows {rowsOrdered}");
        Console.WriteLine($"patterns {patterns.Count}");
        Console.WriteLine($"greedy sqft {greedySqft}");
        if (noSolve) return;
        Solution best = Solve(t, skus, patterns, false);
        Solution bal = Solve(t, skus, patterns, true);
        Console.WriteLine($"optimal sqft {best.Sqft} ({best.Status}, bound {best.Bound})");
        Console.WriteLine($"balanced sqft {bal.Sqft} ({bal.Status}, bound {bal.Bound})");
    }
}
