"""E12 の測定用ハンドラー。全構成（V0〜V3）で同じコードを使う。

少し計算をして、外向きの HTTP 呼び出しを 1 回（STS GetCallerIdentity）行う。
応答には、その呼び出しの trace_id（計装なしなら null）だけを入れる。アカウント番号などは含めない。
"""

import os

import boto3

# 初期化時に作る（コールドスタートの Init Duration に含まれる）
_sts = boto3.client("sts", region_name=os.environ["AWS_REGION"])


def _trace_id():
    try:
        from opentelemetry import trace  # V1〜V3 のレイヤーにだけある

        ctx = trace.get_current_span().get_span_context()
        return format(ctx.trace_id, "032x") if ctx.is_valid else None
    except ImportError:
        return None


def handler(event, context):
    total = 0
    for i in range(300_000):
        total += (i * i) % 7
    res = _sts.get_caller_identity()
    return {
        "sum": total,
        "http_status": res["ResponseMetadata"]["HTTPStatusCode"],
        "trace_id": _trace_id(),
    }
