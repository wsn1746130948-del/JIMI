// 测试阅读说明：本文件覆盖“Contact Selector Geometry”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.liquidglass

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ContactSelectorGeometryTest {
    @Test fun horizontalLensNeverCrossesRailAtEitherEndOrDuringDrag() {
        for (slot in listOf(120f, 180f, 480f)) {
            for (ltr in listOf(true, false)) {
                for (expansion in listOf(0f, .18f, .5f, 1f)) {
                    val width = slot * (1f + .04f * expansion)
                    for (step in 0..100) {
                        val offset = contactSelectorOffset(slot, step / 100f, expansion, ltr)
                        val left = offset + (slot - width) / 2f
                        assertTrue(left >= -.001f)
                        assertTrue(left + width <= 2f * slot + .001f)
                    }
                }
            }
        }
    }

    @Test fun stationaryAndMidpointPositionsKeepTheirOriginalGeometry() {
        assertEquals(0f, contactSelectorOffset(180f, 0f, 0f, true), .001f)
        assertEquals(180f, contactSelectorOffset(180f, 1f, 0f, true), .001f)
        assertEquals(0f, contactSelectorOffset(180f, 1f, 0f, false), .001f)
        for (expansion in listOf(0f, .18f, 1f)) {
            assertEquals(90f, contactSelectorOffset(180f, .5f, expansion, true), .001f)
            assertEquals(90f, contactSelectorOffset(180f, .5f, expansion, false), .001f)
        }
    }

    @Test fun interruptedDragOvershootCannotPushTheLensPastEitherRailEdge() {
        for (ltr in listOf(true, false)) {
            for (expansion in listOf(-2f, -.1f, 0f, .18f, 1f, 1.2f, 3f)) {
                val slot = 180f
                val width = slot * (1f + .04f * expansion).coerceIn(.96f, 1.09f)
                for (progress in listOf(-.2f, 0f, .001f, .499f, .501f, .999f, 1f, 1.2f)) {
                    val offset = contactSelectorOffset(slot, progress, expansion, ltr)
                    val left = offset + (slot - width) / 2f
                    assertTrue(left >= -.001f)
                    assertTrue(left + width <= 2f * slot + .001f)
                }
            }
        }
    }
}
