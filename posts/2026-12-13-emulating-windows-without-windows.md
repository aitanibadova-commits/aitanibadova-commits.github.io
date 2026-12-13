---
title: "Emulating Windows without Windows: TEB, PEB and fake DLLs in x64emu"
date: 2026-12-13
summary: To watch a Windows executable or shellcode do its thing on Linux, the emulator has to build the process the code expects to find in memory. Here is what that takes, and the bugs that showed up on the way.
tags: [Windows internals, emulation, malware analysis, C++]
---

[x64emu](https://github.com/aitanibadova-commits/x64emu) interprets x86-64 code instruction by
instruction, so untrusted code can be watched without ever running on the CPU. On Linux targets
that is mostly a CPU model plus a system call table. Windows code is different: it almost never
makes a system call directly. It calls into DLLs, and it expects a whole process around it:

- a **TEB** at `gs:0`;
- a **PEB** with a list of loaded modules;
- DLLs with valid PE headers and export tables, because shellcode parses them by hand.

This post walks through how x64emu builds that environment on Linux, with no Windows binaries
involved.

## What Windows code expects to find

Take classic position-independent shellcode. It has no imports, so it finds `WinExec` itself:

```asm
mov rax, gs:[0x60]        ; TEB.ProcessEnvironmentBlock
mov rax, [rax + 0x18]     ; PEB.Ldr
mov rax, [rax + 0x20]     ; InMemoryOrderModuleList.Flink -> the .exe
mov rax, [rax]            ; -> ntdll.dll
mov rax, [rax]            ; -> kernel32.dll
mov rbx, [rax + 0x20]     ; DllBase
; ...then e_lfanew, the export directory at +0x88,
;    AddressOfNames, AddressOfNameOrdinals, AddressOfFunctions
```

Every load in that sequence has to land on a real structure with the right layout, and the module
order has to be right: executable, `ntdll`, `kernel32`. Getting one offset wrong means the code
walks into garbage, and the report says "fault" instead of "tried to run calc.exe".

So the loader builds, in emulated memory:

| Structure | Contents that code actually reads |
|---|---|
| **TEB** | stack base and limit, self pointer at `+0x30`, process and thread ids, TLS slots at `+0x58`, PEB pointer at `+0x60`, `LastError` at `+0x68` |
| **PEB** | `BeingDebugged = 0`, image base, `Ldr`, process parameters (image path and command line as `UNICODE_STRING`s), OS version 10.0.19045 |
| **PEB_LDR_DATA** | three circular doubly-linked lists (load order, memory order, initialization order) through `LDR_DATA_TABLE_ENTRY` records with `DllBase`, `SizeOfImage`, `FullDllName`, `BaseDllName` |
| **KUSER_SHARED_DATA** | the page at `0x7ffe0000`, which some code reads for the version or tick count |

The loader lists are rebuilt each time a DLL is "loaded", so `LoadLibraryA("ws2_32")` followed
by a PEB walk finds the new module too.

## Fake DLLs that survive inspection

The DLLs are fake but structurally real. Each one gets:

- a DOS header, `PE\0\0`, a PE32+ optional header with the image base and size;
- an **export directory sorted by name**, listing every function the emulator knows for that DLL,
  with the ANSI and wide (`A`/`W`) variants;
- a 16-byte stub per export.

The stubs are never executed. Each stub address has a **hook** in the emulator: when the
instruction pointer reaches it, the emulator runs a C++ handler instead of the guest code. The
handler reads arguments with the Win64 convention (`rcx`, `rdx`, `r8`, `r9`, then the stack
above the 32-byte shadow space). It records the call, writes the results into guest memory, sets
`rax`, and returns to the caller.

Three ways of finding an API therefore all end up at the same hooked address:

1. **The import table.** The PE loader fills the IAT with stub addresses.
2. **`GetProcAddress`.** The handler looks up or creates the stub.
3. **Parsing the export table by hand.** The table contains the same stub addresses.

That is why the same report works for a normal program and for shellcode that hides its imports.

## What the handlers do

About 250 functions are handled, in four groups:

- **Executed for real, inside the guest:** heap and virtual memory, TLS, string conversion,
  critical sections. The program has to keep running, so these must work.
- **Formatted on the host:** `printf` and friends. The guest's format string is parsed, and each
  conversion is rebuilt from validated characters before host `snprintf` sees it. A guest format
  string never reaches the host's `printf` directly, and `%n` is ignored.
- **Recorded and refused:** `CreateProcess`, `WinExec`, `URLDownloadToFileA`, `connect`,
  `RegSetValueExA`, `CreateRemoteThread`, `CreateService`. Each one fails the way it would in a
  sandbox without network access, so the code moves on to its next step and shows that too.
- **Flagged:** `IsDebuggerPresent` (answers no), `NtQueryInformationProcess` with the debug-port
  classes, `ThreadHideFromDebugger`, keyboard hooks, writes to autostart registry keys.

A raw `syscall` instruction in Windows mode is also reported, as a **direct system call**.
Malware uses this to step around user-mode API hooks, so its presence is worth a line in the
report.

## Starting a real executable

Shellcode just needs a stack and a jump. A compiled program needs its C runtime started first,
and the MinGW CRT does a surprising amount before `main`:

1. **TLS callbacks** run before the entry point, with `(image base, DLL_PROCESS_ATTACH, NULL)`.
2. The entry point calls `__getmainargs`, then **`_initterm`** with an array of constructor
   function pointers.
3. `main` runs, and its return value becomes the exit status through `exit`.

Steps 1 and 2 mean *host* code (a hook handler) has to call *guest* functions and get control
back afterwards. x64emu does this with a callback chain:

- The handler pushes a return address that points at a private trampoline, plus shadow space, and
  jumps to the first function.
- When that function returns, the trampoline hook starts the next function in the list.
- After the last one, control returns to whoever called `_initterm`.

The same mechanism runs the TLS callbacks and then the entry point. The final return lands on an
exit stub that ends the process with the value in `rax`.

## Bugs worth remembering

**The FILE objects were read-only.** MinGW's `__iob_func` returns a pointer to the `stdin`,
`stdout` and `stderr` structures, and the CRT *writes* to them during start-up. I had put them
on the same page as the trampolines, which is mapped read-execute. The emulator correctly
reported a write to non-writable memory, 539 instructions in. They now live on their own RW page.

**The exit status was always 0.** When the last callback in a chain finished, the chain restored
a saved `rax`, which is right for `_initterm` (it returns `void`) and wrong for the entry point,
whose return value *is* the exit status. A test with shellcode that computes its exit code from
the PEB's `BeingDebugged` byte caught it.

**x87 appeared where nothing should need it.** MinGW's own `printf` implementation
(`__mingw_printf`) formats floating point with the x87 FPU, which x64emu does not model. The CRT
also runs `fninit` at start-up. I made the x87 control instructions no-ops, and built the test
programs with `-D__USE_MINGW_ANSI_STDIO=0` so that `printf` resolves to the hooked `msvcrt`
version. Code built with MSVC uses SSE for floating point and avoids the problem entirely.

## Does it hold up?

The test suite builds three samples with MinGW-w64 and runs them on every push:

- a hello world, which checks CRT start-up, `printf` with `%.3f`, `stderr` and exit code 7;
- a "behavior" program that writes a `Run` key, downloads from `example.com`, connects to
  `127.0.0.1:4444`, runs code it wrote to RWX memory and resolves `WinExec` with
  `GetProcAddress`;
- the PEB-walking shellcode above, assembled from source.

A fuzz test also flips bytes in the PE headers 300 times and checks that the loader either rejects
the file or the emulator stops cleanly. All of it runs under AddressSanitizer with GCC and Clang.

The output for the behavior program reads like a sandbox report, without a sandbox:

```
behavior:
  - generates code at runtime and executes it (1 layer): packed or encoded payload
  - anti-debugging: IsDebuggerPresent returned FALSE
  - persistence through an autostart registry key: "HKEY_CURRENT_USER\...\Run\x64emuTest" = "C:\Users\Public\x64emu-test.exe"
  - network: URLDownloadToFileA "http://example.com/payload.bin" -> "C:\Users\Public\payload.bin"  (download refused)
  - network: connect socket=0x1008 127.0.0.1:4444  (refused)
  - tries to execute: "calc.exe"  (not started)
```

## Limits

This is an analysis aid, not Windows:

- There is no structured exception handling, so code that depends on SEH stops with a report.
- There is no real DLL code. An API outside the handled set returns 0, which can push the program
  down an error path.
- Threads are recorded but not run.

Within those limits, it answers the first questions of triage quickly and deterministically: what
does this try to do, and what does it decode in memory? It also never needs a Windows machine.
