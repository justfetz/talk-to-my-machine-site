# Truck load planner: code for the note in `load/index.html`

One model in three languages: enumerate row patterns for a two-level trailer, then choose how many rows of each with Google OR-Tools CP-SAT to maximize MSF. All three read `example_trailer.csv` and `example_inventory.csv`. Every value in those files is a synthetic assumption.

| Language | File | Status |
| --- | --- | --- |
| Python | `python/load_planner.py`, `python/test_load_planner.py` | Run and tested with OR-Tools 9.15.6755 |
| Java | `java/LoadPlanner.java` | Not compiled against OR-Tools: Maven Central was unreachable. Its enumeration and greedy parts were compiled against stand-in classes and match Python's output; the solve was not run |
| C# | `csharp/LoadPlanner.cs` | Never compiled or run: no .NET SDK, and NuGet was unreachable |

```bash
cd python
pip install -r requirements.txt
python -m pytest -q
python load_planner.py              # prints columns, patterns, greedy and optimal square feet
python build_page.py                # rewrites the generated parts of ../../index.html and ../../results.json (about 3 minutes)
python build_page.py --check        # fails if the page is out of date with the code

# Java (needs com.google.ortools:ortools-java on the classpath; not yet built against it)
cd ../java
javac -cp ortools-java.jar LoadPlanner.java
java -cp ortools-java.jar:ortools-<platform>.jar:. LoadPlanner ../example_trailer.csv ../example_inventory.csv
./check_without_ortools.sh          # columns, patterns and greedy only, against stand-in classes

# C# (needs the .NET SDK and the Google.OrTools NuGet package; never built)
cd ../csharp
dotnet run -- ../example_trailer.csv ../example_inventory.csv
```

The Python, Java and C# files keep their page excerpts between `[page:patterns]` and `[page:model]` comment markers; `build_page.py` copies those regions into the note, so the code on the page is the code in the files.
