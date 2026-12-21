"""d13_trace_metrics: トレースから作るメトリクスを、Datadog は Collector で、Grafana Cloud は送り先の中で作る構成です。"""
from diagrams import Cluster, Diagram, Edge, Node
from diagrams.custom import Custom
from diagrams.onprem.monitoring import Datadog

from _common import HERE, cluster_attr, graph_attr, icon, output

# 760px に縮んでも読めるよう、この図だけ文字を大きくします
FONT = "26"
node_attr = {"fontsize": FONT}
edge_attr = {"fontsize": FONT}
CL = {**cluster_attr, "fontsize": "24", "margin": "18"}


def edge(label: str = "", **kw) -> Edge:
    return Edge(label=label, fontsize=FONT, **kw)


def box(label, **kw):
    """絵なしの角丸の箱です。"""
    return Node(label, **{"shape": "box", "style": "rounded", "labelloc": "c", "width": "2.6", "height": "0.9", **kw})


with Diagram(
    "",
    filename=output("d13_trace_metrics"),
    show=False,
    direction="LR",
    graph_attr={**graph_attr, "ranksep": "0.3", "nodesep": "0.9", "newrank": "true"},
    node_attr=node_attr,
    edge_attr=edge_attr,
    outformat="png",
):
    with Cluster("OpenTelemetry Collector", graph_attr=CL):
        otlp = box("otlp", width="1.2")
        traces = box("traces", width="1.6")
        span_metrics = box("span_metrics", width="2.6")
        m_dd = box("metrics/datadog", width="3.0")

    datadog = Datadog("Datadog\ntrace.http.server.request.hits", width="2.2", height="2.0", imagescale="false", imagepos="tc", labelloc="b", fixedsize="true")

    with Cluster("Grafana Cloud", graph_attr=CL):
        # ラベルが長いので、節点の幅をラベルに合わせて広げる
        g_metrics = Custom("Metrics\ntraces_spanmetrics_calls_total", str(HERE / "icons" / "mimir.png"), width="3.5", height="2.0", imagescale="true", imagepos="tc", labelloc="b", fixedsize="true")
        g_traces = icon("Traces", "tempo", width="1.6")

    otlp >> edge() >> traces >> edge() >> span_metrics >> edge() >> m_dd
    traces >> edge("traces") >> datadog
    m_dd >> edge() >> datadog
    traces >> edge("traces") >> g_traces
    # 右の列は、上から Datadog、Traces、Metrics の順に同じ段へ縦に並べる
    g_metrics >> Edge(style="invis", minlen="0") >> g_traces
    g_traces >> edge("metrics-generator", constraint="false") >> g_metrics
    datadog >> Edge(style="invis", minlen="0") >> g_traces
