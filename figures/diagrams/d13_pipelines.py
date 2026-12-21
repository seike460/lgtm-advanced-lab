"""d13_pipelines: Collector の pipeline。メトリクスだけ送り先ごとに分けます。"""
from diagrams import Cluster, Diagram, Edge, Node
from diagrams.onprem.monitoring import Datadog

from _common import cluster_attr, graph_attr, icon, output

# True にすると Datadog をロゴ付きの節点で描きます
DATADOG_ICON = True

# 760px に縮んでも読めるよう、この図だけ文字を大きくします
FONT = "26"
node_attr = {"fontsize": FONT}
edge_attr = {"fontsize": FONT}


def edge(label: str = "", **kw) -> Edge:
    return Edge(label=label, fontsize=FONT, **kw)

def box(label, **kw):
    """絵なしの角丸の箱です。"""
    return Node(label, **{"shape": "box", "style": "rounded", "labelloc": "c", "width": "2.6", "height": "0.9", **kw})

with Diagram(
    "",
    filename=output("d13_pipelines"),
    show=False,
    direction="LR",
    graph_attr={**graph_attr, "ranksep": "1.2", "nodesep": "0.5"},
    node_attr=node_attr,
    edge_attr=edge_attr,
    outformat="png",
):
    with Cluster("OpenTelemetry Collector", graph_attr={**cluster_attr, "fontsize": "24"}):
        otlp = box("otlp", width="1.6")
        logs = box("logs")
        m_gr = box("metrics/grafana")
        m_dd = box("metrics/datadog\ncumulative_to_delta", width="3.4", height="1.2")
        traces = box("traces")
        ex_dd = box("otlp_http/datadog", width="3.2")
        ex_gr = box("otlp_http/grafana", width="3.2")

    datadog = Datadog("Datadog", width="1.46", height="2.0", imagescale="true", imagepos="tc", labelloc="b", fixedsize="true") if DATADOG_ICON else box("Datadog", width="2.0")
    grafana_cloud = icon("Grafana Cloud", "grafana", width="2.0")

    for p in (traces, m_dd, m_gr, logs):
        otlp >> edge() >> p
    traces >> edge(xlabel="span_metrics", style="dashed", constraint="false") >> m_dd
    traces >> edge() >> ex_dd
    traces >> edge() >> ex_gr
    m_dd >> edge() >> ex_dd
    m_gr >> edge() >> ex_gr
    logs >> edge() >> ex_dd
    logs >> edge() >> ex_gr
    ex_dd >> edge() >> datadog
    ex_gr >> edge() >> grafana_cloud
