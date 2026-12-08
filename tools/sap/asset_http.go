package assets

import (
	"net/http"
	"time"
)

// Bound each public asset request, including its body, independently of the
// overall preparation deadline. Range reads already retry and resume partial
// responses; a stalled connection must allow that recovery to run.
func assetHTTPClient() *http.Client {
	return &http.Client{Timeout: 45 * time.Second}
}
