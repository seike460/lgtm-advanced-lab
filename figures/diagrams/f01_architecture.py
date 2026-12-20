"""f01: 検証環境の全体。デモアプリから Alloy を通って各バックエンドへ入り、Grafana が引く流れです。"""
from diagrams import Cluster, Diagram
from diagrams.onprem.database import PostgreSQL
from diagrams.programming.language import Go

from _common import cluster_attr, edge, edge_attr, graph_attr, icon, node_attr, output

with Diagram(
    "",
    filename=output("f01"),
    show=False,
    direction="LR",
    graph_attr={**graph_attr, "ranksep": "1.4"},
    node_attr=node_attr,
    edge_attr=edge_attr,
    outformat="png",
):
    with Cluster("Demo app", graph_attr=cluster_attr):
        order_api = Go("order-api")
        inventory = Go("inventory")
        postgres = PostgreSQL("PostgreSQL")

    alloy = icon("Alloy", "alloy")

    with Cluster("Backends", graph_attr=cluster_attr):
        loki = icon("Loki", "loki")
        tempo = icon("Tempo", "tempo")
        mimir = icon("Mimir", "mimir")
        pyroscope = icon("Pyroscope", "pyroscope")

    grafana = icon("Grafana", "grafana")

    order_api >> edge("HTTP") >> inventory >> edge("SQL") >> postgres
    # アプリは OTLP（ログ・トレース・メトリクス）と、Pyroscope の SDK からのプロファイルを Alloy へ送る
    order_api >> edge("OTLP\nprofiles") >> alloy
    inventory >> edge("OTLP\nprofiles") >> alloy

    alloy >> edge("logs") >> loki
    alloy >> edge("traces") >> tempo
    alloy >> edge("metrics") >> mimir
    alloy >> edge("profiles") >> pyroscope

    # Grafana から各バックエンドへの問い合わせ（矢印はデータソース側を向く）
    for backend in (loki, tempo, mimir, pyroscope):
        backend << edge(style="dashed") << grafana
