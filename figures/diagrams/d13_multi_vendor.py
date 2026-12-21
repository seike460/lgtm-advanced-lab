"""d13: 1 つの OpenTelemetry Collector から Datadog と Grafana Cloud の 2 つへ OTLP/HTTP で送る構成です。"""
from diagrams import Cluster, Diagram, Edge, Node
from diagrams.onprem.database import PostgreSQL
from diagrams.onprem.monitoring import Datadog
from diagrams.programming.language import Go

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
    filename=output("d13"),
    show=False,
    direction="LR",
    graph_attr={**graph_attr, "ranksep": "0.8", "nodesep": "0.5"},
    node_attr=node_attr,
    edge_attr=edge_attr,
    outformat="png",
):
    load = box("load", width="1.4")
    with Cluster("Demo app", graph_attr={**cluster_attr, "fontsize": "24"}):
        order_api = Go("order-api")
        inventory = Go("inventory")
        postgres = PostgreSQL("PostgreSQL")

    collector = box("OpenTelemetry\nCollector", width="3.4", height="1.2")
    datadog = Datadog("Datadog", width="1.46", height="2.0", imagescale="true", imagepos="tc", labelloc="b", fixedsize="true") if DATADOG_ICON else box("Datadog")
    grafana_cloud = icon("Grafana Cloud", "grafana", width="2.0")

    load >> edge("HTTP") >> order_api >> edge("HTTP") >> inventory >> edge("SQL") >> postgres
    order_api >> edge() >> collector
    inventory >> edge("OTLP/HTTP") >> collector
    collector >> edge("OTLP/HTTP") >> datadog
    collector >> edge("OTLP/HTTP") >> grafana_cloud
