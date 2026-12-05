// LoadPlanner.java: how many MSF fit on a truck? Row patterns and a CP-SAT integer program.
//
// NOT COMPILED IN CI, AND NOT RUN AGAINST OR-TOOLS. Maven Central was unreachable from the
// session that wrote this file. The pattern enumeration and the greedy baseline were compiled
// with javac 21 against stand-in classes for the OR-Tools API and run with --no-solve: they
// print the same column, pattern and greedy figures as load_planner.py. The CP-SAT part has
// not been compiled against the real library or run, so its objective is unchecked.
//
// Build with OR-Tools from Maven Central (com.google.ortools:ortools-java, the Python run
// used 9.15.6755), then:
//   java -cp ortools-java.jar:ortools-<platform>.jar:. LoadPlanner ../example_trailer.csv ../example_inventory.csv
//   java ... LoadPlanner --no-solve      (patterns and greedy only; needs no native library)
//
// Everything is an integer: inches, pounds and square feet. Every value in the example files
// is a synthetic assumption, not a plant's data or a legal limit.

import com.google.ortools.Loader;
import com.google.ortools.sat.CpModel;
import com.google.ortools.sat.CpSolver;
import com.google.ortools.sat.CpSolverStatus;
import com.google.ortools.sat.IntVar;
import com.google.ortools.sat.LinearExpr;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

public final class LoadPlanner {

    record Trailer(int length, int width, int height, int payload, int zones, int maxZoneSharePct, int clearance) {
        int stackLimit() { return height - clearance; }   // the door less the forklift clearance
    }

    record Sku(String name, String label, int length, int width, int height, int sheets, int lbPerMsf,
               int palletLb, boolean turnable, boolean baseOk, boolean topOk, int available) {
        int sqft() { return sheets * length * width / 144; }
        int weight() { return sqft() * lbPerMsf / 1000 + palletLb; }
        int[] footprint(boolean turned) { return turned ? new int[] {length, width} : new int[] {width, length}; }
        boolean fitsOn(int across, int depth) {
            return (width <= across && length <= depth) || (turnable && length <= across && width <= depth);
        }
        List<Boolean> orientations() {
            return turnable && length != width ? List.of(false, true) : List.of(false);
        }
    }

    /** One unit on the floor, optionally with a second on top (top = -1 for none). */
    record Column(int base, boolean turned, int top, int across, int depth, int height) {}

    /** A row: a multiset of columns standing across the trailer. */
    record Pattern(int[] columns, int[] counts, int across, int depth, int sqft, int weight) {}

    // [page:patterns]
    static List<Column> enumerateColumns(Trailer t, List<Sku> skus) {
        List<Column> cols = new ArrayList<>();
        for (int b = 0; b < skus.size(); b++) {
            Sku base = skus.get(b);
            for (boolean turned : base.orientations()) {
                int[] f = base.footprint(turned);
                int across = f[0], depth = f[1];
                if (across > t.width() || base.height() > t.stackLimit()) continue;
                cols.add(new Column(b, turned, -1, across, depth, base.height()));
                if (!base.baseOk()) continue;               // nothing may ride on this unit
                for (int k = 0; k < skus.size(); k++) {
                    Sku top = skus.get(k);
                    if (top.topOk()                                       // may be stacked
                            && base.height() + top.height() <= t.stackLimit() // fits the door
                            && top.weight() <= base.weight()              // never heavier on top
                            && top.fitsOn(across, depth)) {               // no overhang
                        cols.add(new Column(b, turned, k, across, depth, base.height() + top.height()));
                    }
                }
            }
        }
        return cols;
    }

    static long rowsMultisets, rowsOrdered;

    /** Multisets of columns in non-decreasing index order; keep the shallowest row per unit mix. */
    static List<Pattern> enumeratePatterns(Trailer t, List<Sku> skus, List<Column> cols) {
        Map<String, Integer> best = new HashMap<>();
        List<Pattern> patterns = new ArrayList<>();
        extend(0, t.width(), new ArrayList<>(), skus, cols, best, patterns);
        return patterns;
    }

