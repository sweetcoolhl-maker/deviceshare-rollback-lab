# DeviceShare rollback lab

**Can the next pod actually use the device we just returned?** A CPU-only differential test of Koordinator's real scheduler cache and VF allocator. No cluster, NIC or model weights required.

[中文研究报告 · 三库与本周 AI Infra](FINDINGS.md) · [Regression output](checks.txt) · [State replay](replay.txt) · [Candidate delta](slices.diff) · [Community patch](https://github.com/koordinator-sh/koordinator/pull/3279)

## Eight free slots disappear in eight cancellations

An RDMA virtual function (VF) is identified here by its PCI bus ID. An assumed pod has a tentative device allocation. When a delete arrives before binding, the cache must reconstruct the exact allocation even if there is no annotation yet.

| Production code | Original package | 256 sequential attempts | Stale VF IDs | Two-NIC state replay |
|---|---|---:|---:|---|
| [Pinned stock](https://github.com/koordinator-sh/koordinator/tree/fe2f219647fbf82a99609b4f3645d4af9820e9f2/pkg/scheduler/plugins/deviceshare) | pass | 8 | 8 | diverges at seed 0, step 5 |
| [Open PR 3279](https://github.com/koordinator-sh/koordinator/pull/3279) on stock | pass with added cases | 256 | 0 | 32,768 transitions pass |
| PR + slice experiment | pass with added cases | 256 | 0 | 32,768 transitions pass |

1. Keep an unrelated allocation on the same NIC. Offer eight other bus IDs to the [actual allocator](https://github.com/koordinator-sh/koordinator/blob/fe2f219647fbf82a99609b4f3645d4af9820e9f2/pkg/scheduler/plugins/deviceshare/device_allocator.go#L470-L496).
2. Reserve via the package test helper, assume, delete twice, verify the original owner survives and the temporary pod loses both its marker and per-minor entry. Ask the allocator again. Stop on exhaustion. This is a deterministic fault injection, not a production failure rate.
3. Stock forgets the resource quantity but its snapshot lacks the VF list. [Rollback](https://github.com/koordinator-sh/koordinator/blob/fe2f219647fbf82a99609b4f3645d4af9820e9f2/pkg/scheduler/plugins/deviceshare/device_cache.go#L805-L818) has no bus IDs to remove. A gauge counting assumed pods alone misses the leak.
4. Separately, [replay](replay_test.go) toggles eight slots on two NICs, mutates input after snapshotting and injects delayed deletes for old unique names. After each transition compare every occupied bus ID to a small independent slot ledger and check live markers. Seeds 0–63, 512 transitions each. This is sequential event interleaving, not a race detector.

The community PR supplies the fix and five regression tests, including six negative paths and an Unreserve comparison. We apply **identical added tests** to all three production variants. The original unmodified suite passes first. Stock then fails all five added PR tests and our bounded-inventory test. The public ForgetPod method only drops a marker after Unreserve. The lowercase framework forgetPod path also reverses accounting. Conflating them would make a misleading benchmark.

## Do we need a second set?

The PR stores per-owner sets and rebuilds a sorted list for a snapshot. Our [delta](slices.diff) keeps private copies of per-minor VF slices on write and read. The global occupancy set remains intact. This avoids rebuilding another set and sorting, and retains the VF minor. It changes order and duplicate handling. Scope is well-formed allocations with unique bus IDs, one record per minor and no shared owners. Do not infer equivalence for malformed annotations, same-name recreation or reservation sharing. B/op measures allocation traffic, not retained heap.

### Timing evidence

**Upstream controls.** The [merged benchmarks](https://github.com/koordinator-sh/koordinator/blob/fe2f219647fbf82a99609b4f3645d4af9820e9f2/pkg/scheduler/plugins/deviceshare/device_cache_bench_test.go) follow a [review request](https://github.com/koordinator-sh/koordinator/pull/3125#discussion_r3642578703) and [author response](https://github.com/koordinator-sh/koordinator/pull/3125#discussion_r3646218119). These use GPUs with no VFs. They can detect collateral cost. They cannot validate VF speedups.

| Upstream benchmark | Slice vs stock, first pass | Controls only, second pass | Second pass PR vs stock |
|---|---:|---:|---:|
| AssumeForget | +3.21% | +0.82% | −0.51% |
| ConcurrentReserveReconcile | +6.88% | +1.12% | +0.30% |

Positive means slower. All control ranges span zero. Even the second concurrent range for slice vs stock spans −15.86% to +6.25%. A regression cannot be excluded.

**Custom rollback benchmark.** Time reserve + assume + delete, using the same synthetic pod and allocation each iteration. No allocator search in the timed path. Only correct arms qualify. Compare slice against PR within each block. [The normal allocator](https://github.com/koordinator-sh/koordinator/blob/fe2f219647fbf82a99609b4f3645d4af9820e9f2/pkg/scheduler/plugins/deviceshare/device_allocator.go#L440-L454) emits one VF per minor here, so the largest improvements are deliberately treated as stress results.

| VFs per minor | Median paired time change | Faster pairs | allocs/op PR → slice |
|---|---:|---:|---:|
| 1 | −7.05% | 9/12 | 54 → 46 |
| 4, stress | −19.38% | 12/12 | 56 → 46 |
| 16, stress | −29.77% | 12/12 | 78 → 56 |
| 1, follow-up | −7.96% | 18/20 | 54 → 46 |

Follow-up medians 3,197 → 2,973 ns/op and 7,344 → 6,776 B/op. The paired median differs from a ratio of marginal medians. This custom test has no upstream endorsement. **Decision: keep the regression reproducer. Treat the representation change as experimental.** No claim about end-to-end scheduling, GPU throughput or cluster reliability.

## Reproduce

Python 3.9+ reads all 256 recorded observations offline. With Git, network and Go 1.27.5, use a fresh clone for full runs. Allow several GiB for dependencies and builds. The run overwrites the CSV and check files. Each build directory contains local logs and executables and is ignored by Git.

```sh
python3 run.py
python3 run.py run
# Replace the argument with the exact Logs directory printed above
python3 confirm.py .run-XXXXXXXX
python3 run.py
```

The first run fetches the fixed Koordinator SHA. SOURCE can point at a local Git mirror. The original package and the three derived binaries use the same Go toolchain, CGO disabled, vet disabled. The initial run expects the documented stock failures on this exact revision. A later fixed version should require changing the expectation. Confirmation uses the retained binaries and separately compiles the ledger test. Run both phases before interpreting new numbers. Only run confirm.py on a build directory you trust.

- [First pass](samples.csv) uses all six permutations twice, fresh processes, 200 ms target per case. Stock omits VF timing because it leaks. This shortens its process. [Control repeat](controls.csv) reverses block order, gives all arms identical upstream-only work, 400 ms per case. [Single VF repeat](single.csv) alternates starting arm across 20 pairs, 500 ms per case. Both repeats were chosen after examining the first pass.
- Recorded on Apple M4, macOS arm64, Go 1.27.5, four Go CPUs. Shared host, no exclusive cores, one machine and one build per variant. CSV rows preserve process order, iteration counts, ns/op, B/op and allocs/op. No sample trimming. Reported brackets are descriptive order statistics (3rd–10th of 12 or 6th–15th of 20). They do not account for host drift. Use independent Linux hosts and a predefined regression margin before proposing a production change.
- No live Kubernetes, RDMA or GPU experiments. No upstream PR was filed by this project.

## Provenance

[Apache 2.0](LICENSE). Koordinator source and tests copyright The Koordinator Authors. [upstream.diff](upstream.diff) is a snapshot of [PR 3279 by nishantbkl3345-ship-it](https://github.com/koordinator-sh/koordinator/pull/3279), head [edd2432](https://github.com/koordinator-sh/koordinator/commit/edd243217efc5b185a3c8ae9a1f3d0d21cd94f0a), applied to the pinned baseline. Its proposal and tests belong to the contributors. The second patch modifies that proposal. The bounded inventory test, seeded replay, runner, analysis and variant were developed with OpenAI Codex. No endorsement by upstream maintainers is implied.
