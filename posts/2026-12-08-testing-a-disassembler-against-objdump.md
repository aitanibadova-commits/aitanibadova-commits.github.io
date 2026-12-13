---
title: Testing a disassembler against objdump, 8.6 million instructions at a time
date: 2026-12-08
summary: How x64dis reached 99.995% agreement with GNU objdump. Differential testing found the bugs that unit tests missed, and the hard parts of x86-64 are not the ones you expect.
tags: [x86-64, reverse engineering, testing, C++]
---

[x64dis](https://github.com/aitanibadova-commits/x64dis) is an x86-64 disassembler and control-flow graph
builder that I wrote from scratch in C++20. It handles legacy, SSE, VEX, EVEX (AVX-512) and AMD XOP
encodings. The question with any disassembler is simple: *how do you know it is right?* The x86
manuals run to thousands of pages, and every hand-written test only covers the cases you already
thought of.

My answer was to stop writing expected outputs by hand and compare against a reference instead.

## The differential test

GNU objdump has decoded x86 for decades and is used by everyone. It is not perfect, but where
x64dis and objdump disagree, one of them is wrong, and usually it is the new one.

[`tools/compare_objdump.py`](https://github.com/aitanibadova-commits/x64dis/blob/main/tools/compare_objdump.py)
works like this:

1. Run `objdump -d -M intel -w` on the `.text` section and parse every line into an address, the
   raw bytes and the instruction text. Lines objdump itself marks `(bad)` are skipped.
2. Feed the same addresses and bytes to x64dis in batch mode (one process reading a pipe).
3. Compare three things separately: **length**, **mnemonic** and **full operand text**, after
   normalizing spellings that differ but mean the same thing. For example, objdump prints
   negative displacements as 64-bit unsigned values, writes broadcasts as `dword bcst [m]` rather
   than `dword ptr [m]{1to16}`, and spells out the implicit operands of string instructions.

Splitting the comparison is what makes it useful. A wrong **length** is a decoder bug that breaks
everything after it. A wrong **mnemonic** is a table bug. A wrong **operand** is usually a
formatting problem. Each kind of failure points to a different file.

The corpus was picked to be hostile:

| Binary | Why |
|---|---|
| `bash`, `ls`, `python3`, `libc` | ordinary compiler output, lots of it |
| `libstdc++` | C++ idioms, exception tables |
| `libcrypto` | AES-NI, SHA extensions, PCLMULQDQ and AMD XOP in hand-written assembly |
| `libavcodec`, `libx265`, `libdav1d` | dense hand-written AVX2 and AVX-512 |

In total that is **8,616,650 instructions**. The final numbers:

| Length | Mnemonic | Full text |
|---:|---:|---:|
| 99.9994% | 99.9993% | 99.995% |

The remaining ~50 differences are data tables sitting inside `.text`, which objdump decodes as
APX/REX2 or invalid encodings. Neither tool is "right" about bytes that were never meant to run.

## What the test found

The first runs were humbling. Some of the bugs were ones I would never have written a unit test
for, because I did not know the rule existed.

**Mandatory prefixes are not prefixes.** `66`, `F3` and `F2` in front of an `0F` opcode often
select a *different instruction* instead of changing operand size or adding `rep`:

```
0f 10 /r      movups
66 0f 10 /r   movupd
f3 0f 10 /r   movss
f2 0f 10 /r   movsd
f3 0f b8 /r   popcnt     (not "rep jmpe")
f3 0f bc /r   tzcnt      (not "rep bsf")
```

Each of those prefixes has to be consumed by the opcode lookup and not printed.

**EVEX compressed displacement.** In AVX-512 an 8-bit displacement is scaled by the access size
(`disp8*N`). N depends on the vector length, on whether the instruction broadcasts a single
element (`{1to16}`), and on the operand shape: full vector, half, quarter, scalar or tuple. My first
version used the vector length only, which was correct for most instructions and wrong for the
interesting ones. The fix was to declare the tuple type of every entry in the VEX/EVEX table
instead of trying to work it out.

**Rounding hides in the vector-length bits.** With `EVEX.b=1` and a register operand, the `L'L`
bits are the rounding mode (`{rn-sae}`, `{rz-sae}`), not the vector length. One sentence in the
manual, thousands of wrong lines in `libdav1d`.

**`r12` and `r13` are special in addressing.** `rm=100` means a SIB byte follows, so `[r12]`
needs a SIB byte. `mod=00 rm=101` means RIP-relative, so `[r13]` needs an explicit zero
displacement. Both only show up when REX.B is set, so the low register numbers look fine in tests.

**Predicates live in the mnemonic.** objdump prints `vcmpneq_oqpd` and `pclmulhqlqdq`, folding
the immediate into the name. That is cosmetic, but matching it made the full-text column useful
instead of noisy.

## Robustness, not only accuracy

A disassembler for reverse engineering reads hostile input by definition, so two more tests run
in CI under AddressSanitizer and UBSan:

- **Every truncation:** for long instructions, the decoder is given each prefix of the bytes in an
  exact-size heap buffer. Reading one byte too far is caught by ASan immediately.
- **Random bytes:** 200,000 random strings must decode to `1 ≤ length ≤ input` without crashing.

Neither test checks *what* is decoded. They check that nothing breaks while decoding it.

## What I would do the same way again

- **Compare against a reference as early as possible.** I wrote the comparison script before the
  EVEX decoder, and every new encoding family started at 0% agreement and climbed. That is a much
  better feedback loop than reading the manual and hoping.
- **Make the table declarative.** About 500 VEX/EVEX entries live in one table with map, prefix,
  `W`, ModRM constraints, operand shapes and element size. When objdump disagreed, the fix was
  almost always one table row, not new code.
- **Measure, then claim.** The README states the numbers and the corpus, and the script reproduces
  them. "Supports AVX-512" means little; "99.995% agreement with objdump on 8.6M instructions
  including libdav1d" can be checked.

x64dis is now the decoder under [x64emu](https://github.com/aitanibadova-commits/x64emu) (an
emulator for untrusted code) and [cfgdiff](https://github.com/aitanibadova-commits/cfgdiff) (binary
diffing). Those projects found a few more edge cases, which is the other benefit of using your own
tools.
