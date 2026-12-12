"""Compare the enabled PyO3 engine with P0 artifacts and the Python fallback."""
import argparse
import hashlib
import json
import platform
import random
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

from mathbank import question_duplicates as d
from mathbank.paths import PROJECT_ROOT
from native.crates.python_bridge.parity import source_digest
from native.validation.baseline import LAB, REVISION, write_json
from native.validation.measure import measure, require


def corpus():
    rng = random.Random(31116)
    parts = [
        "任意 正数", "且至多一个", "α≤β", "甲\u200b 乙", "① (iv) （10）", "１２．０",
        r"\leqslant \geqslant \dfrac {3}{x}", r"\ne \neq \leftarrow \left( \right)",
        r"\text{abc} \% 5%", r"\begin{choices}\item[1] A. $x$\item {y}\end{choices}",
        r"\begin{choices*}\item \begin{list}\item 1\end{list}\item B. ⑩\end{choices*}",
        r"\begin{choices}\item 3", '![示意](<a b> "hi")', '<img src="a.png">',
        "正数\n非正", "e\u0301", "单调递减", "存在", "", "x y", "x+1", "甲\t乙",
    ]
    for i in range(500):
        prefix = "<!-- MathBank source attribution:\n来源\n-->\n\n" if i % 4 == 0 else ""
        text = prefix + "".join(rng.choices(parts, k=rng.randrange(1, 10)))
        yield d.QuestionDuplicateInput(
            text, rng.choice(parts), str(i % 3), ("A", "")[:i % 3],
            ("b",) if i % 2 else (), ("c",) if i % 5 else (),
        )


def verify_extra(engine):
    items = list(corpus())
    actual = d.build_question_fingerprints(items)
    with patch.object(d, "_native", None):
        expected = d.build_question_fingerprints(items)
    for i, (left, right) in enumerate(zip(actual, expected, strict=True)):
        diff = [k for k, v in left.to_dict().items() if v != right.to_dict()[k]]
        require(not diff, f"corpus {i}: {diff}")
    for i, fp in enumerate(actual):
        other = actual[i-1] if i % 2 else replace(fp, visible_image_signatures=("a",))
        result = d.compare_question_fingerprints(fp, other)
        with patch.object(d, "_native", None):
            require(d.compare_question_fingerprints(fp, other) == result, f"comparison {i}")
    for n in [0, 1, 2, 65535, 65536, 2**64-1]:
        weights = {"π": n, "α": 1, "2": n}
        require(engine.simhash(weights) == d.compute_simhash_128(weights), "weight")
    for fp in actual[:50]:
        require(tuple(engine.fragments(fp.canonical_text)) == fp.text_bands, "fragments")
    crowded = [
        replace(fp, bands=(i % 4,) * 8, text_bands=(f"{i % 3:016x}",) * 8)
        for i, fp in enumerate(actual[:30])
    ]
    crowded.extend(crowded[:3])
    for maximum, cap in [(2, 1), (10, 3), (32, 12)]:
        limits = dict(max_bucket_size=maximum, max_candidates_per_item=cap)
        with patch.object(d, "_native", None):
            reference = d.find_batch_duplicate_groups(crowded, **limits)
        require(d.find_batch_duplicate_groups(crowded, **limits) == reference, "recall limits")
    pixels = bytes(range(256))
    require(engine.pixels(8,8,pixels) == hashlib.sha256(b"8x8:RGBA:" + pixels).hexdigest(), "pixels")
    return len(actual)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline")
    parser.add_argument("--samples", type=int, default=20)
    args = parser.parse_args()
    root = (LAB / args.baseline).resolve()
    require(root.parent == LAB.resolve() and root.name.startswith("p0-"), "invalid run")
    require(json.loads((root / "source.json").read_bytes())["revision"] == REVISION, "revision")
    engine = d._native
    require(engine is not None, "build extension and enable MATHBANK_RUST_DUPLICATES=1")
    golden = json.loads((root / "duplicates.json").read_bytes())
    items = [d.QuestionDuplicateInput.from_mapping(x) for x in golden["inputs"]]
    fps = d.build_question_fingerprints(items)
    require([fp.to_dict() for fp in fps] == golden["fingerprints"], "fingerprints")
    for i, q in enumerate(fps):
        actual = [asdict(r) for r in d.rank_duplicate_candidates(q, fps)]
        require(json.loads(json.dumps(actual)) == golden["rankings"][i], f"rank {i}")
    result = d.find_batch_duplicate_groups(fps)
    require(json.loads(json.dumps(asdict(result))) == golden["batch"], "batch")
    extra = verify_extra(engine)
    metrics = {}
    for label, operation in [
        ("fingerprints", lambda: [d.build_question_fingerprint(q) for q in items]),
        ("batch", lambda: d.find_batch_duplicate_groups(fps)),
    ]:
        with patch.object(d, "_native", None):
            original, reference = measure(args.samples, operation)
        accelerated, actual = measure(args.samples, operation)
        require(reference == actual, label)
        speedup = {k: round(original[k] / accelerated[k], 3) for k in ("p50", "p95")}
        metrics[label] = dict(python_ms=original, rust_ms=accelerated, speedup=speedup)
        print(label, speedup, flush=True)
    filename = f"p2-{platform.system()}-{platform.machine()}.json"
    write_json(LAB / filename, dict(
        revision=REVISION,
        source_sha256=source_digest(PROJECT_ROOT / "native"),
        extension_sha256=hashlib.sha256(Path(engine.__file__).read_bytes()).hexdigest(),
        golden=len(items),
        extra=extra,
        metrics=metrics,
    ))
    print(filename)


if __name__ == "__main__":
    main()
