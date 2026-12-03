# Native Stage1 allocation origin census (Linux x86-64)

The diagnostic is opt-in, not a production runtime or a benchmark. It reuses the
actual successful Stage1 ordered PCO/ASM input list and original runtime archive.
The normal Stage1 bundle, function map and selected PCO receipts must all validate
before the diagnostic starts. The private link inputs are retained by hardlink;
no object is regenerated or substituted for the control relink.

A normal master push requesting this observation must contain all three markers:
`[stage1-x64-function-map]`, `[stage1-x64-pco-inputs]`,
`[stage1-x64-alloc-census]`. The independent diagnostic runs only on Linux x86-64.
Do not enable it for ordinary pushes or a second concurrent workflow.

The original image must be byte-identical after relink. The diagnostic sibling
replaces the audited runtime members, runs the same frozen singleton `class_gen`
frontend worker, and must emit an identical PIDX. Its bounded raw receipt reports
successful managed allocations by tag and bytes, canonical tuple count/arity,
per-call-site counts, class labels, and unresolved/residual buckets. A missing
or overflowing counter, inconsistent total, source drift, worker failure, or
changed frontend output invalidates the census. See `stage1_alloc_census.py`.

The count window is process startup through successful `main` return. It is
not a stage-only timing measurement and includes worker setup and teardown.
Do not compare timing of the instrumented sibling to production performance.
Only after complete attribution should the highest-frequency temporary object
creation be considered for removal, with independent correctness and uninstrumented
paired performance validation. Neither the partial earlier event log nor the
small native fixture establishes the complete `class_gen` distribution.

Evidence from the admitted diagnostic is `receipt.json`, `report.json`, and
`allocation.raw`; the private full input set and diagnostic executable are not
published. A HOLD receipt is a blocker, not a successful result. Ordinary Stage2
and Stage3 qualification remains unchanged.

## First real diagnostic and the retry boundary

[Run 694](https://github.com/ikshengmin/pcc/actions/runs/47099824414) retained
an exact Stage1 image and input receipts and completed the original byte-identical
control relink. The diagnostic then stopped at native compilation of its C
helper, before the class_gen worker executed. Its 359-byte HOLD receipt is not an
allocation census. The Python worker environment had leaked into the independent
C helper: the compiler rejected a valid comparison-result extension in that
context. Commit `7bd785576` isolates the helper's normal owned C environment;
both full helper translation units passed with the original native Stage1
compiler and unchanged guards. The next ordinary cumulative run must still
prove the diagnostic sibling, the identical frozen worker output, and complete
allocation totals. No Stage2 performance improvement is claimed from this fix.
