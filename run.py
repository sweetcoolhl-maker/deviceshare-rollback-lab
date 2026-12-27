"""Run from the repository root. Only the run subcommand writes data."""
import csv
import itertools
import math
import os
from pathlib import Path
import re
import statistics as st
import subprocess as sp
import sys
import tempfile

SHA = 'fe2f219647fbf82a99609b4f3645d4af9820e9f2'
ROOT = Path(__file__).resolve().parent
PKG = 'pkg/scheduler/plugins/deviceshare'
DATA = ROOT / 'samples.csv'
ORDER = list(itertools.permutations(['stock', 'pr', 'slice'])) * 2
NATIVE = ['NodeDeviceCache_AssumeForget', 'NodeDeviceCache_ConcurrentReserveReconcile']
EXTRA = ['RollbackInventory/VF' + str(n) for n in (1, 4, 16)]
HEADER = 'block position variant case iterations ns B allocs'.split()


def run():
    os.environ.update(CGO_ENABLED='0', GOWORK='off', GOMAXPROCS='4')
    work = Path(tempfile.mkdtemp(dir=ROOT, prefix='.run-'))
    src = work / 'src'
    src.mkdir()
    print('Logs:', work, flush=True)

    def call(*args, log=None, expected=0):
        result = sp.run(args, cwd=src, stdout=sp.PIPE, stderr=sp.STDOUT, text=True)
        if log:
            (work / log).write_text(result.stdout)
        if result.returncode != expected:
            raise RuntimeError((args, result.stdout[-1500:]))
        return result.stdout

    call('git', 'init', '-q')
    call('git', 'fetch', '--depth=1', os.getenv('SOURCE', 'https://github.com/koordinator-sh/koordinator.git'), SHA)
    call('git', 'checkout', '-q', '--detach', SHA)
    if call('git', 'rev-parse', 'HEAD').strip() != SHA:
        raise ValueError('source mismatch')
    call('go', 'test', '-count=1', '-vet=off', './'+PKG, log='original.log')
    call('git', 'apply', ROOT/'upstream.diff')
    (src/PKG/'lab_test.go').write_bytes((ROOT/'lab_test.go').read_bytes())
    prod = src/PKG/'device_cache.go'
    proposed = prod.read_bytes()
    with (ROOT/'checks.txt').open('w') as checks:
        print(call('go', 'version').strip(), file=checks)
        print('original package PASS', file=checks)
        for v in ORDER[0]:
            if v == 'stock':
                call('git', 'restore', PKG+'/device_cache.go')
            elif v == 'pr':
                prod.write_bytes(proposed)
            else:
                call('git', 'apply', ROOT/'slices.diff')
            call('go', 'test', '-vet=off', '-buildvcs=false', '-c', '-o', work/v, './'+PKG, log=v+'.build')
            output = call(work/v, '-test.v', log=v+'.test', expected=int(v == 'stock'))
            print(v, file=checks)
            for line in output.splitlines():
                if 'completed=' in line or re.search(r'--- (PASS|FAIL): Test.*(VF|RollbackInventory)',line):
                    print(line.strip().split(' (')[0], file=checks)
            expected = 'completed=8 target=256 stale=8' if v=='stock' else 'completed=256 target=256 stale=0'
            if expected not in output:
                raise ValueError(v+' inventory mismatch')
            if v=='stock':
                for name in re.findall(r'^--- FAIL: (\S+)', output, re.M):
                    if not ('VF' in name or name=='TestRollbackInventory'):
                        raise ValueError(name)
            print(v, expected, flush=True)
    with DATA.open('w', newline='') as f:
        writer = csv.writer(f, lineterminator='\n')
        writer.writerow(HEADER)
        for block, order in enumerate(ORDER):
            for pos, v in enumerate(order):
                pattern = '^BenchmarkNodeDeviceCache_(AssumeForget|ConcurrentReserveReconcile)$'
                if v!='stock':
                    pattern+='|^BenchmarkRollbackInventory$'
                out = call(work/v, '-test.run=^$', '-test.cpu=4', '-test.bench='+pattern,
                           '-test.benchtime=200ms', '-test.benchmem', log=f'{block}.{v}.bench')
                for line in out.splitlines():
                    if line.startswith('Benchmark') and 'ns/op' in line:
                        name, count, ns, _, size, _, alloc, unit = line.split()
                        writer.writerow([block,pos,v,name[9:-2],count,ns,size,alloc])
                f.flush()
            print('block',block,flush=True)


def report(path, orders, cases, lo):
    print(path.name)
    records = {}
    with path.open() as f:
        data = csv.reader(f)
        if next(data)!=HEADER:
            raise ValueError('columns')
        for b,pos,v,name,count,ns,size,alloc in data:
            key = int(b),v,name
            if (key in records or not 0<=int(pos)<3 or orders[int(b)][int(pos)]!=v
                    or int(count)<1 or not 0<float(ns)<math.inf or min(int(size),int(alloc))<0):
                raise ValueError(key)
            records[key] = float(ns),int(size),int(alloc)
    required={(i,v,n) for i,row in enumerate(orders) for v in row
              for n in [c for c in cases if c in NATIVE or v!="stock"]}
    if set(records)!=required:
        raise ValueError(set(records)^required)
    for name in cases:
        print(name)
        reference='stock' if name in NATIVE else 'pr'
        for v in (ORDER[0] if name in NATIVE else ORDER[0][1:]):
            rows=[records[b,v,name] for b in range(len(orders))]
            changes=sorted(100*(r[0]/records[b,reference,name][0]-1) for b,r in enumerate(rows))
            print(v,*[st.median(col) for col in zip(*rows)],
                  'paired median %+.2f%% [%+.2f,%+.2f] faster %d/%d' %
                  (st.median(changes),changes[lo],changes[-lo-1],sum(d<0 for d in changes),len(rows)))


if __name__=='__main__':
    if sys.argv[1:]==['run']:
        run()
    report(DATA, ORDER, NATIVE+EXTRA, 2)
    if len(sys.argv)==1:
        report(ROOT/'controls.csv',ORDER[::-1],NATIVE,2)
        pairs=[('slice','pr'),('pr','slice')]*10
        report(ROOT/'single.csv',pairs,EXTRA[:1],5)
