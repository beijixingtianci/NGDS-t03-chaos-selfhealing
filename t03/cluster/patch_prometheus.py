"""Istio 애드온 prometheus.yaml의 수집 주기를 15초 → 5초로 바꾼다 (표준 라이브러리만 사용).

MTTR을 초 단위로 재려면 15초 수집 주기는 너무 거칠다. Prometheus는 scrape_timeout이
scrape_interval보다 크면 설정 오류로 기동하지 않으므로, 기존 timeout 줄을 모두 지우고
global에 4초를 다시 넣는다.

사용: python3 patch_prometheus.py <원본 prometheus.yaml> > <출력 파일>
"""
import re
import sys

src = open(sys.argv[1], encoding="utf-8").read()
out = re.sub(r"(?m)^[ \t]*scrape_timeout:[ \t]*\d+s[ \t]*\n", "", src)
out, n = re.subn(r"(?m)^([ \t]*)scrape_interval:[ \t]*15s[ \t]*$",
                 r"\1scrape_interval: 5s\n\1scrape_timeout: 4s", out)
if n == 0 or "scrape_interval: 5s" not in out:
    sys.exit("prometheus.yaml에서 'scrape_interval: 15s'를 찾지 못했습니다. Istio 버전의 애드온 형식을 확인하세요.")
sys.stderr.write(f"scrape_interval 15s → 5s ({n}곳)\n")
sys.stdout.write(out)
