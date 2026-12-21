"""d13_failover: 送り先の片方（sink-b）を止める実験の構成です。"""
from diagrams import Cluster, Diagram, Edge, Node
from diagrams.programming.language import Go

from _common import cluster_attr, graph_attr, output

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
    filename=output("d13_failover"),
    show=False,
    direction="LR",
    graph_attr={**graph_attr, "ranksep": "1.2", "nodesep": "0.5"},
    node_attr=node_attr,
    edge_attr=edge_attr,
    outformat="png",
):
    with Cluster("Demo app", graph_attr={**cluster_attr, "fontsize": "24"}):
        order_api = Go("order-api")
        inventory = Go("inventory")

    with Cluster("OpenTelemetry Collector", graph_attr={**cluster_attr, "fontsize": "24"}):
        otlp = box("otlp", width="1.4")
        traces = box("traces", width="1.6")
        ex_a = box("otlp_http/a\nsending_queue", width="3.2", height="1.2")
        ex_b = box("otlp_http/b\nsending_queue", width="3.2", height="1.2")

    sink_a = box("sink-a", width="2.0")
    sink_b = box("sink-b", width="2.0")

    order_api >> edge("OTLP/HTTP") >> otlp
    inventory >> edge() >> otlp
    otlp >> edge() >> traces
    traces >> edge() >> ex_a
    traces >> edge() >> ex_b
    ex_a >> edge() >> sink_a
    ex_b >> edge("stopped for 90 s", style="dashed") >> sink_b
