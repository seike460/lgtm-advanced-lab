"""d05: Tempo の metrics-generator が span metrics を Mimir に書く流れと、Grafana が Tempo と Mimir を引く流れです。"""
from diagrams import Cluster, Diagram
from _common import edge, edge_attr, graph_attr, icon, node_attr, output

with Diagram(
    "",
    filename=output("d05"),
    show=False,
    direction="LR",
    graph_attr=graph_attr,
    node_attr=node_attr,
    edge_attr=edge_attr,
    outformat="png",
):
    alloy = icon("Alloy", "alloy")
    tempo = icon("Tempo", "tempo")
    mimir = icon("Mimir", "mimir")
    grafana = icon("Grafana", "grafana")

    alloy >> edge("OTLP") >> tempo
    tempo >> edge("metrics-generator\nremote_write") >> mimir
    tempo << edge("TraceQL metrics", style="dashed") << grafana
    mimir << edge("PromQL", style="dashed") << grafana
