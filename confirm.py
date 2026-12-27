"""Run after run.py, passing the retained build directory as the only argument."""
import csv
import os
from pathlib import Path
import subprocess as sp
import sys
from run import ROOT, ORDER, PKG, HEADER, SHA, NATIVE

w = Path(sys.argv[1]).resolve()
os.environ.update(CGO_ENABLED='0', GOWORK='off', GOMAXPROCS='4')
src = w/'src'
if sp.check_output(['git','rev-parse','HEAD'],cwd=src,text=True).strip()!=SHA:
    raise ValueError('wrong checkout')
# Verify the slice patch is present. Use a separate copy for the PR.
sp.run(['git','apply','-R','--check',ROOT/'slices.diff'],cwd=src,check=True)
(src/PKG/'replay_test.go').write_bytes((ROOT/'replay_test.go').read_bytes())
prod = src/PKG/'device_cache.go'
saved = prod.read_bytes()
with (ROOT/'replay.txt').open('w') as report:
    try:
        for v in ['slice','pr','stock']:
            if v=='pr':
                sp.run(['git','apply','-R',ROOT/'slices.diff'],cwd=src,check=True)
            if v=='stock':
                sp.run(['git','restore',PKG+'/device_cache.go'],cwd=src,check=True)
            a=sp.run(['go','test','-vet=off','-count=1','-run','^TestLedgerReplay$','./'+PKG],
                     cwd=src,text=True,stdout=sp.PIPE,stderr=sp.STDOUT)
            (w/(v+'.replay')).write_text(a.stdout)
            if a.returncode!=int(v=='stock') or (v=='stock' and 'seed=' not in a.stdout):
                raise RuntimeError(a.stdout[-1200:])
            print(v, 'PASS 64 x 512' if not a.returncode else next(
                l.strip() for l in a.stdout.splitlines() if 'seed=' in l),file=report,flush=True)
    finally:
        prod.write_bytes(saved)
# Identical upstream-only process duration and benchmark order across arms.
with (ROOT/'controls.csv').open('w',newline='') as f:
    writer=csv.writer(f,lineterminator='\n')
    writer.writerow(HEADER)
    for block,order in enumerate(reversed(ORDER)):
        for pos,v in enumerate(order):
            out=sp.check_output([w/v,'-test.run=^$','-test.cpu=4','-test.bench=^BenchmarkNodeDeviceCache_(AssumeForget|ConcurrentReserveReconcile)$','-test.benchtime=400ms','-test.benchmem'],cwd=src,text=True)
            for line in out.splitlines():
                if line.startswith('Benchmark') and 'ns/op' in line:
                    name,count,ns,_,size,_,alloc,unit=line.split()
                    if name[9:-2] not in NATIVE:
                        raise ValueError(name)
                    writer.writerow([block,pos,v,name[9:-2],count,ns,size,alloc])
            f.flush()
        print(block,flush=True)

# Primary fixture from the allocator: one VF per minor. Independent binary starts.
with (ROOT/'single.csv').open('w',newline='') as f:
    writer=csv.writer(f,lineterminator='\n')
    writer.writerow(HEADER)
    for block in range(20):
        for pos,v in enumerate(('slice','pr') if block%2==0 else ('pr','slice')):
            out=sp.check_output([w/v,'-test.run=^$','-test.cpu=4','-test.bench=^BenchmarkRollbackInventory$/^VF1$','-test.benchtime=500ms','-test.benchmem'],cwd=src,text=True)
            line,=[l for l in out.splitlines() if l.startswith('Benchmark') and 'ns/op' in l]
            name,count,ns,_,size,_,alloc,unit=line.split()
            if name!='BenchmarkRollbackInventory/VF1-4':
                raise ValueError(name)
            writer.writerow([block,pos,v,'RollbackInventory/VF1',count,ns,size,alloc])
            f.flush()
