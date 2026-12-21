package probe

import "os"

// There is no legacy Unix socket on Windows. Only the inherited pipes are usable.
func private(string, os.FileMode) bool { return false }
