"""構成図で共通に使う設定です。"""
from pathlib import Path

from diagrams import Edge
from diagrams.custom import Custom

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
FIGURES = ROOT / "article" / "figures"

# ブログでは幅 760px に縮むため、文字を大きめにしています
graph_attr = {
    "fontsize": "18",
    "bgcolor": "white",
    "pad": "0.5",
    "dpi": "200",
    "rankdir": "LR",
    "nodesep": "0.6",
    "splines": "spline",
    "ranksep": "1.0",
}
node_attr = {"fontsize": "20"}
edge_attr = {"fontsize": "18"}


def edge(label: str = "", **kw) -> Edge:
    """辺です。Edge は自分の fontsize を持つので、ここで 18 を指定します。"""
    return Edge(label=label, fontsize="18", **kw)


def output(name: str) -> str:
    """出力先（拡張子なし）をリポジトリの場所から求めます。"""
    return str(FIGURES / name)


def icon(label: str, name: str, width: str = "1.46") -> Custom:
    """Grafana Labs 公式アイコン（figures/icons.sh が作る 512px の PNG）の節点です。"""
    return Custom(label, str(HERE / "icons" / f"{name}.png"), width=width, height="2.0", imagescale="true", imagepos="tc", labelloc="b", fixedsize="true")


# まとまり（Cluster）の枠の内側に余白をとる設定です。ラベルが枠にかからないようにします
cluster_attr = {"margin": "40", "fontsize": "18"}
