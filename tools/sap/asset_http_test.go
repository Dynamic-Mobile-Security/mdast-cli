package assets

import (
	"context"
	"errors"
	"io"
	"net/http"
	"strings"
	"testing"
	"testing/synctest"
	"time"
)

type assetRoundTrip func(*http.Request) (*http.Response, error)

func (f assetRoundTrip) RoundTrip(r *http.Request) (*http.Response, error) {
	return f(r)
}

func rangeResponse(body io.ReadCloser, contentRange string) *http.Response {
	return &http.Response{StatusCode: http.StatusPartialContent, Body: body,
		Header: http.Header{"Content-Range": {contentRange}}}
}

func TestAssetHTTPStalledHeadersRetry(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		client := assetHTTPClient()
		attempts := 0
		client.Transport = assetRoundTrip(func(r *http.Request) (*http.Response, error) {
			attempts++
			if attempts == 1 {
				<-r.Context().Done()
				return nil, r.Context().Err()
			}

			if got := r.Header.Get("Range"); got != "bytes=0-5" {
				t.Fatalf("retried range = %q", got)
			}

			return rangeResponse(io.NopCloser(strings.NewReader("abcdef")), "bytes 0-5/6"), nil
		})
		remote := &remoteFile{ctx: context.Background(), client: client, url: "https://assets.example.invalid/pinned", size: 6}
		start := time.Now()
		data := make([]byte, 6)
		n, err := remote.ReadAt(data, 0)
		if err != nil || n != 6 || string(data) != "abcdef" || attempts != 2 {
			t.Fatalf("read = %q, %d, %v; attempts = %d", data, n, err, attempts)
		}
		if elapsed := time.Since(start); elapsed != 45*time.Second {
			t.Fatalf("stalled headers lasted %s", elapsed)
		}
	})
}

type stalledAssetBody struct {
	ctx    context.Context
	prefix string
	closed bool
}

func (b *stalledAssetBody) Read(p []byte) (int, error) {
	if b.prefix != "" {
		n := copy(p, b.prefix)
		b.prefix = b.prefix[n:]
		return n, nil
	}

	<-b.ctx.Done()
	return 0, b.ctx.Err()
}

func (b *stalledAssetBody) Close() error {
	b.closed = true
	return nil
}

func TestAssetHTTPStalledBodyResumesRemainingRange(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		client := assetHTTPClient()
		attempts := 0
		var first *stalledAssetBody
		client.Transport = assetRoundTrip(func(r *http.Request) (*http.Response, error) {
			attempts++
			if attempts == 1 {
				first = &stalledAssetBody{ctx: r.Context(), prefix: "abc"}
				return rangeResponse(first, "bytes 0-5/6"), nil
			}

			if got := r.Header.Get("Range"); got != "bytes=3-5" {
				t.Fatalf("resumed range = %q", got)
			}
			return rangeResponse(io.NopCloser(strings.NewReader("def")), "bytes 3-5/6"), nil
		})
		remote := &remoteFile{ctx: context.Background(), client: client, url: "https://assets.example.invalid/pinned", size: 6}
		start := time.Now()
		data := make([]byte, 6)
		n, err := remote.ReadAt(data, 0)
		if err != nil || n != 6 || string(data) != "abcdef" || attempts != 2 || !first.closed {
			t.Fatalf("read = %q, %d, %v; attempts = %d; first closed = %v", data, n, err, attempts, first.closed)
		}
		if elapsed := time.Since(start); elapsed != 45*time.Second {
			t.Fatalf("stalled body lasted %s", elapsed)
		}
	})
}

func TestAssetHTTPRepeatedStallsExhaustAttempts(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		client := assetHTTPClient()
		attempts := 0
		client.Transport = assetRoundTrip(func(r *http.Request) (*http.Response, error) {
			attempts++
			<-r.Context().Done()
			return nil, r.Context().Err()
		})
		remote := &remoteFile{ctx: context.Background(), client: client, url: "https://assets.example.invalid/pinned", size: 6}
		start := time.Now()
		n, err := remote.ReadAt(make([]byte, 6), 0)
		if n != 0 || !errors.Is(err, context.DeadlineExceeded) || attempts != remoteReadAttempts {
			t.Fatalf("read = %d, %v; attempts = %d", n, err, attempts)
		}
		if elapsed := time.Since(start); elapsed != 135*time.Second {
			t.Fatalf("exhausted attempts lasted %s", elapsed)
		}
	})
}
