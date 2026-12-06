# Stage2 CI timeout (December 6)

The supported bootstrap path now reaches native frontend and PCO scheduling;
the missing root wiring in allstoalls/pcc#200 is not the current termination
reason. Nevertheless the producer used to check its deferred roots only after
the metadata/export work, so a malformed direct invocation could still waste
that work before refusing. Validate native worker, output, runtime and artifact
roots before export; identify missing roots and reject a nonexistent runtime
archive. The regular plan's singleton ownership and native link remain intact.

CI #700: all platforms exported Stage1, no Stage2 completed. macOS Stage2's
inner sampler reached its 600-second local default while the exact CI owner
had an outer 1800-second integration budget. This is an inconsistent cutoff.
For the exact bootstrap owner only, use 1740 seconds for the nested sampler
with 60 seconds for cleanup. The outer 1800-second shared envelope,
8-GiB local sampler memory cap, ordinary local 600-second timeout, and
Stage3 byte-identical fixed-point acceptance are unchanged. This is a
harness correction, not a speedup or permission for additional CI runs.

The six-worker local controlled baseline is cold Stage1 770.829 s at
2,722,222,080 bytes peak tree RSS. Native Stage2 with the exact same compiler
binary and input halted at 1800.306 s, peak 3,395,698,688 bytes, with 65/766
frontend and 31/766 backend completions and no link. Effective pool width
averaged 3.64, maximum 5. A longer cutoff alone cannot demonstrate Stage2
parity. The earlier 3434-second source-byte prediction from the retained
frontend results is only an indicative frontend completion extrapolation;
it does not establish backend or link completion.

The historical preflight issue is already addressed by
`select_tree_memory_budget`: automatic budgets derive from observed
reclaimable memory, disk reserve, and swap-pressure margin while explicit
or inherited caps remain authoritative. The historical oversized 389-PCO
replay is not the same inventory as the current full 766-module chain;
no link-memory fix is proven by these corrections.

Open acceptance: completed native Stage2 under matched resources/time
measurement, Stage2 wall and RSS no greater than Stage1, and Stage3 raw-byte
fixed point. No outer guard, performance acceptance, memory admission, or coverage is
relaxed to classify a timeout as success.
