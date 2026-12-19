-- デモアプリ用のスキーマと在庫データ。コンテナの初回起動時だけ実行される。
CREATE TABLE orders (
  id          BIGSERIAL PRIMARY KEY,
  customer_id TEXT NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE order_items (
  id       BIGSERIAL PRIMARY KEY,
  order_id BIGINT NOT NULL REFERENCES orders (id),
  sku      TEXT NOT NULL,
  qty      INT NOT NULL
);
CREATE INDEX order_items_order_id_idx ON order_items (order_id);

CREATE TABLE stock (
  sku TEXT PRIMARY KEY,
  qty INT NOT NULL
);

-- SKU を 200 件。在庫は十分に多くして、負荷をかけても欠品にならないようにする
INSERT INTO stock (sku, qty)
SELECT 'SKU-' || lpad(g::text, 4, '0'), 100000000
FROM generate_series(1, 200) AS g;
