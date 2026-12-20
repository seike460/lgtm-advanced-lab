"""d09: span metrics を tail sampling の前で作る経路（Alloy の spanmetrics connector）と、後で作る経路（Tempo の metrics-generator）です。"""
from diagrams import Diagram

from _common import cluster_attr, edge, edge_attr, graph_attr, icon, node_attr, output

with Diagram(
    "",
    filename=output("d09"),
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

    # 1 つの受け口から 3 つに分かれる（config/alloy/50-e10-sampling-order.alloy）
    alloy >> edge("spanmetrics connector") >> mimir
    alloy >> edge("tail_sampling") >> tempo
    alloy >> edge("probabilistic_sampler") >> tempo
    tempo >> edge("metrics-generator") >> mimir
