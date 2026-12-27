// SPDX-License-Identifier: Apache-2.0
package deviceshare

import (
	"fmt"
	"math/rand"
	"reflect"
	"sort"
	"testing"

	sched "github.com/koordinator-sh/koordinator/apis/scheduling/v1alpha1"
	core "k8s.io/api/core/v1"
)

// Reference ledger owns slot numbers. Unique pod UIDs and names, two NICs,
// four slots per NIC. Verify exact membership after every transition.
func TestLedgerReplay(t *testing.T) {
	for seed := int64(0); seed < 64; seed++ {
		rng := rand.New(rand.NewSource(seed))
		c := newNodeDeviceCache(nil)
		const node = "node-1"
		nd := c.getNodeDevice(node, true)
		var live, old [8]*core.Pod
		for step := 0; step < 512; step++ {
			slot := rng.Intn(len(live))
			if live[slot] == nil {
				p := assumeTestPod(fmt.Sprintf("pod-%d", step), node)
				a := rdmaVFAllocations(map[int32][]string{int32(slot / 4): {fmt.Sprint(slot)}})
				reserveAndAssume(t, c, node, p, a)
				live[slot] = p
				// Mutation of the caller's input after the snapshot cannot change it.
				a[sched.RDMA][0].Extension.VirtualFunctions[0].BusID = "mutated"
			} else {
				p := live[slot]
				if rng.Intn(2) == 0 {
					c.OnPodDelete(p)
				} else {
					c.forgetPod(p)
				}
				old[slot] = p
				live[slot] = nil
			}
			if p := old[rng.Intn(8)]; p != nil {
				c.OnPodDelete(p)
			}
			want := map[int][]string{}
			for j, p := range live {
				if p != nil {
					if _, ok := assumedEntry(c, p.UID); !ok {
						t.Fatalf("missing marker seed=%d step=%d", seed, step)
					}
					want[j/4] = append(want[j/4], fmt.Sprint(j))
				}
			}
			for _, v := range want {
				sort.Strings(v)
			}
			if got := allocatedVFs(nd); !reflect.DeepEqual(got, want) {
				t.Fatalf("seed=%d step=%d got=%v want=%v", seed, step, got, want)
			}
		}
	}
}
