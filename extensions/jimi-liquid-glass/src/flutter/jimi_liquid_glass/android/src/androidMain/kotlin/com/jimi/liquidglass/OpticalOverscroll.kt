package com.jimi.liquidglass

import androidx.compose.animation.core.animate
import androidx.compose.animation.core.spring
import androidx.compose.foundation.layout.offset
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.nestedscroll.NestedScrollConnection
import androidx.compose.ui.input.nestedscroll.NestedScrollSource
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.Velocity
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlin.math.abs
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sign

/** Placement-only rubber band: unlike Android stretch it introduces no image
 * filter/isolating RenderNode. Backdrop reads the current placed coordinates
 * on every spring frame, while the wallpaper stays outside this modifier.
 */
internal val LocalOpticalDisplacement = staticCompositionLocalOf<State<Float>> { mutableFloatStateOf(0f) }

@Composable
internal fun OpticalScrollContent(content: @Composable (Modifier) -> Unit) {
    val scope = rememberCoroutineScope()
    val limit = with(LocalDensity.current) { 96.dp.toPx() }
    val displacementState = remember { mutableFloatStateOf(0f) }
    var displacement by displacementState
    var springJob by remember { mutableStateOf<Job?>(null) }
    val connection = remember(limit) {
        object : NestedScrollConnection {
            override fun onPreScroll(available: Offset, source: NestedScrollSource): Offset {
                if (source != NestedScrollSource.UserInput) return Offset.Zero
                springJob?.cancel()
                if (displacement * available.y >= 0 || displacement == 0f) return Offset.Zero
                val consumed = sign(available.y) * min(abs(available.y), abs(displacement) / .45f)
                displacement += consumed * .45f
                if (abs(displacement) < .01f) displacement = 0f
                return Offset(0f, consumed)
            }
            override fun onPostScroll(consumed: Offset, available: Offset, source: NestedScrollSource): Offset {
                if (source != NestedScrollSource.UserInput || available.y == 0f) return Offset.Zero
                springJob?.cancel()
                val resistance = .45f * (1f - abs(displacement) / limit).coerceIn(.05f, 1f)
                displacement = (displacement + available.y * resistance).coerceIn(-limit, limit)
                return Offset(0f, available.y)
            }
            override suspend fun onPreFling(available: Velocity): Velocity {
                if (displacement == 0f) return Velocity.Zero
                springJob?.cancel()
                val start = displacement
                springJob = scope.launch {
                    animate(start, 0f, initialVelocity = available.y.coerceIn(-2200f, 2200f) * .18f,
                        animationSpec = spring(dampingRatio = .78f, stiffness = 340f)) { value, _ ->
                        displacement = value
                    }
                    displacement = 0f
                }
                return Velocity(0f, available.y)
            }
        }
    }
    CompositionLocalProvider(LocalOpticalDisplacement provides displacementState) {
        content(Modifier.nestedScroll(connection).offset { IntOffset(0, displacement.roundToInt()) })
    }
}
