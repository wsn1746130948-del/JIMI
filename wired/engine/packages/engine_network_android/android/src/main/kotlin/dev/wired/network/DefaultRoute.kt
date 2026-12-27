package dev.wired.network

/** Only the opaque identity of the current network is retained. */
internal class DefaultRoute<T : Any> {
    private var first = true
    private var current: T? = null
    var revision = 0L
        private set

    fun available(route: T): Boolean {
        if (current == route) return false
        current = route
        if (first) {
            first = false
            return false
        }
        revision++
        return true
    }

    fun lost(route: T) {
        // Android may deliver lost(old) after available(new).
        if (current == route) current = null
    }
}
