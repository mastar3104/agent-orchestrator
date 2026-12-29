"""テストのファイルごとに別プロセスで並列に実行する。引数でファイル名を絞れる。"""
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run(path):
    start = time.monotonic()
    p = subprocess.run([sys.executable, "-B", "-m", "unittest", path.stem], cwd=HERE, capture_output=True, text=True)
    return path.stem, p.returncode, time.monotonic() - start, p.stderr


files = sorted(p for p in HERE.glob("test_*.py") if not sys.argv[1:] or any(a in p.stem for a in sys.argv[1:]))
bad = not files
with ThreadPoolExecutor(4) as pool:
    for name, code, sec, err in pool.map(run, files):
        ran = next((x for x in err.splitlines() if x.startswith("Ran ")), "実行なし")
        print(f"{'失敗' if code else '成功'} {name}: {ran}（{sec:.1f}秒）")
        if code or "Ran 0" in ran:
            bad = True
            print(err)
sys.exit(1 if bad else 0)
