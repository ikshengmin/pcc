# PCC current status

## Work order

Use this page to choose an acceptance target. The issue in the owning
repository carries the assignment, current blocker and next step. Update this
page when the choice of work changes. Keep it within 200 lines. The
[round procedure](../AGENTS.md#continuing-on-推进) applies to every host.

**First priority is to reduce the failing CI baseline.** Choose a failing
producer or upstream project test, fix its cause and validate that same path.
Independent frontend work can continue. The numbered targets below keep their
existing identities for requests such as “推进 3” or “推进 Go”.

### CI and guard blockers

**2026-12-03 checkpoint:** [#695](https://github.com/ikshengmin/pcc/actions/runs/47131178409) terminal: 25 success, 26 failure, 2 cancelled, 2 skipped (55 jobs); all five repository queues zero. Exact internal cold Stage1: Mac ARM64 4103.210s/1.653GB, Linux x64 1546.678s/3.193GB, Linux ARM64 1627.939s/3.876GB, Windows x64 1915.888s/4.593GB; all Stage2 owners timed out before fixed point. Mac inner Stage2 600s timeout, outer 625.811s/2.507GB. Actual [native class_gen allocation census](https://github.com/ikshengmin/pcc/actions/runs/47131178409/artifacts/15742910350) counted 72,360,273 allocations, including 41,269,842 tuples; bound signature projection alone 20,380,338 tuples. Prepared signature and dynamic method lookup reductions landed; 417649f7 adds lookup-time capture snapshots for complex immediate calls, 200,000 native keyword invocations CPU 1.394→0.965s (five paired wins), allocations 1.4M→0.8M, RSS flat, 56 directly classified class_gen sites moved to the load route, strict contextual and cross-target object checks pass. Isolated operation gains do not establish whole Stage2 speed. ARM64 single shared record owner f56ddee7: real frozen module emission CPU 35.562→30.034s (−15.54%, five paired wins); full module CPU 95.514→88.676s, A/A temporal spread 8.83%, exact PCO in all 12 runs, three strict source workers pass. No whole Mac cold speed claim. Four-platform ordinary pytest collection failure on retired ALL_GC_KINDS addressed by 6a90c2c8, original checks retained; Mac integration pressure passed, ordinary had the same stale export error. This checkpoint requests the existing opt-in allocation census, adaptive prior and packed-link admission observations; no additional workflow or lowered gates. Native Stage2 time/RSS parity and fixed point remain unqualified. Single fused GC, RC evidence-driven; unchanged aiohttp and asyncio remain equal references.

| Target | Observable outcome |
| --- | --- |
| Native self-hosting on all four targets | #685 produced and admitted all four Stage1 compilers. Stage2 still timed out before link. Reduce the first measured producer bottlenecks; retain the exact fixed-point and resource obligations. |
| Source-language CI | Fix the first failing assertion or compiler diagnostic on the unchanged input. Java reference failures include single-static-import method selection. The complete Go math/bits test still fails on the owned path. |
| Stage1 RSS observation | A temporarily late snapshot pauses new worker launches. Active work survives and scheduling resumes after a valid fresh sample. The tree cap, process identity checks and overall deadline still apply. |
| Performance-arm memory preflight | Size the default reserve for the host. A 16 GiB machine with sufficient headroom can admit the capped arm. Insufficient memory, disk space or unsafe swap pressure still prevents launch. |

Examples of original failures are in the [Stage1 producer](https://github.com/ikshengmin/pcc/actions/runs/46812309723/job/143225450559),
[Java reference](https://github.com/ikshengmin/pcc/actions/runs/46812309723/job/143225450703)
and [Go integration](https://github.com/ikshengmin/pcc/actions/runs/46812309723/job/143225450833)
jobs. Use the [live validation workflow](https://github.com/ikshengmin/pcc/actions/workflows/pcc1-package-parity.yml)
to check whether the same failure persists before taking it. The Stage2
emit-width correction landed in `fc416c4a2`. Its end-to-end target is item 8.

### Acceptance targets

1. **GC correctness.** Preserve finalizers, weak references, resurrection and
   boxed-value ownership on the one collector. Use a failing native witness
   for the [boxed-int return issue](https://github.com/ikshengmin/pcc/issues/7).
2. **Stabilize the collector interface.** Complete the generated ownership
   protocol and remaining single-collector test migration. Remove obsolete
   runtime entries after their callers migrate. Prove the described-layout
   tag for Go/Java using pointer-free and reference-bearing objects under
   young, full and explicit collection. Resume pause optimization after the
   interface gate passes. The [managed-storage issue](https://github.com/ikshengmin/pcc/issues/13)
   and the [maintainer's original acceptance criteria](status-archive/2026-12.md#work-order)
   retain the contract. The original instruction is also linked [at its exact lines](https://github.com/ikshengmin/pcc/blob/c1832fe30fabb8ba754fcf34acf6cfdc3adb5fa1/docs/status.md#L2103-L2126).
3. **Gateway throughput.** Reach twice asyncio throughput on the handler and
   beat unchanged aiohttp on the real server at one and four workers. Profile
   the request path and measure changes with an unchanged control. Four
   workers must scale beyond one.
4. **Source frontends, in parallel with item 2.** Compile and run unchanged
   TinyXML2, Commons Numbers Primes, Go math/bits and fallible-streaming-iterator
   with their own tests. Fix the first blocker in the selected project and
   exercise the public CLI, including native pcc1. Coordinate shared Go/Java
   storage with item 2. See the [source targets](multilanguage-status.md)
   and [acceptance roadmap](multilanguage-roadmap.md).
5. **NumPy and the value model.** On Linux, drive the pinned NumPy build through
   its stock Meson/Cython generated headers, owned C/C++ and extension import.
   Keep explicit value layouts and arbitrary-precision Python semantics.
   [NumPy import](https://github.com/allstoalls/pcc/issues/155) ·
   [value payload ownership](https://github.com/allstoalls/pcc/issues/182)
6. **Maintainer-selected branches.** The [local model and GPU](design/pcc-local-model-architecture.md)
   need fence-driven Metal buffer lifetimes and native execution on Apple
   silicon. The [proof checker](research/agda-class-proof-checker-exploration.md)
   continues with stage 2. Take a named branch when requested.
7. **CPython replacement and standard library.** Advance the obligations in
   allstoalls/pcc issues 157–170 through the tracks above, or take an issue
   directly when requested.
8. **Self-host and public CLI parity.** Deliver owned Stage2 and Stage3 and
   matching public behavior across pcc, python -m pcc and pcc1. Compare the
   same source, workers and cache state. Track the six-worker Stage1 target of
   300 seconds and Stage2 time and peak RSS against Stage1. GPU M2 and the
   proof checker's stage 3 depend on current pcc1.
   [Self-host](https://github.com/allstoalls/pcc/issues/200) ·
   [CLI parity](https://github.com/allstoalls/pcc/issues/199)
9. **Review the continuation mechanism.** Once Stage2 and Stage3 pass and
   Stage2 wall time is at most Stage1, a bare “推进” reports that the
   maintainer review is due and stops. This trigger is still open.

### Assignment and transition

Use the existing issue for the unit, in [allstoalls/pcc](https://github.com/allstoalls/pcc/issues),
[ikshengmin/pcc](https://github.com/ikshengmin/pcc/issues), or its sibling
project. Open one only when a distinct actionable fix needs a home. Choose an
unassigned issue, assign yourself and confirm sole ownership. If assignments
race, the first assignment event takes the unit and the other agent releases
its own assignment. Shared-login sessions take distinct issues. If a unit is
already assigned, an untargeted round takes the next available unit.

At cutover, agents already working on a unit keep it and move their own claim
to its issue before new work overlaps. The old claim lines can be found in
the [frozen work order](status-archive/2026-12.md#work-order). Questions that
need a maintainer decision stay on the corresponding issue. Outstanding
decisions cover the disposition of old GC issues 4, 8 and 9, Darwin TLS
access, the rejected empty-root simplification and bundled performance
evidence. They confer no approval for those changes.

### Checkpoints

The existing ordinary checkpoint is due after ten compiler/runtime commits
since the previous checkpoint or when an item 2 result lands. The designated
publisher uses the previous validation's source SHA from Actions as the base
and current master as the expected SHA. Check the workflow queue before
dispatch. A queued or active validation serves the batch it covers. Publish
further fixes with `[skip ci]` and wait for the queue to drain before another
dispatch. Full-chain and performance A/B dispatches need separate approval.

Use Actions for run state and test results. After a checkpoint, compare failing
nodes with the previous comparable run when selecting a fix. A newly failing
node, lost pcc1 artifact or Stage1 wall regression over 25% takes priority in
its area. Keep affected changes focused on the fix until it lands. Cancelled
or missing results remain unverified. Put the original failure link and
acceptance condition on the fix's issue. A checkpoint requires no status
commit and creates no standalone reconciliation round.

## Collector measurement rules

Use `scripts/pcc_perf.py`, five alternating pairs and a duplicate base arm.
Apply the control noise floor and the stopping criteria in
[AGENTS.md](../AGENTS.md#runtime-performance-measure-with-scriptspcc_perfpy-and-keep-it-current).
Freeze optimization after three consecutive conclusive candidates below 5%
gain or 10% ceiling. Keep unmeasured slices inert. Collector and allocator
changes also need the existing local Mac focused native checks, arm, A/B and
table. Object relocation and qualifying biased reference counting require the
existing maintainer design review before implementation.

## Evidence and recovery

History through this migration is in the [December archive](status-archive/2026-12.md).
Earlier material is in the [November](status-archive/2026-11.md) and
[October](status-archive/2026-10.md) archives. Search by symbol or failing
test when a fix needs prior evidence.
