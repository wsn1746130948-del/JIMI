package dev.wired.network

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class DefaultRouteTest {
    private data class Path(val id: Int)
    private val routes = DefaultRoute<Path>()

    @Test fun initialObservationAndSameIdentityAreSilent() {
        routes.lost(Path(7))
        assertFalse(routes.available(Path(1)))
        assertFalse(routes.available(Path(1)))
        assertEquals(0L, routes.revision)
    }

    @Test fun lateLossOfOldDefaultCannotInvalidateNewDefault() {
        routes.available(Path(1))
        assertTrue(routes.available(Path(2)))
        routes.lost(Path(1))
        assertFalse(routes.available(Path(2)))
        assertEquals(1L, routes.revision)
    }

    @Test fun disconnectionAndRecoveryProduceOnlyOneChange() {
        routes.available(Path(1))
        routes.lost(Path(1))
        routes.lost(Path(1))
        assertEquals(0L, routes.revision)
        assertTrue(routes.available(Path(1)))
        assertFalse(routes.available(Path(1)))
        assertEquals(1L, routes.revision)
    }

    @Test fun returningToAnEarlierNetworkCountsAsAnotherHandover() {
        routes.available(Path(1))
        routes.available(Path(2))
        assertTrue(routes.available(Path(1)))
        routes.lost(Path(2))
        assertFalse(routes.available(Path(1)))
        assertEquals(2L, routes.revision)
    }
}
