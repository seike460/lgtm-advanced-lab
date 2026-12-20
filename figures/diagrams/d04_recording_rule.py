"""d04: Loki の ruler が recording rule を評価して Mimir に remote_write する流れと、Grafana が Loki と Mimir を引く流れです。"""
from diagrams import Cluster, Diagram
from _common import edge, edge_attr, graph_attr, icon, node_attr, output

with Diagram(
    "",
    filename=output("d04"),
    show=False,
    direction="LR",
    graph_attr=graph_attr,
    node_attr=node_attr,
    edge_attr=edge_attr,
    outformat="png",
):
    alloy = icon("Alloy", "alloy")
    loki = icon("Loki", "loki")
    mimir = icon("Mimir", "mimir")
    grafana = icon("Grafana", "grafana")

    alloy >> edge("logs") >> loki
    loki >> edge("ruler\nremote_write") >> mimir
    # 問い合わせは破線。矢印はデータソース側を向く
    loki << edge("LogQL", style="dashed") << grafana
    mimir << edge("PromQL", style="dashed") << grafana
