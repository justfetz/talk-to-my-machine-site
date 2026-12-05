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
python build_page.py                # rewrites the generated parts of ../../index.html and ../../results.json
python build_page.py --check        # fails if the page is out of date with the code
```