    static void extend(int start, int widthLeft, List<Integer> chosen, List<Sku> skus, List<Column> cols,
                       Map<String, Integer> best, List<Pattern> patterns) {
        for (int i = start; i < cols.size(); i++) {
            if (cols.get(i).across() > widthLeft) continue;
            chosen.add(i);
            Pattern p = makePattern(chosen, skus, cols);
            rowsMultisets++;
            rowsOrdered += arrangements(chosen);
            String key = Arrays.toString(p.counts());
            Integer at = best.get(key);
            if (at == null) {
                best.put(key, patterns.size());
                patterns.add(p);
            } else if (p.depth() < patterns.get(at).depth()) {
                patterns.set(at, p);                        // same units in less depth dominates
            }
            extend(i, widthLeft - cols.get(i).across(), chosen, skus, cols, best, patterns);
            chosen.remove(chosen.size() - 1);
        }
    }
    // [/page:patterns]

    static Pattern makePattern(List<Integer> chosen, List<Sku> skus, List<Column> cols) {
        int[] counts = new int[skus.size()];
        int across = 0, depth = 0;
        for (int i : chosen) {
            Column c = cols.get(i);
            counts[c.base()]++;
            if (c.top() >= 0) counts[c.top()]++;
            across += c.across();
            depth = Math.max(depth, c.depth());
        }
        int sqft = 0, weight = 0;
        for (int s = 0; s < skus.size(); s++) {
            sqft += counts[s] * skus.get(s).sqft();
            weight += counts[s] * skus.get(s).weight();
        }
        return new Pattern(chosen.stream().mapToInt(Integer::intValue).toArray(), counts, across, depth, sqft, weight);
    }

    static long arrangements(List<Integer> chosen) {
        long n = factorial(chosen.size());
        Map<Integer, Integer> m = new LinkedHashMap<>();
        for (int i : chosen) m.merge(i, 1, Integer::sum);
        for (int k : m.values()) n /= factorial(k);
        return n;
    }

    static long factorial(int k) { long f = 1; for (int i = 2; i <= k; i++) f *= i; return f; }

    /** Densest rows first (square feet per inch of floor, compared exactly), each while it fits. */
    static int[] greedy(Trailer t, List<Sku> skus, List<Pattern> patterns) {
        Integer[] order = new Integer[patterns.size()];
        for (int i = 0; i < order.length; i++) order[i] = i;
        Arrays.sort(order, (i, j) -> {
            Pattern a = patterns.get(i), b = patterns.get(j);
            int c = Long.compare((long) b.sqft() * a.depth(), (long) a.sqft() * b.depth());
            return c != 0 ? c : Integer.compare(i, j);
        });
        int[] use = new int[patterns.size()];
        int lengthLeft = t.length(), weightLeft = t.payload();
        int[] left = skus.stream().mapToInt(Sku::available).toArray();
        for (int i : order) {
            Pattern p = patterns.get(i);
            while (p.depth() <= lengthLeft && p.weight() <= weightLeft && fits(p.counts(), left)) {
                use[i]++;
                lengthLeft -= p.depth();
                weightLeft -= p.weight();
                for (int s = 0; s < left.length; s++) left[s] -= p.counts()[s];
            }
        }
        return use;
    }

    static boolean fits(int[] need, int[] left) {
        for (int s = 0; s < need.length; s++) if (need[s] > left[s]) return false;
        return true;
    }

    record Solution(String status, long sqft, long bound, long[][] use) {}

