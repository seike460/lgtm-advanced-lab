# 入口。中身は scripts/ を呼ぶだけ。docker の接続先は DOCKER_CONTEXT 環境変数で選ぶ。
.PHONY: help up down smoke experiments figures e01 e02 e03 e04 e05 e06 e07 e08 e09 e10 preview
.DEFAULT_GOAL := help

help: ## このヘルプを出す
	@echo "make up           ネットワークを作り、7 つの部品を起動して ready を待つ"
	@echo "make smoke        smoke/*.sh を順に実行する"
	@echo "make experiments  E1〜E10 を 1 本ずつ直列で流す（E9 の前に Mimir を作り直す）"
	@echo "make e03          1 本だけ流す（e01〜e10）"
	@echo "make figures      構成図と結果の画面を作り直す（Grafana が動いていること）"
	@echo "make preview      article/qiita.md を Qiita 風の HTML にする（tmp/preview/index.html）。別の原稿は python3 scripts/preview.py <原稿のパス> で tmp/preview/<原稿名>.html に出る"
	@echo "make down         7 つのプロジェクトをボリュームごと消す"
	@echo "E12（Lambda）は AWS と Grafana Cloud が要るため含みません。手順は experiments/e12-lambda/README.md"
	@echo "E13（Datadog と Grafana Cloud へ送る）は Datadog と Grafana Cloud が要るため含みません。手順は experiments/e13-multi-vendor-otlp/README.md"

up:
	@bash scripts/up.sh

down:
	@bash scripts/down.sh

smoke:
	@bash scripts/smoke.sh

experiments:
	@bash scripts/experiments.sh

e01 e02 e03 e04 e05 e06 e07 e08 e09 e10:
	@bash scripts/experiments.sh $@

figures:
	@bash figures/diagrams/build.sh
	@python3 figures/dashboards/e01.py
	@python3 figures/dashboards/e02.py
	@python3 figures/dashboards/e03.py
	@python3 figures/dashboards/e05.py
	@python3 figures/dashboards/e08.py
	@python3 figures/dashboards/e09.py
	@python3 figures/dashboards/e10.py
	@python3 figures/dashboards/e12.py
	@sleep 35
	@bash figures/dashboards/shoot.sh

preview:
	@python3 scripts/preview.py
