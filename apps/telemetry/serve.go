package telemetry

import (
	"context"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"
)

// Serve は HTTP サーバーを起動し、SIGTERM で静かに止める。
// 標準出力に出すのは、起動時のメッセージだけにする（Alloy が docker のログも集めるため、二重になる）。
func Serve(addr string, h http.Handler, shutdown func(context.Context) error) {
	srv := &http.Server{Addr: addr, Handler: h, ReadHeaderTimeout: 5 * time.Second}
	go func() {
		slog.New(slog.NewTextHandler(os.Stdout, nil)).Info("起動しました", "addr", addr)
		if err := srv.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			slog.New(slog.NewTextHandler(os.Stderr, nil)).Error("サーバーが止まりました", "err", err)
			os.Exit(1)
		}
	}()
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, syscall.SIGTERM, syscall.SIGINT)
	<-sig
	ctx, cancel := context.WithTimeout(context.Background(), 8*time.Second)
	defer cancel()
	_ = srv.Shutdown(ctx)
	_ = shutdown(ctx)
}
