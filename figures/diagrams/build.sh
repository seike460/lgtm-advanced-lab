#!/usr/bin/env bash
# 構成図 12 枚を作り直します。使い方: bash figures/diagrams/build.sh
# 前提: python3 と diagrams（pip install diagrams）、Graphviz の dot、rsvg-convert と magick。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
bash ../icons.sh diagrams
for s in f01_architecture d04_recording_rule d05_span_metrics d07_correlation d09_sampling_order d11_lambda d13_multi_vendor d13_pipelines d13_routes d13_failover d13_temporality d13_trace_metrics; do
  python3 "$s.py"
  echo "$s: ok"
done
