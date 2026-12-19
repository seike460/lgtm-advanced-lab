// Package telemetry は、デモアプリ共通の OpenTelemetry と Pyroscope の初期化をまとめる。
//
// 参照:
//   - https://opentelemetry.io/docs/languages/go/getting-started/
//   - https://pkg.go.dev/go.opentelemetry.io/otel/sdk/metric （exemplar は既定で trace_based）
//   - https://github.com/grafana/otel-profiling-go （span profile）
//   - https://grafana.com/docs/pyroscope/latest/configure-client/trace-span-profiles/go-span-profiles/
package telemetry

import (
	"context"
	"errors"
	"log/slog"
	"os"
	"time"

	otelpyroscope "github.com/grafana/otel-profiling-go"
	"github.com/grafana/pyroscope-go"
	"go.opentelemetry.io/contrib/bridges/otelslog"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/exporters/otlp/otlplog/otlploghttp"
	"go.opentelemetry.io/otel/exporters/otlp/otlpmetric/otlpmetrichttp"
	"go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracehttp"
	"go.opentelemetry.io/otel/log/global"
	"go.opentelemetry.io/otel/propagation"
	sdklog "go.opentelemetry.io/otel/sdk/log"
	sdkmetric "go.opentelemetry.io/otel/sdk/metric"
	"go.opentelemetry.io/otel/sdk/resource"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
)

// Setup は、トレース・メトリクス・ログ・プロファイルを初期化する。
// 戻り値の関数を終了時に呼ぶと、バッファを送り切る。
// OTLP の送信先は環境変数 OTEL_EXPORTER_OTLP_ENDPOINT（既定 http://alloy:4318）で決まる。
func Setup(ctx context.Context, service string) (*slog.Logger, func(context.Context) error, error) {
	res, err := resource.New(ctx,
		resource.WithAttributes(
			attribute.String("service.name", service),
			attribute.String("service.namespace", "shop"),
			attribute.String("deployment.environment.name", "lab"),
		),
	)
	if err != nil {
		return nil, nil, err
	}

	// トレース
	traceExp, err := otlptracehttp.New(ctx)
	if err != nil {
		return nil, nil, err
	}
	tp := sdktrace.NewTracerProvider(
		sdktrace.WithResource(res),
		sdktrace.WithBatcher(traceExp, sdktrace.WithBatchTimeout(2*time.Second)),
	)
	// span profile: ローカルのルートスパンに pyroscope.profile.id を付け、pprof ラベルに span_id を入れる
	otel.SetTracerProvider(otelpyroscope.NewTracerProvider(tp))
	otel.SetTextMapPropagator(propagation.NewCompositeTextMapPropagator(propagation.TraceContext{}, propagation.Baggage{}))

	// メトリクス。exemplar フィルターは既定の trace_based（サンプルされたスパンの中だけ付く）
	metricExp, err := otlpmetrichttp.New(ctx)
	if err != nil {
		return nil, nil, err
	}
	mp := sdkmetric.NewMeterProvider(
		sdkmetric.WithResource(res),
		sdkmetric.WithReader(sdkmetric.NewPeriodicReader(metricExp, sdkmetric.WithInterval(10*time.Second))),
	)
	otel.SetMeterProvider(mp)

	// ログ（OTLP）。slog の InfoContext に ctx を渡すと trace_id と span_id が付く
	logExp, err := otlploghttp.New(ctx)
	if err != nil {
		return nil, nil, err
	}
	lp := sdklog.NewLoggerProvider(
		sdklog.WithResource(res),
		sdklog.WithProcessor(sdklog.NewBatchProcessor(logExp, sdklog.WithExportInterval(2*time.Second))),
	)
	global.SetLoggerProvider(lp)
	logger := slog.New(otelslog.NewHandler(service, otelslog.WithLoggerProvider(lp)))

	// プロファイル。サービス名は OTel の service.name と同じにする
	var prof *pyroscope.Profiler
	if addr := os.Getenv("PYROSCOPE_SERVER_ADDRESS"); addr != "" {
		prof, err = pyroscope.Start(pyroscope.Config{
			ApplicationName: service,
			ServerAddress:   addr,
			Tags: map[string]string{
				"service_namespace":      "shop",
				"deployment_environment": "lab",
			},
			ProfileTypes: []pyroscope.ProfileType{pyroscope.ProfileCPU},
		})
		if err != nil {
			return nil, nil, err
		}
	}

	shutdown := func(ctx context.Context) error {
		if prof != nil {
			_ = prof.Stop()
		}
		return errors.Join(tp.Shutdown(ctx), mp.Shutdown(ctx), lp.Shutdown(ctx))
	}
	return logger, shutdown, nil
}
