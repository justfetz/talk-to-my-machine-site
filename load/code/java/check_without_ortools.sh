#!/usr/bin/env bash
# Compile LoadPlanner.java against stand-in classes for the few OR-Tools types it names, then run
# the parts that need no solver (columns, patterns, greedy). This checks the Java against
# load_planner.py without OR-Tools installed. The stand-ins throw if called, so it proves nothing
# about the solve or about the real OR-Tools API: build against ortools-java for that.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/src/com/google/ortools/sat" "$tmp/out"
U='{ throw new UnsupportedOperationException("stand-in, not OR-Tools"); }'
S="$tmp/src/com/google/ortools"
echo "package com.google.ortools; public final class Loader { public static void loadNativeLibraries() $U }" > "$S/Loader.java"
echo "package com.google.ortools.sat; public interface LinearArgument {}" > "$S/sat/LinearArgument.java"
echo "package com.google.ortools.sat; public class IntVar implements LinearArgument {}" > "$S/sat/IntVar.java"
echo "package com.google.ortools.sat; public class Constraint {}" > "$S/sat/Constraint.java"
echo "package com.google.ortools.sat; public class LinearExpr implements LinearArgument { public static LinearExpr weightedSum(LinearArgument[] e, long[] c) $U }" > "$S/sat/LinearExpr.java"
echo "package com.google.ortools.sat; public enum CpSolverStatus { UNKNOWN, MODEL_INVALID, FEASIBLE, INFEASIBLE, OPTIMAL }" > "$S/sat/CpSolverStatus.java"
echo "package com.google.ortools.sat; public final class SatParameters { public static final class Builder { public Builder setNumWorkers(int n) $U public Builder setMaxDeterministicTime(double d) $U } }" > "$S/sat/SatParameters.java"
echo "package com.google.ortools.sat; public class CpModel { public IntVar newIntVar(long lb, long ub, String n) $U public Constraint addLessOrEqual(LinearArgument e, long v) $U public void maximize(LinearArgument e) $U }" > "$S/sat/CpModel.java"
echo "package com.google.ortools.sat; public class CpSolver { public SatParameters.Builder getParameters() $U public CpSolverStatus solve(CpModel m) $U public long value(LinearArgument e) $U public double objectiveValue() $U public double bestObjectiveBound() $U }" > "$S/sat/CpSolver.java"
javac -d "$tmp/out" $(find "$tmp/src" -name '*.java')
javac -Xlint:all -cp "$tmp/out" -d "$tmp/out" "$here/LoadPlanner.java"
cd "$here" && java -cp "$tmp/out" LoadPlanner --no-solve ../example_trailer.csv ../example_inventory.csv
