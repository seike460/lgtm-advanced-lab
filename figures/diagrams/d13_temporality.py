"""d13_temporality: メトリクスの temporality を a・b・c の 3 つの設定で上下に並べます。"""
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


def route(name, app_label, collector_label, to_collector, to_dd, to_gc):
    """1 つの設定を 1 つのまとまりとして描き、(app, collector, datadog) を返します。"""
    with Cluster(name, graph_attr={**cluster_attr, "fontsize": "24", "margin": "20"}):
        app = box("app\nOTel SDK", width="2.2", height="1.2")
        col = box(collector_label, width="5.0", height="1.2")
        gc = icon("Grafana Cloud", "grafana", width="2.0")
        dd = datadog_node()
        app >> edge(to_collector) >> col
        col >> edge(to_gc) >> gc
        col >> edge(to_dd) >> dd
    return app, col, dd


with Diagram(
    "",
    filename=output("d13_temporality"),
    show=False,
    direction="LR",
    graph_attr={**graph_attr, "ranksep": "0.7", "nodesep": "0.3", "newrank": "true"},
    node_attr=node_attr,
    edge_attr=edge_attr,
    outformat="png",
):
    # 下の段から先に宣言すると、a が一番上に並ぶ
    c = route("c", "", "OpenTelemetry Collector", "delta", "delta", "delta")
    b = route("b", "", "OpenTelemetry Collector\ncumulative_to_delta", "cumulative", "delta", "cumulative")
    a = route("a", "", "OpenTelemetry Collector", "cumulative", "cumulative", "cumulative")

    for upper, lower in ((c, b), (b, a)):
        for u, l in zip(upper, lower):
            u >> Edge(style="invis", minlen="0") >> l
