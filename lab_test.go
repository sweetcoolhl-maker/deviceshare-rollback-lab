// SPDX-License-Identifier: Apache-2.0
package deviceshare

import (
	"fmt"
	sched "github.com/koordinator-sh/koordinator/apis/scheduling/v1alpha1"
	"testing"
)

// A bounded inventory, no illegal reallocation of a still-busy VF.
// Keep a sentinel owner on the same NIC throughout the churn.
func TestRollbackInventory(t *testing.T) {
	c := newNodeDeviceCache(nil)
	const node = "node-1"
	sentinel := assumeTestPod("keep", node)
	reserveAndAssume(t, c, node, sentinel, rdmaVFAllocations(map[int32][]string{1: {"held"}}))
	nd := c.getNodeDevice(node, false)
	info := map[int]*sched.DeviceInfo{1: {VFGroups: []sched.VirtualFunctionGroup{{}}}}
	for i := 0; i < 8; i++ {
		info[1].VFGroups[0].VFs = append(info[1].VFGroups[0].VFs, sched.VirtualFunction{BusID: fmt.Sprintf("vf%d", i)})
	}
	count := 0
	for ; count < 256; count++ {
		vf := allocateVF(nd.vfAllocations[sched.RDMA], info, 1, nil, nil)
		if vf == nil {
			break
		}
		p := assumeTestPod(fmt.Sprint(count), node)
		reserveAndAssume(t, c, node, p, rdmaVFAllocations(map[int32][]string{1: {vf.BusID}}))
		c.OnPodDelete(p)
		c.OnPodDelete(p)
		if _, ok := assumedEntry(c, p.UID); ok || len(rdmaMinors(nd, p.Namespace, p.Name)) != 0 {
			t.Fatal("stale accounting")
		}
		if !nd.vfAllocations[sched.RDMA].allocatedVFs[1].Has("held") {
			t.Fatal("other owner lost")
		}
	}
	stale := len(allocatedVFs(nd)[1]) - 1
	t.Logf("completed=%d target=256 stale=%d", count, stale)
	if count != 256 || stale != 0 {
		t.Fatal("inventory mismatch")
	}
}

// Use the unmodified upstream GPU benchmarks as negative controls.
// Only compare timed VF paths after the correctness gate passes.
func BenchmarkRollbackInventory(b *testing.B) {
	for _, width := range []int{1, 4, 16} {
		b.Run(fmt.Sprintf("VF%d", width), func(b *testing.B) {
			c := newNodeDeviceCache(nil)
			const node = "node-1"
			p := assumeTestPod("bench", node)
			ids := make([]string, width)
			for i := range ids {
				ids[i] = fmt.Sprintf("vf%02d", i)
			}
			a := rdmaVFAllocations(map[int32][]string{1: ids})
			nd := c.getNodeDevice(node, true)
			b.ReportAllocs()
			b.ResetTimer()
			for i := 0; i < b.N; i++ {
				reserveInto(c, node, p, a)
				if err := c.AssumePod(p, node); err != nil {
					b.Fatal(err)
				}
				c.OnPodDelete(p)
			}
			b.StopTimer()
			if len(allocatedVFs(nd)) != 0 {
				b.Fatal("leaked VF")
			}
		})
	}
}
