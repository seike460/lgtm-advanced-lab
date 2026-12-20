"""d11: AWS Lambda から Grafana Cloud へ OTLP で送る 2 通りの構成です（V1 は直接、V2 と V3 は Collector extension 経由）。"""
from diagrams import Cluster, Diagram, Node
from diagrams.aws.compute import Lambda

from _common import cluster_attr, edge, edge_attr, graph_attr, icon, node_attr, output

with Diagram(
    "",
    filename=output("d11"),
    show=False,
    direction="LR",
    graph_attr=graph_attr,
    node_attr=node_attr,
    edge_attr=edge_attr,
    outformat="png",
):
    with Cluster("AWS Lambda", graph_attr=cluster_attr):
        function = Lambda("Function", height="2.1")
        # 絵なしの角丸の箱
        collector = Node("Collector extension", shape="box", style="rounded", labelloc="c", width="2.6", height="0.9")

    grafana_cloud = icon("Grafana Cloud", "grafana", width="2.6")

    function >> edge("V1  OTLP/HTTP") >> grafana_cloud
    function >> edge("V2, V3  OTLP") >> collector
    collector >> edge("OTLP/HTTP") >> grafana_cloud
