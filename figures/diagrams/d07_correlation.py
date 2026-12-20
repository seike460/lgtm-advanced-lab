"""d07: Grafana のデータソース間のリンクです。exemplar からトレース、トレースからログとプロファイルへ移ります。"""
from diagrams import Cluster, Diagram

from _common import cluster_attr, edge, edge_attr, graph_attr, icon, node_attr, output

with Diagram(
    "",
    filename=output("d07"),
    show=False,
    direction="LR",
    graph_attr=graph_attr,
    node_attr=node_attr,
    edge_attr=edge_attr,
    outformat="png",
):
    with Cluster("Grafana", graph_attr=cluster_attr):
        mimir = icon("Mimir", "mimir")
        tempo = icon("Tempo", "tempo")
        loki = icon("Loki", "loki")
        pyroscope = icon("Pyroscope", "pyroscope")

    mimir >> edge("exemplar") >> tempo
    tempo >> edge("trace to logs") >> loki
    tempo >> edge("trace to profiles") >> pyroscope