    // [page:model]
    /** x[p][z] = rows of pattern p in zone z. Maximize square feet. */
    static Solution solve(Trailer t, List<Sku> skus, List<Pattern> patterns, boolean balanced) {
        int zones = balanced ? t.zones() : 1;
        int zoneLen = t.length() / zones;
        int n = patterns.size();
        CpModel model = new CpModel();
        IntVar[] x = new IntVar[n * zones];                 // index p * zones + z
        long[] depth = new long[x.length], weight = new long[x.length], sqft = new long[x.length];
        for (int p = 0; p < n; p++) {
            Pattern pat = patterns.get(p);
            int most = zoneLen / pat.depth();               // rows of p that fit in one zone
            for (int s = 0; s < skus.size(); s++)
                if (pat.counts()[s] > 0) most = Math.min(most, skus.get(s).available() / pat.counts()[s]);
            for (int z = 0; z < zones; z++) {
                int k = p * zones + z;
                x[k] = model.newIntVar(0, most, "x_" + p + "_" + z);
                depth[k] = pat.depth(); weight[k] = pat.weight(); sqft[k] = pat.sqft();
            }
        }
        for (int z = 0; z < zones; z++) {                   // rows in each zone fit its length
            long[] inZone = new long[x.length];
            for (int p = 0; p < n; p++) inZone[p * zones + z] = depth[p * zones + z];
            model.addLessOrEqual(LinearExpr.weightedSum(x, inZone), zoneLen);
        }
        model.addLessOrEqual(LinearExpr.weightedSum(x, weight), t.payload());   // payload
        for (int s = 0; s < skus.size(); s++) {             // no more units than the dock holds
            long[] units = new long[x.length];
            for (int p = 0; p < n; p++)
                for (int z = 0; z < zones; z++) units[p * zones + z] = patterns.get(p).counts()[s];
            model.addLessOrEqual(LinearExpr.weightedSum(x, units), skus.get(s).available());
        }
        if (balanced) {                                     // 100 * zone weight <= share * total
            for (int z = 0; z < zones; z++) {
                long[] c = new long[x.length];
                for (int k = 0; k < x.length; k++)
                    c[k] = (k % zones == z ? 100 * weight[k] : 0) - (long) t.maxZoneSharePct() * weight[k];
                model.addLessOrEqual(LinearExpr.weightedSum(x, c), 0);
            }
        }
        model.maximize(LinearExpr.weightedSum(x, sqft));

        CpSolver solver = new CpSolver();
        solver.getParameters().setNumWorkers(1).setMaxDeterministicTime(30.0); // work units, not seconds
        CpSolverStatus status = solver.solve(model);
    // [/page:model]
        if (status != CpSolverStatus.OPTIMAL && status != CpSolverStatus.FEASIBLE)
            throw new IllegalStateException("no load found: " + status);
        long[][] use = new long[n][zones];
        for (int p = 0; p < n; p++)
            for (int z = 0; z < zones; z++) use[p][z] = solver.value(x[p * zones + z]);
        return new Solution(status.toString(), Math.round(solver.objectiveValue()),
                Math.round(solver.bestObjectiveBound()), use);
    }

    static Trailer readTrailer(Path path) throws IOException {
        Map<String, Integer> v = new HashMap<>();
        List<String> lines = Files.readAllLines(path);
        for (String line : lines.subList(1, lines.size())) {
            if (line.isBlank()) continue;
            String[] f = line.split(",", 3);
            v.put(f[0], Integer.parseInt(f[1].trim()));
        }
        return new Trailer(v.get("length_in"), v.get("width_in"), v.get("door_height_in"),
                v.get("payload_lb"), v.get("zones"), v.get("max_zone_share_pct"), v.get("clearance_in"));
    }

    static List<Sku> readSkus(Path path) throws IOException {
        List<Sku> skus = new ArrayList<>();
        List<String> lines = Files.readAllLines(path);
        for (String line : lines.subList(1, lines.size())) {
            if (line.isBlank()) continue;
            String[] f = line.split(",");
            skus.add(new Sku(f[0], f[1], Integer.parseInt(f[2]), Integer.parseInt(f[3]), Integer.parseInt(f[4]),
                    Integer.parseInt(f[5]), Integer.parseInt(f[6]), Integer.parseInt(f[7]),
                    f[8].equals("1"), f[9].equals("1"), f[10].equals("1"), Integer.parseInt(f[11])));
        }
        return skus;
    }

    public static void main(String[] args) throws IOException {
        List<String> a = new ArrayList<>(Arrays.asList(args));
        boolean noSolve = a.remove("--no-solve");
        Trailer t = readTrailer(Path.of(a.size() > 0 ? a.get(0) : "../example_trailer.csv"));
        List<Sku> skus = readSkus(Path.of(a.size() > 1 ? a.get(1) : "../example_inventory.csv"));
        List<Column> cols = enumerateColumns(t, skus);
        List<Pattern> patterns = enumeratePatterns(t, skus, cols);
        int[] g = greedy(t, skus, patterns);
        long greedySqft = 0;
        for (int p = 0; p < g.length; p++) greedySqft += (long) g[p] * patterns.get(p).sqft();
        System.out.println("columns " + cols.size());
        System.out.println("row multisets " + rowsMultisets + ", ordered rows " + rowsOrdered);
        System.out.println("patterns " + patterns.size());
        System.out.println("greedy sqft " + greedySqft);
        if (noSolve) return;
        Loader.loadNativeLibraries();
        Solution best = solve(t, skus, patterns, false);
        Solution bal = solve(t, skus, patterns, true);
        System.out.println("optimal sqft " + best.sqft() + " (" + best.status() + ", bound " + best.bound() + ")");
        System.out.println("balanced sqft " + bal.sqft() + " (" + bal.status() + ", bound " + bal.bound() + ")");
    }
}
