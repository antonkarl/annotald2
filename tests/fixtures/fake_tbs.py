"""Stands in for `tbs check-server` in the tests: flags every NP-SBJ that is
the first daughter of a tree's first node, as check "first-sbj"."""
import json
import sys

sys.path.insert(0, sys.argv[1])
from annotald2.psd import parse  # noqa: E402

assert sys.argv[2] == "check-server"
for line in sys.stdin:
    req = json.loads(line)
    if "psd" not in req:  # settings_for: as a Treebank Studio too old to answer it
        print(json.dumps({"error": "KeyError: 'psd'"}), flush=True)
        continue
    hits = []
    i = -1
    for i, t in enumerate(parse(req["psd"])):
        first = t.children[0]
        if first.children and first.children[0].label == "NP-SBJ":
            hits.append({"check": req["checks"][0][0], "tree": i, "path": [0, 0]})
    print(json.dumps({"hits": hits, "errors": {}, "trees": i + 1}), flush=True)
