"""テストのクラスごとに別プロセスで並列に実行する。引数で名前を絞れる。"""
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run(name):
    start = time.monotonic()
    p = subprocess.run([sys.executable, "-B", "-m", "unittest", name], cwd=HERE, capture_output=True, text=True)
    return name, p.returncode, time.monotonic() - start, p.stderr


names = [f"{p.stem}.{c}" for p in sorted(HERE.glob("test_*.py")) for c in re.findall(r"^class (\w+)\(", p.read_text(encoding="utf-8"), re.M) if not c.endswith("Case")]
names = [n for n in names if not sys.argv[1:] or any(a in n for a in sys.argv[1:])]
bad, total = not names, 0
with ThreadPoolExecutor(max(2, min(10, (os.cpu_count() or 4) - 2))) as pool:
    for name, code, sec, err in pool.map(run, names):
        m = re.search(r"^Ran (\d+)", err, re.M)
        n = int(m.group(1)) if m else 0
        total += n
        print(f"{'失敗' if code else '成功'} {name}: {n}件（{sec:.1f}秒）")
        if code or not n:
            bad = True
            print(err)
print(f"合計 {total}件")
sys.exit(1 if bad else 0)
