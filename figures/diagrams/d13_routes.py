"""d13_routes: 11 月の経路（Datadog Agent）と 12 月の経路（Collector）を上下に並べます。"""
from diagrams import Cluster, Diagram, Edge, Node
from diagrams.onprem.monitoring import Datadog

from _common import cluster_attr, graph_attr, icon, output

# 760px に縮んでも読めるよう、この図だけ文字を大きくします
FONT = "26"
node_attr = {"fontsize": FONT}
edge_attr = {"fontsize": FONT}


def edge(label: str = "", **kw) -> Edge:
    return Edge(label=label, fontsize=FONT, **kw)


def box(label, **kw):
    """絵なしの角丸の箱です。"""
    return Node(label, **{"shape": "box", "style": "rounded", "labelloc": "c", "width": "2.6", "height": "0.9", **kw})


def datadog_node():
    return Datadog("Datadog", width="1.46", height="2.0", imagescale="true", imagepos="tc", labelloc="b", fixedsize="true")


with Diagram(
    "",
    filename=output("d13_routes"),
    show=False,
    direction="LR",
    graph_attr={**graph_attr, "ranksep": "0.7", "nodesep": "0.6", "newrank": "true"},
    node_attr=node_attr,
    edge_attr=edge_attr,
    outformat="png",
):
    with Cluster("December", graph_attr={**cluster_attr, "fontsize": "24"}):
        app_d = box("app\nOTel SDK", width="2.2", height="1.2")
        collector = box("OpenTelemetry Collector", width="5.0", height="1.2")
        dd_d = datadog_node()
        gc = icon("Grafana Cloud", "grafana", width="2.0")
        app_d >> edge("OTLP") >> collector
        collector >> edge("OTLP/HTTP") >> dd_d
        collector >> edge("OTLP/HTTP") >> gc

    # 上のまとまりを下のまとまりの上に置く（見えない辺）
    with Cluster("November", graph_attr={**cluster_attr, "fontsize": "24"}):
        app_n = box("app\nOTel SDK", width="2.2", height="1.2")
        agent = box("Datadog Agent", width="5.0", height="1.2")
        dd_n = datadog_node()
        app_n >> edge("OTLP") >> agent >> edge() >> dd_n

    for a, b in ((app_d, app_n), (collector, agent), (dd_d, dd_n)):
        a >> Edge(style="invis", minlen="0") >> b
