---
title: Finding the patched function in two stripped binaries
date: 2026-12-10
summary: When a vendor ships a security fix without details, diffing the old and new binary shows where the fix is. This post covers how cfgdiff matches functions with no symbols at all, and how it was tuned against ground truth to 99.85% precision.
tags: [reverse engineering, binary diffing, patch analysis, C++]
---

A vendor publishes version 1.1 with "security improvements" and nothing else. You have the old
and the new binary, both stripped. Somewhere in a few thousand functions is the fix, and the fix
shows what the vulnerability was.

That is the job of a binary differ. BinDiff and Diaphora do it well inside IDA or Ghidra.
[cfgdiff](https://github.com/aitanibadova-commits/cfgdiff) is my standalone take: one command, no
disassembler database, built on my own [x64dis](https://github.com/aitanibadova-commits/x64dis)
for decoding and CFG recovery.

## Why byte comparison fails

Change one line in one function and recompile, and most of the binary's bytes still change:

- functions after the edit move to new addresses;
- every `call` and RIP-relative `lea` into them gets a new displacement;
- the compiler may allocate registers differently.

A byte diff reports almost everything as changed. Matching has to work on features that do not
depend on where the linker put things.

## Features that survive recompilation

For every function, cfgdiff computes:

| Feature | Idea |
|---|---|
| **Exact hash** | The instruction text with every address replaced by *what it points to*: a block number inside the function, a callee or import name, or a string literal. Identical code hashes identically anywhere in the file. |
| **Shape hash** | The same, but registers reduced to their size and immediates dropped, so a different register allocation still matches |
| **MD index** | A graph signature (Dullien & Rolles): each CFG edge contributes 1/√(BFS level + weighted degrees of its ends). Similar graphs get close values. |
| **Prime signature** | The product of one prime per mnemonic, the same for reordered code |
| **References** | String literals, called imports, distinctive constants |
| **Mnemonic 3-grams** | Weighted Jaccard similarity over instruction sequences |
| **Call graph** | Callers and callees inside the program |

## Matching as a cascade

The order of evidence matters more than any single feature. cfgdiff matches in rounds, from the
most to the least reliable. **Each round only accepts pairs that are unambiguous at that point:**

1. Symbol names, if present (skipped with `--no-names`).
2. Identical code: the exact hash is unique on both sides.
3. Identical shape and MD index.
4. Unique sets of string references, then prime signature with CFG size, then imports and
   constants.
5. Call-graph propagation: the callers and callees of matched pairs are compared *with each other
   only*.
6. Global similarity for whatever is left.

Uniqueness is the key rule. If two functions in the new binary have the same hash (small getters
often do), the hash says nothing and the pair waits for a later round, where its neighbours may
separate them.

## Measuring instead of guessing

Tuning thresholds without ground truth gives you thresholds that look good on the examples you
happened to try. So the benchmark uses a real project:

1. Build two official Lua releases with GCC at `-O2`.
2. Keep an unstripped copy of each, and strip the other.
3. Diff the stripped pair with `--no-names`.
4. Score every reported pair against the symbols of the unstripped builds. Stripping does not
   move code, so the addresses line up exactly.

[`tools/eval_lua.sh`](https://github.com/aitanibadova-commits/cfgdiff/blob/main/tools/eval_lua.sh)
does all of this, and CI fails if 5.4.6 → 5.4.7 drops below 99% precision or 98% recall.

The first version did noticeably worse than that. The errors fell into patterns, and each pattern
became a rule.

**Look-alike functions.** Lua has several small string-building functions with nearly the same
code. Similarity alone paired them with each other's counterparts. The fix was a **call-graph
consistency** term: how many of the two functions' already-matched neighbours map to each other.
A wrong pair has neighbours that disagree.

**Local best is not global best.** During propagation, a callee's best candidate among the
neighbours can be a mediocre match overall. cfgdiff now also requires the pair to be the **global
best among free functions of similar size**, and its raw feature similarity alone has to clear a
floor (0.38). The second check stops a pair from being accepted on graph evidence alone.

**GCC clones.** `-O2` produces `parse_header.isra.0` and `foo.part.0`, and the clone may exist in
one build but not the other. When names are available, the base name without the suffix is a
match key. When scoring, clones count as the same function.

**PLT stubs.** These tiny trampolines look alike and are not interesting. They are excluded from
matching, and calls through them are named by their import instead.

The results after tuning:

| Old → new (stripped) | Precision | Recall |
|---|---:|---:|
| Lua 5.4.6 → 5.4.7 | **99.85%** | **99.41%** |
| Lua 5.4.6 → 5.4.7, Windows PE built with MinGW | 99.63% | 99.75% |
| Lua 5.4.4 → 5.4.6 | 99.70% | 99.12% |
| Lua 5.4.0 → 5.4.6, two years of changes | 98.25% | 93.89% |
| Same source, `-O2` → `-O3` | 96.50% | 80.91% |

The single "error" in the first row is real. That release renamed `luaD_tryfuncTM` to `tryfuncTM`,
and cfgdiff matched the renamed function. Changing the optimization level is the hard case:
inlining changes which functions exist at all. cfgdiff then reports fewer pairs instead of
guessing, which is why precision holds and recall drops.

## The payoff: reading the fix

The repository includes a toy server whose v1 copies an HTTP header into a 32-byte buffer without
a length check. In v2 that is fixed, a timeout constant changes, and one function is replaced by
another. Both builds are stripped. cfgdiff output:

```
matched 7 functions: 5 identical, 2 changed; 1 only in primary, 1 only in secondary

  sim    conf  primary          secondary        matched by
  0.540  0.90  0x1500 sub_1500  0x1420 sub_1420  string references
  0.695  0.77  0x1160 sub_1160  0x1140 sub_1140  call graph (callers)

--- sub_1500
+++ sub_1420
      call strcspn@plt
      mov r12, rax
+     mov eax, 0xffffffff
+     cmp r12, 0x1f
+     jbe block4
```

The changed function was paired through the `"Connection: keep-alive"` string it references. The
diff shows the new check: a length above 31 makes the function return -1. That is the
vulnerability, found without symbols or source, in about a second.

The instruction diff is an LCS over normalized instruction text, laid out in BFS block order.
Code that only moved between blocks does not show up as changed, so the three added lines stand
out instead of drowning in address noise.

## Takeaways

- **Ground truth first.** A benchmark that scores every decision turned tuning from opinion into
  engineering. Every rule above came from a specific class of errors it showed.
- **Prefer "no answer" to a wrong answer.** An analyst can investigate an unmatched function. A
  confident wrong match is worse: it hides the real change.
- **The same idea works across formats.** Once x64dis could load PE files, the Windows benchmark
  needed no changes to the matcher.
